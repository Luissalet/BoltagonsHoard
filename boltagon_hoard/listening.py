"""The listening library: any text or document of the family read by a catalogue voice, kept with its place and chapters.

The phrases are spoken by :class:`~boltagon_hoard.reading.ReadingStudio`, which keeps each one by its text and its voice.
Correcting a sentence therefore speaks that sentence alone, and a restart goes on where the work stopped.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, RLock, Thread
from uuid import uuid4

from . import APP_ID
from .hoard_link.media.ffmpeg import FFmpeg
from .hoard_link.paths import unsafe_file
from .listening_text import Script, guess_language, script, units_text
from .reading import CODECS, DONE, Line, ReadingError, ReadingStudio, encode, one_line, srt
from .reading_voices import catalogue
from .transcripts import KEEP_DELETED, now, problem, short_title

log = logging.getLogger(__name__)
MAX_TEXT = 1_500_000
MAX_FILE = 200 * 1024 * 1024
DOCUMENTS = {".txt", ".md", ".markdown", ".html", ".htm", ".pdf", ".docx", ".odt", ".rtf", ".epub", ".pptx"}
MIMES = {"wav": "audio/wav", "mp3": "audio/mpeg", "m4b": "audio/mp4", "opus": "audio/ogg", "srt": "application/x-subrip",
         "md": "text/markdown", "txt": "text/plain"}
WORKING = ("queued", "speaking")
COLUMNS = ("title", "text", "voice", "lang", "speed", "engine")


def read_document(path: str | Path, name: str = "") -> tuple[str, str]:
    """``(title, text)`` of a document. Its sections become headings, so they are chapters when it is read."""
    from .hoard_link.docs.readers_lite import read_any

    file = Path(path)
    suffix = Path(name or file.name).suffix.lower()
    if suffix not in DOCUMENTS:
        raise problem("unsupported_document", "Use a text, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB or PPTX file.",
                      "Usa un archivo de texto, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB o PPTX.", 415)
    if not file.is_absolute() or unsafe_file(file, lang="en") or not file.is_file() or file.stat().st_size > MAX_FILE:
        raise problem("invalid_document", "Provide the absolute path of a readable document of up to 200 MB.",
                      "Indica la ruta absoluta de un documento que se pueda leer, de hasta 200 MB.")
    data = file.read_bytes()
    if suffix in (".txt", ".md", ".markdown"):
        from .hoard_link.docs.textclean import decode_text

        return Path(name or file.name).stem, decode_text(data)
    try:
        found = read_any(name or file.name, data)
    except Exception as exc:  # noqa: BLE001 - damaged documents fail in as many ways as there are formats
        raise problem("invalid_document", "The document could not be read.", "No se ha podido leer el documento.",
                      cause=type(exc).__name__) from exc
    text = units_text(found.get("units") or [])
    if not text.strip():
        if any("no PDF library" in note for note in found.get("notes") or ()):
            raise problem("pdf_reader_missing", "Install the «documents» extra to read PDF files.",
                          "Instala el extra «documents» para leer archivos PDF.", 503)
        raise problem("no_text", "The document has no text. If it is a scan, recognise its text first.",
                      "El documento no tiene texto. Si es un escaneo, reconoce antes su texto.")
    return (found.get("title") or "").strip() or Path(name or file.name).stem, text


class ListeningLibrary:
    def __init__(self, folder: Path, studio: ReadingStudio):
        self.folder = Path(folder)
        self.path = self.folder / "listening.sqlite3"
        self.studio = studio
        self._lock = RLock()
        self._ready = False
        self._stop = Event()
        self._jobs: dict[str, str] = {}
        self._scripts: dict[str, tuple] = {}
        self._threads: list[Thread] = []

    @contextmanager
    def _db(self):
        with self._lock:
            if not self._ready:
                self.folder.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                if not self._ready:
                    db.executescript("""
                        PRAGMA journal_mode=WAL;
                        CREATE TABLE IF NOT EXISTS readings(
                            id TEXT PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL, source TEXT, voice TEXT NOT NULL,
                            lang TEXT NOT NULL, speed REAL NOT NULL, engine TEXT NOT NULL, state TEXT NOT NULL,
                            done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0, error TEXT, result TEXT,
                            position_ms INTEGER NOT NULL DEFAULT 0, finished INTEGER NOT NULL DEFAULT 0,
                            revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
                        CREATE INDEX IF NOT EXISTS readings_created ON readings(created_at);
                    """)
                    self._ready = True
                with db:
                    yield db
            finally:
                db.close()

    def start(self) -> None:
        if not self.path.exists():
            return
        limit = (datetime.now(timezone.utc) - KEEP_DELETED).isoformat()
        with self._db() as db:
            old = [dict(row) for row in db.execute("SELECT * FROM readings WHERE deleted_at < ?", (limit,))]
            db.execute("DELETE FROM readings WHERE deleted_at < ?", (limit,))
            pending = [row["id"] for row in db.execute(
                "SELECT id FROM readings WHERE state IN ('queued','speaking') AND deleted_at IS NULL ORDER BY created_at")]
        for row in old:
            self._drop_files(row)
        for reading_id in pending:
            self._begin(reading_id)

    def close(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)

    # ---------------------------------------------------------------- rows --
    def _row(self, reading_id: str, *, deleted: bool = False) -> dict:
        row = None
        if self.path.exists():
            with self._db() as db:
                row = db.execute("SELECT * FROM readings WHERE id=?", (reading_id,)).fetchone()
        if row is None or (row["deleted_at"] and not deleted):
            raise problem("reading_missing", "This reading does not exist or was deleted.",
                          "Esta lectura no existe o se ha eliminado.", 404)
        return dict(row)

    def _update(self, reading_id: str, *, touch: bool = True, **values) -> None:
        if touch:
            values["updated_at"] = now()
        with self._db() as db:
            db.execute(f"UPDATE readings SET {', '.join(f'{key}=?' for key in values)} WHERE id=?", (*values.values(), reading_id))

    @staticmethod
    def uri(reading_id: str) -> str:
        return f"hoard://{APP_ID}/reading/{reading_id}"

    def _summary(self, row: dict) -> dict:
        result = json.loads(row["result"] or "null") or {}
        voice = catalogue().get(row["voice"])
        return {
            "id": row["id"], "uri": self.uri(row["id"]), "title": row["title"], "state": row["state"], "done": row["done"],
            "total": row["total"], "error": json.loads(row["error"] or "null"), "voice": row["voice"],
            "voice_name": voice.name if voice else row["voice"], "lang": row["lang"], "speed": row["speed"], "engine": row["engine"],
            "duration_ms": result.get("duration_ms"), "position_ms": row["position_ms"], "finished": bool(row["finished"]),
            "excerpt": one_line(re.sub(r"[#*_>`]+", "", row["text"][:600]))[:240], "source": json.loads(row["source"] or "null"),
            "revision": row["revision"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def listing(self, query: str = "", limit: int = 60, offset: int = 0) -> dict:
        if not self.path.exists():
            return {"items": [], "total": 0}
        words = query.split()
        where = "deleted_at IS NULL" + " AND (title LIKE ? OR text LIKE ?)" * len(words)
        values = [f"%{word}%" for word in words for _ in range(2)]
        with self._db() as db:
            total = db.execute(f"SELECT count(*) FROM readings WHERE {where}", values).fetchone()[0]
            rows = [dict(row) for row in db.execute(
                f"SELECT * FROM readings WHERE {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?", (*values, limit, offset))]
        return {"items": [self._summary(row) for row in rows], "total": total}

    def busy(self) -> bool:
        if not self.path.exists():
            return False
        with self._db() as db:
            return db.execute("SELECT 1 FROM readings WHERE state IN ('queued','speaking') AND deleted_at IS NULL LIMIT 1").fetchone() is not None

    def _script(self, row: dict) -> Script:
        """What is read of the text and what is left out; kept while the reading does not change."""
        key = (row["id"], row["revision"])
        if self._scripts.get(row["id"], (None,))[0] != key:
            if len(self._scripts) > 32:
                self._scripts.clear()
            self._scripts[row["id"]] = (key, script(row["text"], title=row["title"], lang=row["lang"]))
        return self._scripts[row["id"]][1]

    def view(self, reading_id: str, *, text: bool = False) -> dict:
        row = self._row(reading_id)
        result = json.loads(row["result"] or "null") or {}
        made = self._script(row)
        lines = [{"index": index, "text": item.text or item.say, "kind": item.kind, "paragraph": item.paragraph, "pause_ms": item.pause_ms,
                  **({"mark": item.mark} if item.mark else {}), **({"say": item.say} if item.say and item.text else {})}
                 for index, item in enumerate(made.phrases)]
        if row["state"] == "done":
            for line, (start, end) in zip(lines, result.get("times", ()), strict=False):
                line.update(start_ms=start, end_ms=end)
        elif reading_id in self._jobs:
            try:
                for line, clip in zip(lines, self.studio.export_clips(self._jobs[reading_id]), strict=False):
                    line.update({key: clip.get(key) for key in ("url", "state", "duration_ms")})
            except ReadingError:
                log.info("The reading's phrases are being asked for again")
        return {**self._summary(row), "chapters": result.get("chapters", []), "lines": lines,
                "skipped": [item.wire() for item in made.skipped],
                "formats": ["wav", *CODECS] if FFmpeg().available() else ["wav"], **({"text": row["text"]} if text else {})}

    # ---------------------------------------------------------------- work --
    def create(self, *, title: str = "", text: str | None = None, path: str | None = None, name: str = "", voice: str | None = None,
               lang: str | None = None, speed: float = 1.0, engine: str = "cpu", source: dict | None = None) -> dict:
        found = ""
        if path is not None:
            found, text = read_document(path, name)
        text = (text or "").replace("\x00", "").strip()
        if len(text) > MAX_TEXT:
            raise problem("text_too_long", "The text is longer than 1,500,000 characters.", "El texto supera 1.500.000 caracteres.", 413)
        heading = re.search(r"^\s{0,3}#{1,2}\s+(.+?)\s*#*\s*$", text[:4000], re.MULTILINE)
        first = one_line(text[:300])
        title = one_line(title or found or (heading.group(1) if heading else "") or short_title(first))[:200]
        lang = lang or guess_language(text)
        voice = voice or self.default_voice()
        if voice not in catalogue():
            raise problem("reading_voice_unknown", "That voice is not in the reading catalogue.", "Esa voz no está en el catálogo de lectura.")
        if not script(text, title=title).phrases:
            raise problem("no_text", "There is nothing to read.", "No hay nada que leer.")
        reading_id, stamp = uuid4().hex[:16], now()
        with self._db() as db:
            db.execute("INSERT INTO readings(id, title, text, source, voice, lang, speed, engine, state, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,'queued',?,?)",
                       (reading_id, title, text, json.dumps(source, ensure_ascii=False) if source else None, voice, lang,
                        speed, engine, stamp, stamp))
        self._begin(reading_id)
        return self.view(reading_id)

    def default_voice(self) -> str:
        """The voice of the last reading, or the narrator of the catalogue."""
        if self.path.exists():
            with self._db() as db:
                row = db.execute("SELECT voice FROM readings ORDER BY created_at DESC LIMIT 1").fetchone()
            if row and row["voice"] in catalogue():
                return row["voice"]
        return "clara"

    def _lines(self, row: dict) -> list[Line]:
        return [Line(item.text or item.say, row["voice"], row["lang"], row["speed"], key=str(index), pause_ms=item.pause_ms, mark=item.mark, say=item.say)
                for index, item in enumerate(self._script(row).phrases)]

    def _begin(self, reading_id: str) -> None:
        row = self._row(reading_id)
        old = self._jobs.pop(reading_id, None)
        if old is not None:
            try:
                self.studio.cancel_export(old)
            except ReadingError:
                pass
        try:
            job = self.studio.export(self._lines(row), title=row["title"], engine=row["engine"])
        except ReadingError as exc:
            self._update(reading_id, state="error", error=json.dumps(exc.wire(), ensure_ascii=False))
            return
        self._jobs[reading_id] = job["export_id"]
        self._update(reading_id, state="speaking", error=None, done=job["done"], total=job["total"], touch=False)
        thread = Thread(target=self._follow, args=(reading_id, job["export_id"]), name="listening", daemon=True)
        self._threads = [item for item in self._threads if item.is_alive()] + [thread]
        thread.start()

    def _follow(self, reading_id: str, export_id: str) -> None:
        done = -1
        while not self._stop.wait(0.25):
            job = self.studio.export_view(export_id)
            if self._jobs.get(reading_id) != export_id:
                return
            if job["state"] in DONE:
                break
            if job["done"] != done:
                done = job["done"]
                self._update(reading_id, done=done, touch=False)
        else:
            return  # A restart goes on from the phrases already spoken.
        if job["state"] == "done":
            files = {item["kind"]: item["path"] for item in job["files"]}
            marks = json.loads(Path(files["marks"]).read_text(encoding="utf-8"))
            previous = self._row(reading_id, deleted=True)
            before = json.loads(previous["result"] or "null") or {}
            result = {"duration_ms": job["duration_ms"], "chapters": job["chapters"], "audio": self._relative(files["audio"]),
                      "times": [[line["start_ms"], line["end_ms"]] for line in marks["lines"]]}
            self._update(reading_id, state="done", done=job["total"], result=json.dumps(result, ensure_ascii=False), error=None,
                         position_ms=min(previous["position_ms"], job["duration_ms"]))
            if before.get("audio") and before["audio"] != result["audio"]:
                self._remove(before["audio"])
        else:
            self._update(reading_id, state=job["state"], error=json.dumps(job["error"], ensure_ascii=False) if job["error"] else None)
        self._jobs.pop(reading_id, None)

    def _relative(self, path: str) -> str:
        return str(Path(path).relative_to(self.studio.folder).as_posix())

    def _remove(self, audio: str) -> None:
        folder = (self.studio.folder / audio).parent
        if folder.parent == self.studio.folder / "exports":
            shutil.rmtree(folder, ignore_errors=True)

    def _drop_files(self, row: dict) -> None:
        result = json.loads(row["result"] or "null") or {}
        if result.get("audio"):
            self._remove(result["audio"])

    def ahead(self, reading_id: str, start: int, count: int = 12) -> dict:
        """Speak from this phrase first, because somebody is waiting to hear it."""
        row = self._row(reading_id)
        if row["state"] in WORKING:
            lines = self._lines(row)[start:start + count]
            if lines:
                try:
                    self.studio.prepare(lines, engine=row["engine"], session=f"listening-{reading_id}", urgent=3)
                except ReadingError as exc:
                    raise problem(exc.code, exc.en, exc.es, exc.status) from exc
        return {"ok": True}

    # ---------------------------------------------------------------- changes --
    def edit(self, reading_id: str, *, title: str | None = None, text: str | None = None, voice: str | None = None,
             lang: str | None = None, speed: float | None = None, engine: str | None = None, position_ms: int | None = None,
             finished: bool | None = None) -> dict:
        row = self._row(reading_id)
        if position_ms is not None or finished is not None:
            # The place in the audio is not a change of the reading.
            self._update(reading_id, touch=False, **{key: value for key, value in (
                ("position_ms", position_ms), ("finished", None if finished is None else int(finished))) if value is not None})
        if voice is not None and voice not in catalogue():
            raise problem("reading_voice_unknown", "That voice is not in the reading catalogue.", "Esa voz no está en el catálogo de lectura.")
        if text is not None and not script(text).phrases:
            raise problem("no_text", "There is nothing to read.", "No hay nada que leer.")
        wanted = {"title": one_line(title)[:200] or "—" if title is not None else None, "text": text, "voice": voice, "lang": lang,
                  "speed": speed, "engine": engine}
        values = {key: value for key, value in wanted.items() if value is not None and value != row[key]}
        if values:
            self._update(reading_id, revision=row["revision"] + 1, **values)
            if values.keys() - {"title"}:
                self._update(reading_id, state="queued", done=0)
                self._begin(reading_id)
        return self.view(reading_id)

    def retry(self, reading_id: str) -> dict:
        if self._row(reading_id)["state"] not in WORKING:
            self._begin(reading_id)
        return self.view(reading_id)

    def cancel(self, reading_id: str) -> dict:
        self._row(reading_id)
        job = self._jobs.get(reading_id)
        if job is not None:
            self.studio.cancel_export(job)
            self._jobs.pop(reading_id, None)
            self._update(reading_id, state="cancelled")
        return self.view(reading_id)

    def delete(self, reading_id: str) -> dict:
        self.cancel(reading_id)
        self._update(reading_id, deleted_at=now())
        return {"ok": True, "id": reading_id, "deleted": True, "restorable_days": KEEP_DELETED.days}

    def restore(self, reading_id: str) -> dict:
        self._row(reading_id, deleted=True)
        self._update(reading_id, deleted_at=None)
        return self.view(reading_id)

    # ---------------------------------------------------------------- files --
    def audio(self, reading_id: str) -> Path:
        result = json.loads(self._row(reading_id)["result"] or "null") or {}
        path = self.studio.folder / result["audio"] if result.get("audio") else None
        if path is None or not path.is_file():
            raise problem("audio_missing", "The audio is not ready.", "El audio no está listo.", 404)
        return path

    def file(self, reading_id: str, kind: str) -> tuple[Path | str, str, str]:
        """``(path or text, name, mime)`` of the reading in one of its formats."""
        row = self._row(reading_id)
        name = re.sub(r"[^\w .-]+", "_", row["title"]).strip(" ._")[:80] or row["id"]
        if kind == "md":
            return row["text"], f"{name}.md", MIMES[kind]
        if kind == "txt":
            return "\n".join(item.text or item.say for item in self._script(row).phrases), f"{name}.txt", MIMES[kind]
        if kind not in MIMES:
            raise problem("invalid_format", "Use wav, mp3, m4b, opus, srt, md or txt.", "Usa wav, mp3, m4b, opus, srt, md o txt.")
        wav = self.audio(reading_id)
        result = json.loads(row["result"])
        if kind == "srt":
            return srt([{"text": item.text or item.say, "start_ms": start, "end_ms": end}
                        for item, (start, end) in zip(self._script(row).phrases, result["times"], strict=False)]), f"{name}.srt", MIMES[kind]
        if kind == "wav":
            return wav, f"{name}.wav", MIMES[kind]
        target = wav.with_suffix("." + kind)
        with self._lock:
            if not target.is_file():
                if not FFmpeg().available():
                    raise problem("reading_format", "That audio format needs FFmpeg, which was not found.",
                                  "Ese formato necesita FFmpeg y no se ha encontrado.", 503)
                partial = target.with_name("part-" + target.name)
                encode(wav, partial, title=row["title"], chapters=result["chapters"], duration_ms=result["duration_ms"])
                partial.replace(target)
        return target, f"{name}.{kind}", MIMES[kind]
