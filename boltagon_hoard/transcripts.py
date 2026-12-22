"""The transcript library: recordings and dictations kept as timed phrases that can be reviewed, exported and sent."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from threading import Event, RLock
from time import monotonic, sleep
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import Request as UrlRequest, urlopen
from uuid import uuid4

from . import APP_ID
from .contract import SpeechOptions
from .hoard_link import fam_open
from .hoard_link.agentkit import AppError
from .hoard_link.media import subs
from .hoard_link.paths import unsafe_file
from .longform import Cancelled, LongTranscriber, media_seconds, subtitle_cues
from .transcription import MIME_SUFFIX, TIMEOUT_S

log = logging.getLogger(__name__)
MAX_MEDIA_BYTES = 4 * 1024 * 1024 * 1024
MAX_ATLAS_BYTES = 512 * 1024 * 1024
UPLOAD_CHUNK = 192 * 1024
MAX_SEGMENTS = 20_000
KEEP_DELETED = timedelta(days=30)
HISTORY = 60
SUFFIXES = {*MIME_SUFFIX.values(), ".mkv", ".mov", ".opus", ".oga", ".avi", ".wma", ".m4b", ".aiff", ".aif"}
MIMES = {
    ".aac": "audio/aac", ".flac": "audio/flac", ".m4a": "audio/mp4", ".m4b": "audio/mp4", ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav", ".webm": "video/webm",
    ".mp4": "video/mp4", ".mkv": "video/x-matroska", ".mov": "video/quicktime", ".avi": "video/x-msvideo",
    ".wma": "audio/x-ms-wma", ".aiff": "audio/aiff", ".aif": "audio/aiff",
}
EXPORTS = {
    "srt": "application/x-subrip", "vtt": "text/vtt", "txt": "text/plain", "md": "text/markdown", "json": "application/json",
}
ACTIVE = ("queued", "running")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def problem(code: str, message: str, message_es: str, status: int = 422, **details) -> AppError:
    return AppError(code, message, status=status, details={**details, "details": {"message_es": message_es, **details}})


def missing() -> AppError:
    return problem("transcript_missing", "This transcript does not exist or was deleted.",
                   "Esta transcripción no existe o se ha eliminado.", 404)


class Deliverable(Exception):
    """A family request that cannot be completed: ``code`` goes into the receipt."""

    def __init__(self, code: str, retryable: bool = True):
        super().__init__(code)
        self.code, self.retryable = code, retryable


def atlas_bytes(url: str, limit: int) -> bytes:
    """Read a download link issued by Atlas on this computer or the family network."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise Deliverable("revision_unavailable")
    with urlopen(UrlRequest(url, headers={"User-Agent": "hoard-link"}), timeout=120) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise Deliverable("asset_too_large", False)
    return data


class TranscriptLibrary:
    def __init__(
        self, folder: Path, transcriber: LongTranscriber, *, call: Callable[..., dict] | None = None,
        start_app: Callable[[str], bool] | None = None, app_url: Callable[[str], str | None] | None = None,
        fetch: Callable[[str, int], bytes] = atlas_bytes, open_uri: Callable[[str], dict] | None = None,
    ):
        self.folder = Path(folder)
        self.media = self.folder / "media"
        self.path = self.folder / "transcripts.sqlite3"
        self.transcriber = transcriber
        self.call = call
        self.start_app = start_app
        self.app_url = app_url
        self.fetch = fetch
        self.open_uri = open_uri
        self._lock = RLock()
        # Atlas transfers can take a while: they never hold the library itself.
        self._delivery_lock = RLock()
        self._cancel: dict[str, Event] = {}
        self._executor: ThreadPoolExecutor | None = None
        self._ready = False
        self._shared: sqlite3.Connection | None = None

    # ---------------------------------------------------------------- storage --
    @contextmanager
    def _db(self):
        with self._lock:
            if self._shared is not None:
                yield self._shared
                return
            if not self._ready:
                self.media.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                if not self._ready:
                    db.executescript("""
                        PRAGMA journal_mode=WAL;
                        CREATE TABLE IF NOT EXISTS transcripts(
                            id TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL,
                            progress REAL NOT NULL DEFAULT 0, error TEXT, options TEXT NOT NULL DEFAULT '{}',
                            language TEXT NOT NULL DEFAULT '', model TEXT, duration_ms INTEGER, start_ms INTEGER NOT NULL DEFAULT 0,
                            end_ms INTEGER, media TEXT, document TEXT NOT NULL DEFAULT '', segments TEXT NOT NULL DEFAULT '[]',
                            origin TEXT, revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                            deleted_at TEXT);
                        CREATE INDEX IF NOT EXISTS transcripts_created ON transcripts(created_at);
                        CREATE TABLE IF NOT EXISTS history(
                            transcript_id TEXT NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL,
                            PRIMARY KEY(transcript_id, revision));
                        CREATE TABLE IF NOT EXISTS deliveries(
                            request_id TEXT PRIMARY KEY, operation TEXT NOT NULL, fingerprint TEXT NOT NULL, envelope TEXT NOT NULL,
                            receipt TEXT NOT NULL, transcript_id TEXT, updated_at TEXT NOT NULL);
                        CREATE TABLE IF NOT EXISTS sends(
                            request_id TEXT PRIMARY KEY, transcript_id TEXT NOT NULL, app TEXT NOT NULL, tool TEXT NOT NULL,
                            revision INTEGER NOT NULL, receipt TEXT NOT NULL, created_at TEXT NOT NULL);
                    """)
                    self._ready = True
                with db:
                    yield db
            finally:
                db.close()

    @contextmanager
    def tx(self):
        """Everything this thread writes inside is one transaction, undone when the block raises."""
        with self._db() as db:
            nested = self._shared is not None
            if not nested:
                db.execute("BEGIN IMMEDIATE")
                self._shared = db
            try:
                yield db
            finally:
                if not nested:
                    self._shared = None

    def start(self) -> None:
        """Continue the work a restart interrupted and clear what was deleted a month ago."""
        if not self.path.exists():
            return
        limit = (datetime.now(timezone.utc) - KEEP_DELETED).isoformat()
        with self._db() as db:
            old = [dict(row) for row in db.execute("SELECT * FROM transcripts WHERE deleted_at < ?", (limit,))]
            pending = [row["id"] for row in db.execute(
                "SELECT id FROM transcripts WHERE status IN ('queued','running') AND deleted_at IS NULL ORDER BY created_at")]
            for row in old:
                db.execute("DELETE FROM transcripts WHERE id=?", (row["id"],))
                db.execute("DELETE FROM history WHERE transcript_id=?", (row["id"],))
        for row in old:
            media = json.loads(row["media"] or "null")
            if media and media.get("file"):
                (self.media / media["file"]).unlink(missing_ok=True)
        for transcript_id in pending:
            self._submit(transcript_id)

    def close(self) -> None:
        for event in list(self._cancel.values()):
            event.set()
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None

    def _row(self, transcript_id: str, *, deleted: bool = False) -> dict:
        if not self.path.exists():
            raise missing()
        with self._db() as db:
            row = db.execute("SELECT * FROM transcripts WHERE id=?", (transcript_id,)).fetchone()
        if row is None or (row["deleted_at"] and not deleted):
            raise missing()
        return dict(row)

    def _update(self, transcript_id: str, **values) -> None:
        values["updated_at"] = now()
        with self._db() as db:
            db.execute(f"UPDATE transcripts SET {', '.join(f'{key}=?' for key in values)} WHERE id=?",
                       (*values.values(), transcript_id))

    @staticmethod
    def uri(transcript_id: str) -> str:
        return f"hoard://{APP_ID}/transcript/{transcript_id}"

    def _summary(self, row: dict) -> dict:
        segments = json.loads(row["segments"])
        media = json.loads(row["media"] or "null")
        text = row["document"] or " ".join(item["text"] for item in segments)
        return {
            "id": row["id"], "uri": self.uri(row["id"]), "title": row["title"], "source": row["source"],
            "status": row["status"], "progress": round(row["progress"], 3), "error": json.loads(row["error"] or "null"),
            "language": row["language"], "duration_ms": row["duration_ms"], "segments_count": len(segments),
            "speakers": list(dict.fromkeys(item["speaker"] for item in segments if item.get("speaker"))),
            "excerpt": text[:240], "media": media and {key: media.get(key) for key in ("name", "mime", "size_bytes")},
            "revision": row["revision"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def view(self, transcript_id: str, *, words: bool = False) -> dict:
        row = self._row(transcript_id)
        segments = json.loads(row["segments"])
        if not words:
            segments = [{key: value for key, value in item.items() if key != "words"} for item in segments]
        with self._db() as db:
            undoable = db.execute("SELECT 1 FROM history WHERE transcript_id=? LIMIT 1", (transcript_id,)).fetchone()
            sends = [dict(item) for item in db.execute(
                "SELECT app, tool, revision, receipt, created_at FROM sends WHERE transcript_id=? ORDER BY created_at DESC",
                (transcript_id,))]
        return {
            **self._summary(row), "start_ms": row["start_ms"], "end_ms": row["end_ms"], "model": row["model"],
            "document": row["document"], "origin": json.loads(row["origin"] or "null"), "segments": segments,
            "text": " ".join(item["text"] for item in segments), "can_undo": undoable is not None,
            "sends": [{**item, "receipt": json.loads(item["receipt"])} for item in sends],
        }

    def listing(self, query: str = "", limit: int = 60, offset: int = 0) -> dict:
        if not self.path.exists():
            return {"items": [], "total": 0}
        words = [word for word in query.split() if word]
        where = "deleted_at IS NULL" + "".join(" AND (title LIKE ? OR segments LIKE ? OR document LIKE ?)" for _ in words)
        values = [f"%{word}%" for word in words for _ in range(3)]
        with self._db() as db:
            total = db.execute(f"SELECT count(*) FROM transcripts WHERE {where}", values).fetchone()[0]
            rows = [dict(row) for row in db.execute(
                f"SELECT * FROM transcripts WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", (*values, limit, offset))]
        return {"items": [self._summary(row) for row in rows], "total": total}

    def busy(self) -> bool:
        if not self.path.exists():
            return False
        with self._db() as db:
            return db.execute("SELECT 1 FROM transcripts WHERE status IN ('queued','running') AND deleted_at IS NULL LIMIT 1").fetchone() is not None

    def media_file(self, transcript_id: str) -> tuple[Path, dict]:
        media = json.loads(self._row(transcript_id)["media"] or "null")
        if not media:
            raise problem("media_missing", "This transcript has no recording.", "Esta transcripción no tiene grabación.", 404)
        path = self.media / media["file"] if media.get("file") else Path(media["path"])
        if not path.is_file():
            raise problem("media_missing", "The recording is no longer where it was.",
                          "La grabación ya no está donde estaba.", 404)
        return path, media

    # ---------------------------------------------------------------- creation --
    @staticmethod
    def suffix(name: str) -> str:
        suffix = Path(name).suffix.lower()
        if suffix not in SUFFIXES:
            raise problem("unsupported_media", "Use an audio or video file: WAV, MP3, M4A, OGG, FLAC, WebM, MP4, MKV or MOV.",
                          "Usa un archivo de audio o vídeo: WAV, MP3, M4A, OGG, FLAC, WebM, MP4, MKV o MOV.", 415)
        return suffix

    def incoming(self, name: str) -> tuple[str, Path]:
        """A new identifier and the file where its recording has to be written."""
        suffix = self.suffix(name)
        with self._db():
            pass
        transcript_id = uuid4().hex[:16]
        return transcript_id, self.media / (transcript_id + suffix)

    def create(
        self, *, title: str = "", source: str = "upload", language: str = "auto", vocabulary: list[str] | None = None,
        person_id: str | None = None, initial_prompt: str = "", start_ms: int = 0, end_ms: int | None = None,
        transcript_id: str | None = None, file: Path | None = None, path: str | None = None, name: str = "",
        segments: list[dict] | None = None, document: str = "", duration_ms: int | None = None,
        origin: dict | None = None, asset: dict | None = None, sha256: str | None = None,
    ) -> dict:
        media = None
        if file is not None:
            if not 0 < file.stat().st_size <= MAX_MEDIA_BYTES:
                raise problem("invalid_audio", "The recording is empty or larger than 4 GiB.",
                              "La grabación está vacía o supera los 4 GiB.")
            media = {"file": file.name, "name": name or file.name}
        elif path is not None:
            file = Path(path)
            self.suffix(file.name)
            if not file.is_absolute() or unsafe_file(file, lang="en") or not file.is_file():
                raise problem("invalid_audio", "Provide the absolute path of a readable audio or video file.",
                              "Indica la ruta absoluta de un archivo de audio o vídeo que se pueda leer.")
            media = {"path": str(file), "name": name or file.name}
        if media is not None:
            media.update(mime=(asset or {}).get("mime") or MIMES.get(file.suffix.lower(), "application/octet-stream"),
                         size_bytes=file.stat().st_size, sha256=sha256)
            if asset:
                media["asset"] = asset
        elif segments is None and not document.strip():
            raise problem("invalid_arguments", "Provide a recording, its phrases or a text.",
                          "Indica una grabación, sus frases o un texto.")
        ready = segments is not None or media is None
        items = self._checked(segments or [])
        options = SpeechOptions(language=language or "auto", vocabulary=vocabulary or [], person_id=person_id)
        transcript_id = transcript_id or uuid4().hex[:16]
        stamp = now()
        if duration_ms is None and items:
            duration_ms = items[-1]["end_ms"]
        with self._db() as db:
            db.execute(
                """INSERT INTO transcripts(id, title, source, status, progress, options, language, duration_ms, start_ms, end_ms,
                   media, document, segments, origin, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (transcript_id, (title or Path(name or (file.name if file else "")).stem
                                 or short_title(" ".join((document or (items[0]["text"] if items else "")).split())))[:200],
                 source, "done" if ready else "queued", 1.0 if ready else 0.0,
                 json.dumps({**options.model_dump(exclude={"context"}), "initial_prompt": initial_prompt}, ensure_ascii=False),
                 "" if language == "auto" else language, duration_ms, start_ms, end_ms,
                 json.dumps(media, ensure_ascii=False) if media else None, document.strip(),
                 json.dumps(items, ensure_ascii=False), json.dumps(origin, ensure_ascii=False) if origin else None, stamp, stamp),
            )
        if not ready:
            self._submit(transcript_id)
        return self.view(transcript_id)

    def attach(self, transcript_id: str, file: Path, name: str, sha256: str) -> dict:
        row = self._row(transcript_id)
        previous = json.loads(row["media"] or "null")
        # A dictation grows while the person continues it; an uploaded recording is never replaced.
        if previous and row["source"] != "dictation":
            raise problem("media_present", "This transcript already has a recording.", "Esta transcripción ya tiene grabación.", 409)
        media = {"file": file.name, "name": name, "mime": MIMES.get(file.suffix.lower(), "application/octet-stream"),
                 "size_bytes": file.stat().st_size, "sha256": sha256}
        self._update(transcript_id, media=json.dumps(media, ensure_ascii=False))
        if previous and previous.get("file"):
            try:
                (self.media / previous["file"]).unlink(missing_ok=True)
            except OSError:
                # Someone is still listening to the earlier version.
                log.info("An earlier dictation recording is in use and stays on disk")
        return self.view(transcript_id)

    def _submit(self, transcript_id: str) -> None:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="boltagon-transcripts")
            self._cancel[transcript_id] = Event()
            self._executor.submit(self._work, transcript_id)

    def _work(self, transcript_id: str) -> None:
        cancel = self._cancel[transcript_id]
        try:
            row = self._row(transcript_id)
            if cancel.is_set():
                raise Cancelled
            path, _ = self.media_file(transcript_id)
            options = json.loads(row["options"])
            prompt = options.pop("initial_prompt", "")
            self._update(transcript_id, status="running", error=None)
            total_s = row["end_ms"] / 1000 if row["end_ms"] is not None else media_seconds(path)
            last = [0.0]

            def progress(fraction: float, segments: list[dict]) -> None:
                if monotonic() - last[0] < 1.0:
                    return
                last[0] = monotonic()
                self._update(transcript_id, progress=fraction, segments=json.dumps(self._keyed(segments), ensure_ascii=False))

            result = self.transcriber.run(
                path, SpeechOptions(**options), start_s=row["start_ms"] / 1000, total_s=total_s, initial_prompt=prompt,
                end_s=None if row["end_ms"] is None else row["end_ms"] / 1000, cancel=cancel, on_progress=progress,
            )
            self._update(
                transcript_id, status="done", progress=1.0, language=result["language"], model=result["model"],
                duration_ms=round((total_s if total_s else result["duration_s"]) * 1000),
                segments=json.dumps(self._keyed(result["segments"]), ensure_ascii=False),
            )
        except Cancelled:
            self._update(transcript_id, status="cancelled")
        except AppError as exc:
            if exc.code == "transcript_missing":
                return
            self._fail(transcript_id, exc.code, exc.message, exc.details)
        except Exception as exc:  # noqa: BLE001 - the row always says how the work ended
            log.exception("A recording could not be transcribed")
            self._fail(transcript_id, "transcription_failed", f"{type(exc).__name__}: {exc}"[:300], {})
        finally:
            self._cancel.pop(transcript_id, None)

    def _fail(self, transcript_id: str, code: str, message: str, details: dict) -> None:
        spanish = (details.get("details") or {}).get("message_es") if isinstance(details.get("details"), dict) else None
        self._update(transcript_id, status="error", error=json.dumps(
            {"code": code, "message": message, "cause": details.get("cause"), "message_es": spanish}, ensure_ascii=False))

    @staticmethod
    def _keyed(segments: list[dict]) -> list[dict]:
        return [{"key": f"p{index}", **item} for index, item in enumerate(segments, 1)]

    @staticmethod
    def _checked(segments: list[dict]) -> list[dict]:
        if len(segments) > MAX_SEGMENTS:
            raise problem("too_many_segments", "Too many phrases.", "Demasiadas frases.")
        result, seen = [], set()
        for index, item in enumerate(segments, 1):
            start, end = int(item["start_ms"]), int(item["end_ms"])
            if not 0 <= start < end:
                raise problem("invalid_interval", "Each phrase needs an end after its start.",
                              "Cada frase necesita un final posterior a su comienzo.")
            key = str(item.get("key") or f"p{index}")
            while key in seen:
                key = uuid4().hex[:8]
            seen.add(key)
            clean = {"key": key, "start_ms": start, "end_ms": end, "text": " ".join(str(item.get("text") or "").split()),
                     "language": str(item.get("language") or ""), "words": item.get("words") or []}
            if item.get("speaker"):
                clean["speaker"] = str(item["speaker"]).strip()[:80]
            result.append(clean)
        return sorted(result, key=lambda item: (item["start_ms"], item["end_ms"]))

    # ---------------------------------------------------------------- review --
    def _write(self, transcript_id: str, change: Callable[[dict, list[dict]], dict | None], revision: int | None = None) -> dict:
        """Apply one reviewed change, keeping the previous state for undo."""
        with self._lock:
            row = self._row(transcript_id)
            if row["status"] in ACTIVE:
                raise problem("transcript_busy", "Wait for the transcription to finish before editing it.",
                              "Espera a que termine la transcripción para corregirla.", 409)
            if revision is not None and revision != row["revision"]:
                raise problem("revision_conflict", "The transcript changed in the meantime.",
                              "La transcripción ha cambiado mientras tanto.", 409, revision=row["revision"])
            segments = json.loads(row["segments"])
            before = canonical({key: row[key] for key in ("title", "document", "segments")})
            values = change(row, segments) or {}
            values.setdefault("segments", json.dumps(self._checked(segments), ensure_ascii=False))
            if all(row[key] == value for key, value in values.items()):
                return self.view(transcript_id)
            with self._db() as db:
                db.execute("INSERT OR REPLACE INTO history VALUES (?,?,?)", (transcript_id, row["revision"], before))
                db.execute("DELETE FROM history WHERE transcript_id=? AND revision<=?", (transcript_id, row["revision"] - HISTORY))
            self._update(transcript_id, revision=row["revision"] + 1, **values)
        return self.view(transcript_id)

    def rename(self, transcript_id: str, *, title: str | None = None, document: str | None = None,
               revision: int | None = None) -> dict:
        values = {}
        if title is not None:
            values["title"] = title.strip()[:200] or "—"
        if document is not None:
            values["document"] = document.strip()
        return self._write(transcript_id, lambda row, segments: dict(values), revision)

    @staticmethod
    def _find(segments: list[dict], key: str) -> int:
        for index, item in enumerate(segments):
            if item["key"] == key:
                return index
        raise problem("segment_missing", "That phrase no longer exists.", "Esa frase ya no existe.", 404)

    def edit(self, transcript_id: str, key: str, *, text: str | None = None, speaker: str | None = None,
             language: str | None = None, start_ms: int | None = None, end_ms: int | None = None,
             revision: int | None = None) -> dict:
        def change(_, segments):
            item = segments[self._find(segments, key)]
            if text is not None:
                item["text"] = " ".join(text.split())
                item["words"] = realigned(item["words"], item["text"], item["start_ms"], item["end_ms"])
            if speaker is not None:
                item["speaker"] = speaker.strip()[:80]
            if language is not None:
                item["language"] = language
            if start_ms is not None:
                item["start_ms"] = start_ms
            if end_ms is not None:
                item["end_ms"] = end_ms
        return self._write(transcript_id, change, revision)

    def merge(self, transcript_id: str, key: str, revision: int | None = None) -> dict:
        """Join a phrase with the one after it."""
        def change(_, segments):
            index = self._find(segments, key)
            if index + 1 >= len(segments):
                raise problem("segment_last", "There is no later phrase to join.", "No hay una frase posterior que unir.")
            item, other = segments[index], segments.pop(index + 1)
            aligned = bool(item["words"] and other["words"])
            item.update(end_ms=max(item["end_ms"], other["end_ms"]), text=f"{item['text']} {other['text']}".strip(),
                        words=item["words"] + other["words"] if aligned else [])
        return self._write(transcript_id, change, revision)

    def split(self, transcript_id: str, key: str, word: int, revision: int | None = None) -> dict:
        """Cut a phrase before the word with that index, at the time it was spoken."""
        def change(_, segments):
            index = self._find(segments, key)
            item = segments[index]
            tokens = item["text"].split(" ")
            if not 0 < word < len(tokens):
                raise problem("invalid_split", "Choose a word inside the phrase.", "Elige una palabra dentro de la frase.")
            if len(item["words"]) == len(tokens):
                at = item["words"][word]["start_ms"]
            else:
                share = len(" ".join(tokens[:word])) / max(1, len(item["text"]))
                at = round(item["start_ms"] + (item["end_ms"] - item["start_ms"]) * share)
            at = min(max(at, item["start_ms"] + 1), item["end_ms"] - 1)
            later = {**item, "key": uuid4().hex[:8], "start_ms": at, "text": " ".join(tokens[word:]),
                     "words": item["words"][word:] if len(item["words"]) == len(tokens) else []}
            item.update(end_ms=at, text=" ".join(tokens[:word]),
                        words=item["words"][:word] if len(item["words"]) == len(tokens) else [])
            segments.insert(index + 1, later)
        return self._write(transcript_id, change, revision)

    def remove_segment(self, transcript_id: str, key: str, revision: int | None = None) -> dict:
        def change(_, segments):
            segments.pop(self._find(segments, key))
        return self._write(transcript_id, change, revision)

    def add_segment(self, transcript_id: str, segment: dict, revision: int | None = None) -> dict:
        """Put a phrase in its place in time."""
        return self._write(transcript_id, lambda _, segments: segments.append({**segment, "words": segment.get("words") or []}), revision)

    def replace_segments(self, transcript_id: str, segments: list[dict], revision: int | None = None) -> dict:
        items = json.dumps(self._checked(segments), ensure_ascii=False)
        return self._write(transcript_id, lambda row, _: {"segments": items}, revision)

    def replace_text(self, transcript_id: str, find: str, replacement: str, *, speaker: bool = False,
                     revision: int | None = None) -> dict:
        """Correct a name everywhere, in the phrases and in the final text, or rename a speaker."""
        pattern = re.compile(rf"(?<!\w){re.escape(find)}(?!\w)", re.IGNORECASE)
        count = [0]

        def swap(text: str) -> str:
            changed, found = pattern.subn(lambda _: replacement, text)
            count[0] += found
            return changed

        def change(row, segments):
            for item in segments:
                if speaker:
                    if item.get("speaker", "") == find:
                        item["speaker"] = replacement
                        count[0] += 1
                    continue
                changed = swap(item["text"])
                if changed != item["text"]:
                    item["text"] = " ".join(changed.split())
                    item["words"] = realigned(item["words"], item["text"], item["start_ms"], item["end_ms"])
            return None if speaker else {"document": swap(row["document"])}

        result = self._write(transcript_id, change, revision)
        return {**result, "replaced": count[0]}

    def undo(self, transcript_id: str) -> dict:
        with self._lock:
            row = self._row(transcript_id)
            with self._db() as db:
                before = db.execute("SELECT * FROM history WHERE transcript_id=? ORDER BY revision DESC LIMIT 1",
                                    (transcript_id,)).fetchone()
                if before is None:
                    raise problem("nothing_to_undo", "There is no change to undo.", "No hay cambios que deshacer.", 409)
                db.execute("DELETE FROM history WHERE transcript_id=? AND revision=?", (transcript_id, before["revision"]))
            self._update(transcript_id, revision=row["revision"] + 1, **json.loads(before["state"]))
        return self.view(transcript_id)

    def listen_again(self, transcript_id: str, key: str, language: str | None = None) -> dict:
        """Recognise one phrase again from the recording and return the proposal without saving it."""
        row = self._row(transcript_id)
        segments = json.loads(row["segments"])
        item = segments[self._find(segments, key)]
        path, _ = self.media_file(transcript_id)
        options = json.loads(row["options"])
        prompt = options.pop("initial_prompt", "")
        options["language"] = language or item["language"] or row["language"] or "auto"
        result = self.transcriber.run(path, SpeechOptions(**options), start_s=max(0, item["start_ms"] - 150) / 1000,
                                      end_s=(item["end_ms"] + 150) / 1000, initial_prompt=prompt)
        return {"key": key, "text": result["text"], "language": result["language"], "current": item["text"]}

    def retry(self, transcript_id: str, language: str | None = None) -> dict:
        row = self._row(transcript_id)
        if row["status"] in ACTIVE:
            return self.view(transcript_id)
        self.media_file(transcript_id)
        options = json.loads(row["options"])
        if language:
            options["language"] = language
        if json.loads(row["segments"]):
            with self._db() as db:
                db.execute("INSERT OR REPLACE INTO history VALUES (?,?,?)", (transcript_id, row["revision"], canonical(
                    {key: row[key] for key in ("title", "document", "segments")})))
        self._update(transcript_id, status="queued", progress=0.0, error=None, options=json.dumps(options, ensure_ascii=False),
                     revision=row["revision"] + 1)
        self._submit(transcript_id)
        return self.view(transcript_id)

    def cancel(self, transcript_id: str) -> dict:
        row = self._row(transcript_id)
        if row["status"] in ACTIVE:
            event = self._cancel.get(transcript_id)
            if event is not None:
                event.set()
            if row["status"] == "queued":
                self._update(transcript_id, status="cancelled")
        return self.view(transcript_id)

    def delete(self, transcript_id: str) -> dict:
        self._row(transcript_id)
        event = self._cancel.get(transcript_id)
        if event is not None:
            event.set()
        self._update(transcript_id, deleted_at=now())
        return {"ok": True, "id": transcript_id, "deleted": True, "restorable_days": KEEP_DELETED.days}

    def restore(self, transcript_id: str) -> dict:
        self._row(transcript_id, deleted=True)
        self._update(transcript_id, deleted_at=None)
        return self.view(transcript_id)

    # ---------------------------------------------------------------- export --
    def export(self, transcript_id: str, kind: str, *, speakers: bool = True) -> tuple[str, str, str]:
        if kind not in EXPORTS:
            raise problem("invalid_format", "Use srt, vtt, txt, md or json.", "Usa srt, vtt, txt, md o json.")
        row = self._row(transcript_id)
        segments = json.loads(row["segments"])
        if kind in ("srt", "vtt"):
            write = subs.to_srt if kind == "srt" else subs.to_vtt
            text = write(subtitle_cues(segments), speakers=speakers)
        elif kind == "json":
            text = json.dumps(self.document_json(row), ensure_ascii=False, indent=1)
        else:
            text = row["document"] or self._paragraphs(segments, speakers)
            if kind == "md":
                # The title that a note takes from its own first words would only repeat them.
                own = row["source"] == "dictation" and text.startswith(row["title"].rstrip("…").rstrip())
                text = f"{text}\n" if own else f"# {row['title']}\n\n{text}\n"
        name = re.sub(r"[^\w .-]+", "_", row["title"]).strip(" ._") or row["id"]
        return text, f"{name[:80]}.{kind}", EXPORTS[kind]

    @staticmethod
    def _paragraphs(segments: list[dict], speakers: bool) -> str:
        paragraphs: list[str] = []
        previous = None
        for item in segments:
            speaker = item.get("speaker") or ""
            if previous is None or speaker != (previous.get("speaker") or "") or item["start_ms"] - previous["end_ms"] > 2000:
                paragraphs.append(f"{speaker}: {item['text']}" if speakers and speaker else item["text"])
            else:
                paragraphs[-1] += " " + item["text"]
            previous = item
        return "\n\n".join(paragraphs)

    @staticmethod
    def contract_segments(segments: list[dict]) -> list[dict]:
        return [{key: item[key] for key in ("key", "start_ms", "end_ms", "text", "speaker") if item.get(key) not in (None, "")}
                for item in segments if item["text"]]

    def document_json(self, row: dict, asset: dict | None = None) -> dict:
        media = json.loads(row["media"] or "null") or {}
        result = {"language": row["language"], "segments": self.contract_segments(json.loads(row["segments"]))}
        asset = asset or media.get("asset")
        if asset:
            result["media"] = asset
        return result

    # ---------------------------------------------------------------- family --
    def _tool(self, app: str, tool: str, arguments: dict, timeout_s: float = 30) -> dict:
        if self.call is None:
            raise Deliverable("no_hub")
        try:
            return self.call(app, tool, arguments, timeout_s)
        except AppError as exc:
            log.info("%s.%s did not answer (%s)", app, tool, exc.code)
            raise Deliverable(f"{app}_{exc.code}") from exc

    def _upload(self, project: dict, data: bytes, name: str, mime: str, stamp: dict) -> dict:
        """Store bytes in the Atlas project and return them as a registered family asset."""
        address = fam_open.parse(project["uri"])
        if not address or (address["app"], address["kind"]) != ("atlas", "project"):
            raise Deliverable("atlas_project_missing", False)
        digest = hashlib.sha256(data).hexdigest()
        upload_id = hashlib.sha256(f"{APP_ID}:{address['id']}:{name}:{digest}".encode()).hexdigest()[:48]
        for offset in range(0, len(data), UPLOAD_CHUNK):
            self._tool("atlas", "atlas_file_upload", {
                "project_id": address["id"], "upload_id": upload_id, "name": name, "size": len(data), "offset": offset,
                "data": base64.b64encode(data[offset:offset + UPLOAD_CHUNK]).decode("ascii"),
            }, 60)
        receipt = self._tool("atlas", "register_work_file", {
            "v": 1, "request_id": f"{upload_id}-file", "flow_id": stamp["flow_id"], "origin": stamp["origin"],
            "scope": stamp["scope"], "project": project,
            "payload": {"upload_id": upload_id, "mime": mime, "sha256": digest, "size_bytes": len(data), "label": name},
        }, 60)
        if receipt.get("status") != "done" or not receipt.get("result"):
            raise Deliverable(str(receipt.get("code") or "atlas_unavailable"), bool(receipt.get("retryable", True)))
        return {"file": receipt["result"], "mime": mime, "sha256": digest, "size_bytes": len(data)}

    def _asset_data(self, asset: dict) -> bytes:
        address = fam_open.parse(asset["file"]["uri"])
        if not address or (address["app"], address["kind"]) != ("atlas", "file"):
            raise Deliverable("revision_unavailable", False)
        if asset["size_bytes"] > MAX_ATLAS_BYTES:
            raise Deliverable("asset_too_large", False)
        answer = self._tool("atlas", "atlas_file_download", {
            "file_id": address["id"], "revision": asset["file"].get("revision") or f"sha256:{asset['sha256']}"})
        url = answer.get("download_url")
        if not isinstance(url, str):
            raise Deliverable("revision_unavailable", False)
        base = self.app_url("atlas") if self.app_url else None
        if not urlsplit(url).scheme:
            if not base:
                raise Deliverable("atlas_unavailable")
            url = urljoin(base.rstrip("/") + "/", url.lstrip("/"))
        try:
            data = self.fetch(url, MAX_ATLAS_BYTES)
        except OSError as exc:
            raise Deliverable("atlas_unavailable") from exc
        if len(data) != asset["size_bytes"] or hashlib.sha256(data).hexdigest() != asset["sha256"].lower():
            raise Deliverable("revision_unavailable", False)
        return data

    def timed_transcript(self, envelope: dict) -> dict:
        """Receive a recording by reference and answer with a JSON file of timed phrases (E08)."""
        request_id = envelope["request_id"]
        fingerprint = hashlib.sha256(canonical(envelope).encode()).hexdigest()
        with self._db() as db:
            row = db.execute("SELECT * FROM deliveries WHERE request_id=?", (request_id,)).fetchone()
            if row is None:
                pending = {"status": "pending", "request_id": request_id, "job_id": uuid4().hex[:16]}
                db.execute("INSERT INTO deliveries VALUES (?,?,?,?,?,?,?)", (
                    request_id, "timed_transcript", fingerprint, canonical(envelope), canonical(pending), None, now()))
        if row is not None and row["fingerprint"] != fingerprint:
            return {"status": "failed", "request_id": request_id, "code": "request_mismatch", "retryable": False}
        if row is not None:
            receipt = json.loads(row["receipt"])
            if receipt["status"] == "failed" and receipt.get("retryable"):
                self._receipt(request_id, {"status": "pending", "request_id": request_id, "job_id": uuid4().hex[:16]})
        return self.delivery(request_id)

    def _receipt(self, request_id: str, receipt: dict, transcript_id: str | None = None) -> dict:
        with self._db() as db:
            db.execute("UPDATE deliveries SET receipt=?, transcript_id=COALESCE(?, transcript_id), updated_at=? WHERE request_id=?",
                       (canonical(receipt), transcript_id, now(), request_id))
        return receipt

    def delivery(self, request_id: str) -> dict:
        """The receipt of a request, moving it forward when its recording is ready."""
        absent = {"status": "missing", "request_id": request_id}
        if not self.path.exists():
            return absent
        with self._delivery_lock:
            with self._db() as db:
                row = db.execute("SELECT * FROM deliveries WHERE request_id=?", (request_id,)).fetchone()
            if row is None:
                return absent
            receipt = json.loads(row["receipt"])
            if receipt["status"] != "pending":
                return receipt
            envelope = json.loads(row["envelope"])
            try:
                return self._advance(envelope, receipt, row["transcript_id"])
            except Deliverable as exc:
                return self._receipt(request_id, {"status": "failed", "request_id": request_id, "code": exc.code,
                                                  "retryable": exc.retryable})

    def _advance(self, envelope: dict, receipt: dict, transcript_id: str | None) -> dict:
        request_id, payload = envelope["request_id"], envelope["payload"]
        asset = payload["audio"]
        if payload["end_ms"] <= payload["start_ms"]:
            raise Deliverable("invalid_interval", False)
        if transcript_id is None:
            suffix = next((key for key, mime in MIMES.items() if mime == asset["mime"]), None) or \
                MIME_SUFFIX.get(asset["mime"].partition(";")[0].strip().lower())
            if suffix is None:
                raise Deliverable("unsupported_media", False)
            data = self._asset_data(asset)
            transcript_id, target = self.incoming("recording" + suffix)
            target.write_bytes(data)
            self.create(
                transcript_id=transcript_id, file=target, name=(payload.get("title") or "recording") + suffix,
                title=payload.get("title") or "", source="family", language=payload["language"], start_ms=payload["start_ms"],
                end_ms=payload["end_ms"], origin=envelope["origin"], asset=asset, sha256=asset["sha256"],
            )
            return self._receipt(request_id, receipt, transcript_id)
        row = self._row(transcript_id)
        if row["status"] in ACTIVE:
            return {**receipt, "progress": round(row["progress"], 3)}
        if row["status"] != "done":
            error = json.loads(row["error"] or "null") or {}
            raise Deliverable(error.get("code") or row["status"])
        record = self.document_json(row, asset)
        data = json.dumps(record, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
        stamp = {"flow_id": envelope["flow_id"], "origin": envelope["origin"], "scope": envelope["scope"]}
        stored = self._upload(envelope["project"], data, f"transcript-{transcript_id}.json", "application/json", stamp)
        return self._receipt(request_id, {
            "status": "done", "request_id": request_id, "result": stored["file"], "outputs": [stored["file"]],
            "details": {"language": record["language"], "segments": len(record["segments"]), "file": stored,
                        "transcript": {"uri": self.uri(transcript_id), "revision": str(row["revision"])}},
        })

    def projects(self) -> list[dict]:
        answer = self._tool("atlas", "atlas_projects", {"state": "active"}, 8)
        items = answer.get("projects") or answer.get("items") or []
        return [{"id": item["id"], "name": item.get("name") or item["id"], "sphere": item.get("sphere") or "personal",
                 "ref": {"uri": f"hoard://atlas/project/{item['id']}",
                         "revision": str(item.get("revision") or item.get("updated_at") or item.get("created") or "1")}}
                for item in items if isinstance(item, dict) and item.get("id")]

    def reachable_projects(self) -> list[dict]:
        try:
            return self.projects()
        except Deliverable:
            return []

    def send(self, transcript_id: str, target: str, project_id: str | None = None, start: bool = True) -> dict:
        """Send the reviewed phrases: meeting minutes in Talos, or the files of an Atlas project."""
        row = self._row(transcript_id)
        if row["status"] in ACTIVE:
            raise problem("transcript_busy", "Wait for the transcription to finish.", "Espera a que termine la transcripción.", 409)
        segments = self.contract_segments(json.loads(row["segments"]))
        if not segments:
            raise problem("no_speech", "There are no phrases to send.", "No hay frases que enviar.")
        app = {"minutes": "talos", "atlas": "atlas"}[target]
        try:
            project = None
            if project_id:
                project = next((item for item in self._started("atlas", start, self.projects) if item["id"] == project_id), None)
                if project is None:
                    raise Deliverable("atlas_project_missing", False)
            elif target == "atlas":
                raise Deliverable("atlas_project_missing", False)
            origin = {"uri": self.uri(transcript_id), "revision": str(row["revision"])}
            stamp = {"flow_id": f"{APP_ID}-{transcript_id}", "origin": origin,
                     "scope": {"sphere": project["sphere"] if project else "personal"}}
            request_id = f"{APP_ID}-{target}-{transcript_id}-{project_id or 'local'}-r{row['revision']}"
            asset = None
            media = json.loads(row["media"] or "null")
            if project and media:
                asset = media.get("asset")
                if not asset or media.get("project") != project_id:
                    path, _ = self.media_file(transcript_id)
                    if path.stat().st_size > MAX_ATLAS_BYTES:
                        raise Deliverable("asset_too_large", False)
                    asset = self._upload(project["ref"], path.read_bytes(), media["name"], media["mime"], stamp)
                    media.update(asset=asset, project=project_id)
                    self._update(transcript_id, media=json.dumps(media, ensure_ascii=False))
            if target == "atlas":
                tool = "register_work_file"
                data = json.dumps(self.document_json(row, asset), ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
                stored = self._upload(project["ref"], data, self.export(transcript_id, "json")[1], "application/json", stamp)
                receipt = {"status": "done", "request_id": request_id, "result": stored["file"],
                           "outputs": [stored["file"], *([asset["file"]] if asset else [])], "details": {}}
            else:
                tool = "minutes_from_segments"
                payload = {"segments": segments, "language": row["language"] or "es", "title": row["title"],
                           "started_at": row["created_at"]}
                if asset:
                    payload["media"] = asset
                envelope = {"v": 1, "request_id": request_id, **stamp, "payload": payload}
                if project:
                    envelope["project"] = project["ref"]
                receipt = self._started(app, start, lambda: self._tool(app, tool, envelope, 90))
                if receipt.get("status") == "failed":
                    raise Deliverable(str(receipt.get("code") or "rejected"), bool(receipt.get("retryable")))
        except Deliverable as exc:
            english, spanish = SEND_PROBLEMS.get(exc.code, ("The Hub does not answer.", "El Hub no responde.") if exc.code.endswith("hub_down") else
                                                 (f"The destination did not accept it ({exc.code}).", f"El destino no lo ha aceptado ({exc.code})."))
            raise problem(exc.code, english, spanish, 502 if exc.retryable else 422, retryable=exc.retryable) from exc
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO sends VALUES (?,?,?,?,?,?,?)",
                       (request_id, transcript_id, app, tool, row["revision"], canonical(receipt), now()))
        return self.view(transcript_id)

    def _started(self, app: str, start: bool, work: Callable):
        """Run ``work`` and, when its app is closed, open the app from the Hub and try again."""
        try:
            return work()
        except Deliverable as exc:
            if exc.code != f"{app}_app_down" or not start or self.start_app is None or not self.start_app(app):
                raise
        deadline = monotonic() + TIMEOUT_S
        while True:
            sleep(1.5)
            try:
                return work()
            except Deliverable as exc:
                if exc.code != f"{app}_app_down" or monotonic() > deadline:
                    raise


SEND_PROBLEMS = {
    "no_hub": ("Open Hoard Hub to send transcripts to other apps.", "Abre Hoard Hub para enviar transcripciones a otras aplicaciones."),
    "talos_app_down": ("Talos is closed. Open it from the Hub and send again.", "Talos está cerrado. Ábrelo desde el Hub y vuelve a enviar."),
    "atlas_app_down": ("Atlas is closed. Open it from the Hub and send again.", "Atlas está cerrado. Ábrelo desde el Hub y vuelve a enviar."),
    "talos_tool_missing": ("This version of Talos cannot receive phrases yet.", "Esta versión de Talos todavía no puede recibir frases."),
    "atlas_project_missing": ("Choose an Atlas project.", "Elige un proyecto de Atlas."),
    "asset_too_large": ("The recording is larger than 512 MiB. Send the phrases without a project.",
                        "La grabación supera los 512 MiB. Envía las frases sin proyecto."),
}


def short_title(text: str, limit: int = 64) -> str:
    """The first words of a text, never cut inside one. A short text is its own title."""
    if 0 < len(text) <= limit:
        return text
    first = re.split(r"(?<=[.!?…:])\s", text, maxsplit=1)[0].rstrip(".…: ")
    if len(first) <= limit:
        return first or "—"
    return first[:limit + 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def realigned(words: list[dict], text: str, start_ms: int, end_ms: int) -> list[dict]:
    """The times of a corrected phrase: each word that stays keeps its own, and the new ones share the gap they fill."""
    tokens = text.split()
    if not words or not tokens:
        return []
    result: list[dict] = []
    for tag, a, b, c, d in SequenceMatcher(None, [word["word"] for word in words], tokens, autojunk=False).get_opcodes():
        if tag == "equal":
            result.extend(words[a:b])
            continue
        if tag == "delete":
            continue
        if a < b:
            left, right = words[a]["start_ms"], words[b - 1]["end_ms"]
        else:
            left = result[-1]["end_ms"] if result else start_ms
            right = words[b]["start_ms"] if b < len(words) else end_ms
            if right - left < 60 * (d - c) and result:
                # No silence to put them in: they share the time of the word before.
                previous = result.pop()
                left, right, c = previous["start_ms"], max(right, previous["end_ms"]), c - 1
        total, used = sum(len(token) + 1 for token in tokens[c:d]), 0
        for token in tokens[c:d]:
            begin = left + (right - left) * used / total
            used += len(token) + 1
            result.append({"word": token, "start_ms": round(begin), "end_ms": round(left + (right - left) * used / total), "p": None})
    return result


def content_disposition(name: str) -> str:
    plain = name.encode("ascii", "replace").decode().replace('"', "_").replace("?", "_")
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"
