"""The listening library: any text, document or recording of the family, kept to listen with its place, chapters and marks.

The phrases of a text are spoken by :class:`~boltagon_hoard.reading.ReadingStudio`, which keeps each one by its text and its
voice. Correcting a sentence therefore speaks that sentence alone, and a restart goes on where the work stopped. A recording
that already has sound is kept as it is. Which ones come next, and when they are prepared, is up to
:class:`~boltagon_hoard.listening_list.ListeningList`.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, RLock, Thread
from time import time
from uuid import uuid4

from . import APP_ID
from .hoard_link.agentkit import AppError
from .hoard_link.media.ffmpeg import FFmpeg
from .hoard_link.paths import unsafe_file
from .listening_text import Phrase, Script, guess_language, script, units_text
from .reading import CODECS, DONE, Line, ReadingError, ReadingStudio, can_encode, encode, one_line, srt
from .reading_voices import catalogue, likeness
from .transcripts import KEEP_DELETED, now, problem, short_title

log = logging.getLogger(__name__)
MAX_TEXT = 1_500_000
MAX_FILE = 200 * 1024 * 1024
DOCUMENTS = {".txt", ".md", ".markdown", ".html", ".htm", ".pdf", ".docx", ".odt", ".rtf", ".epub", ".pptx"}
MIMES = {"wav": "audio/wav", "mp3": "audio/mpeg", "m4a": "audio/mp4", "m4b": "audio/mp4", "opus": "audio/ogg", "srt": "application/x-subrip",
         "md": "text/markdown", "txt": "text/plain"}
WORKING = ("queued", "speaking")
PENDING = ("waiting", "writing", *WORKING)      # it will have sound without anybody doing anything
# A recording in one of these plays in any browser and is kept as it came.
PLAYS = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4", ".aac": "audio/aac"}
MS_PER_LETTER = {"es": 66.0, "en": 62.0}        # until there are readings of this library to measure
NEW_COLUMNS = {
    "kind": "TEXT NOT NULL DEFAULT 'text'", "queue": "REAL", "place_at": "REAL NOT NULL DEFAULT 0", "place_by": "TEXT", "place_text": "TEXT",
    "heard_at": "TEXT", "talk": "TEXT", "voice_b": "TEXT", "media": "TEXT", "letters": "INTEGER NOT NULL DEFAULT 0",
}


MIN_TALK = 400         # letters under which there is nothing to discuss
REACTION_MS = 1600     # what it takes to hear something worth keeping and touch the screen


def second_voice(first: str) -> str:
    """The voice that sounds least like the first, for the other side of a conversation."""
    voices = catalogue()
    if first not in voices:
        first = "clara"
    plain = [voice for voice in voices.values() if voice.gender != "neutral" and voice.age in ("young", "adult", "mature") and voice.id != first]
    return min(plain, key=lambda voice: (likeness(voices[first], voice), voice.id)).id


def talk_lines(talk: dict) -> list[list[dict]]:
    """The passages each spoken line of a conversation leans on, in the order of its phrases."""
    return [turn.get("refs", []) for section in talk.get("sections", ()) for turn in section["turns"] for _ in turn["lines"]]


def talk_script(talk: dict, lang: str) -> Script:
    made, paragraph = Script(lang), 0
    for section in talk.get("sections", ()):
        for number, turn in enumerate(section["turns"]):
            paragraph += 1
            for index, text in enumerate(turn["lines"]):
                last = index + 1 == len(turn["lines"])
                made.phrases.append(Phrase(text, 260 if last else 160, section["title"] if not number and not index else "", "text", paragraph, "", turn["who"]))
        if made.phrases:
            made.phrases[-1] = replace(made.phrases[-1], pause_ms=1100)
    return made


def sound_script(lines, lang: str) -> Script:
    return Script(lang, [Phrase(line["text"], 0, "", "text", index, "", line.get("who", "")) for index, line in enumerate(lines)])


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
        self._lock, self._encoding = RLock(), RLock()
        self._ready = False
        self._stop = Event()
        self._jobs: dict[str, str] = {}
        self._scripts: dict[str, tuple] = {}
        self._ms_per_letter: dict[str, float] = {}
        self.changed = lambda reading_id, what: None        # the list wants to know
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
                        CREATE TABLE IF NOT EXISTS marks(
                            id TEXT PRIMARY KEY, reading_id TEXT NOT NULL, line INTEGER NOT NULL, at_ms INTEGER NOT NULL, quote TEXT NOT NULL,
                            before TEXT NOT NULL, after TEXT NOT NULL, note TEXT NOT NULL, made_at TEXT NOT NULL, state TEXT NOT NULL, kept TEXT);
                        CREATE INDEX IF NOT EXISTS marks_reading ON marks(reading_id, at_ms);
                        CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
                    """)
                    have = {column["name"] for column in db.execute("PRAGMA table_info(readings)")}
                    for name, kind in NEW_COLUMNS.items():
                        if name not in have:
                            db.execute(f"ALTER TABLE readings ADD COLUMN {name} {kind}")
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
            db.execute("UPDATE readings SET state='waiting' WHERE state='writing'")
        for row in old:
            self._drop_files(row)
        for reading_id in pending:
            self.begin(reading_id)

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
            "kind": row["kind"], "queued": row["queue"] is not None, "place_at": row["place_at"], "place_by": row["place_by"], "heard_at": row["heard_at"],
            "length_ms": self.length(row), "chapters_count": len(result.get("chapters", ())),
            **({"voice_b": row["voice_b"]} if row["kind"] == "talk" else {}),
        }

    def length(self, row: dict) -> int:
        """How long it lasts, or how long it will last."""
        known = (json.loads(row["result"] or "null") or {}).get("duration_ms")
        if known:
            return known
        lang = row["lang"][:2].lower()
        return round(row["letters"] * self._ms_per_letter.get(lang, MS_PER_LETTER.get(lang, 64.0)) / row["speed"])

    def _learn_length(self, row: dict, duration_ms: int) -> None:
        if row["letters"] > 400:
            lang, each = row["lang"][:2].lower(), duration_ms * row["speed"] / row["letters"]
            self._ms_per_letter[lang] = 0.6 * self._ms_per_letter.get(lang, each) + 0.4 * each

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
            if row["kind"] == "talk":
                made = talk_script(json.loads(row["talk"] or "null") or {}, row["lang"])
            elif row["kind"] == "sound":
                made = sound_script((json.loads(row["result"] or "null") or {}).get("lines", ()), row["lang"])
            else:
                made = script(row["text"], title=row["title"], lang=row["lang"])
            self._scripts[row["id"]] = (key, made)
        return self._scripts[row["id"]][1]

    def view(self, reading_id: str, *, text: bool = False) -> dict:
        row = self._row(reading_id)
        result = json.loads(row["result"] or "null") or {}
        made = self._script(row)
        lines = [{"index": index, "text": item.text or item.say, "kind": item.kind, "paragraph": item.paragraph, "pause_ms": item.pause_ms,
                  **({"mark": item.mark} if item.mark else {}), **({"say": item.say} if item.say and item.text else {}),
                  **({"speaker": item.speaker} if item.speaker else {})}
                 for index, item in enumerate(made.phrases)]
        if row["kind"] == "talk":
            for line, turn in zip(lines, talk_lines(json.loads(row["talk"] or "null") or {}), strict=False):
                line["refs"] = turn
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
                "skipped": [item.wire() for item in made.skipped], "marks": self.marks(reading_id),
                "formats": ["wav", *(kind for kind in CODECS if can_encode(kind))], **({"text": row["text"]} if text else {})}

    # ---------------------------------------------------------------- work --
    def create(self, *, title: str = "", text: str | None = None, path: str | None = None, name: str = "", voice: str | None = None,
               lang: str | None = None, speed: float = 1.0, engine: str = "cpu", source: dict | None = None,
               kind: str = "text", start: bool = True) -> dict:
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
        read = script(text, title=title, lang=lang).phrases
        if not read:
            raise problem("no_text", "There is nothing to read.", "No hay nada que leer.")
        reading_id, stamp = uuid4().hex[:16], now()
        start = start and kind == "text"
        letters = sum(len(item.spoken) for item in read)
        if kind == "talk" and letters < MIN_TALK:
            raise problem("too_short", "The text is too short for a conversation. Read it as it is.", "El texto es demasiado corto para una conversación. Léelo tal cual.")
        with self._db() as db:
            db.execute("INSERT INTO readings(id, title, text, source, voice, lang, speed, engine, state, kind, voice_b, letters, queue, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,(SELECT coalesce(max(queue), 0) + 1 FROM readings),?,?)",
                       (reading_id, title, text, json.dumps(source, ensure_ascii=False) if source else None, voice, lang,
                        speed, engine, "queued" if start else "waiting", kind, second_voice(voice) if kind == "talk" else None, letters, stamp, stamp))
        if start:
            self.begin(reading_id)
        self.changed(reading_id, "added")
        return self.view(reading_id)

    def add_sound(self, path: str | Path, *, title: str = "", source: dict | None = None, chapters: list[dict] = (), lines: list[dict] = (),
                  lang: str | None = None) -> dict:
        """Keep a recording that already exists: a podcast, a meeting, a chapter read with its cast."""
        file = Path(path)
        if not file.is_absolute() or unsafe_file(file, lang="en") or not file.is_file():
            raise problem("invalid_document", "Provide the absolute path of a sound file.", "Indica la ruta absoluta de un fichero de sonido.")
        tools = FFmpeg()
        if not tools.available():
            raise problem("reading_format", "Adding a recording needs FFmpeg, which was not found.", "Para añadir una grabación hace falta FFmpeg y no se ha encontrado.", 503)
        reading_id, stamp = uuid4().hex[:16], now()
        folder = self.folder / "sounds"
        folder.mkdir(parents=True, exist_ok=True)
        suffix = file.suffix.lower() if file.suffix.lower() in PLAYS else ".m4a"
        target = folder / f"{reading_id}{suffix}"
        try:
            if suffix == file.suffix.lower():
                shutil.copyfile(file, target)
            else:
                tools.run(["-i", str(file), "-vn", "-map", "0:a:0", "-ac", "1", *CODECS["m4a"], str(target)])
            duration = round(tools.duration(target) * 1000)
        except Exception as exc:  # noqa: BLE001 - whatever is wrong with the file, the person needs the same answer
            target.unlink(missing_ok=True)
            raise problem("invalid_audio", "The sound could not be read.", "No se ha podido leer el sonido.", cause=type(exc).__name__) from exc
        if not duration:
            target.unlink(missing_ok=True)
            raise problem("invalid_audio", "The file has no sound.", "El fichero no tiene sonido.")
        said = [{"start_ms": round(line["at"] * 1000), "end_ms": round((line.get("to") or line["at"]) * 1000), "text": one_line(str(line.get("text") or "")),
                 **({"who": str(line["who"])} if line.get("who") else {})} for line in lines if isinstance(line.get("at"), (int, float)) and str(line.get("text") or "").strip()]
        marks = [{"title": one_line(str(item.get("title") or "")) or "—", "start_ms": round(item["at"] * 1000)} for item in chapters if isinstance(item.get("at"), (int, float))]
        for item, following in zip(marks, [*marks, {"start_ms": duration}][1:], strict=True):
            item["end_ms"] = following["start_ms"]
        title = one_line(title or file.stem)[:200]
        text = "\n\n".join(line["text"] for line in said)
        result = {"duration_ms": duration, "chapters": marks, "lines": said, "times": [[line["start_ms"], line["end_ms"]] for line in said]}
        with self._db() as db:
            db.execute("INSERT INTO readings(id, title, text, source, voice, lang, speed, engine, state, kind, media, result, queue, created_at, updated_at) "
                       "VALUES (?,?,?,?,'',?,1,'',?,'sound',?,?,(SELECT coalesce(max(queue), 0) + 1 FROM readings),?,?)",
                       (reading_id, title, text or title, json.dumps(source, ensure_ascii=False) if source else None, lang or guess_language(text or title), "done", target.name,
                        json.dumps(result, ensure_ascii=False), stamp, stamp))
        self.changed(reading_id, "added")
        return self.view(reading_id)

    def default_voice(self) -> str:
        """The voice of the last reading, or the narrator of the catalogue."""
        if self.path.exists():
            with self._db() as db:
                row = db.execute("SELECT voice FROM readings WHERE voice != '' ORDER BY created_at DESC LIMIT 1").fetchone()
            if row and row["voice"] in catalogue():
                return row["voice"]
        return "clara"

    def _lines(self, row: dict) -> list[Line]:
        return [Line(item.text or item.say, row["voice_b"] or row["voice"] if item.speaker == "b" else row["voice"], row["lang"], row["speed"],
                     key=str(index), pause_ms=item.pause_ms, mark=item.mark, say=item.say)
                for index, item in enumerate(self._script(row).phrases)]

    def begin(self, reading_id: str, *, rank: int = 2) -> None:
        """Speak it. With a ``rank`` of the background, only while the machine is quiet."""
        row = self._row(reading_id)
        if row["kind"] == "sound" or row["kind"] == "talk" and not row["talk"]:
            return
        old = self._jobs.pop(reading_id, None)
        if old is not None:
            try:
                self.studio.cancel_export(old)
            except ReadingError:
                pass
        try:
            job = self.studio.export(self._lines(row), title=row["title"], engine=row["engine"], rank=rank)
        except ReadingError as exc:
            self._update(reading_id, state="error", error=json.dumps(exc.wire(), ensure_ascii=False))
            self.changed(reading_id, "failed")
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
            self._learn_length(previous, job["duration_ms"])
            self._update(reading_id, state="done", done=job["total"], result=json.dumps(result, ensure_ascii=False), error=None,
                         position_ms=self._same_place(previous, result))
            if before.get("audio") and before["audio"] != result["audio"]:
                self._remove(before["audio"])
        else:
            self._update(reading_id, state=job["state"], error=json.dumps(job["error"], ensure_ascii=False) if job["error"] else None)
        self._jobs.pop(reading_id, None)
        self.changed(reading_id, "ready" if job["state"] == "done" else "failed")
        if job["state"] == "done" and can_encode("m4a"):
            try:
                self.file(reading_id, "m4a")        # a phone asks for it at once, and would wait minutes for the one of a whole book
            except (ReadingError, AppError, OSError):
                log.warning("The small file of a reading could not be made", exc_info=True)

    def _same_place(self, row: dict, result: dict) -> int:
        """Where the listener was, in a reading that has been spoken again: the same sentence, wherever it is now."""
        at = min(row["position_ms"], result["duration_ms"])
        if not at or not row["place_text"]:
            return at
        before = [start for start, _ in (json.loads(row["result"] or "null") or {}).get("times", ()) if start <= row["position_ms"]]
        into, share = row["position_ms"] - max(before, default=row["position_ms"]), row["position_ms"] / max(1, self.length(row))
        starts = [start for start, _ in result["times"]]
        same = [min(start + into, following) for item, start, following in zip(self._script(row).phrases, starts, [*starts[1:], result["duration_ms"]], strict=False)
                if (item.text or item.say) == row["place_text"]]
        return min(same, key=lambda found: abs(found - share * result["duration_ms"]), default=at)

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
        if row["media"]:
            (self.folder / "sounds" / Path(row["media"]).name).unlink(missing_ok=True)

    def ahead(self, reading_id: str, start: int, count: int = 12) -> dict:
        """Speak from this phrase first, because somebody is waiting to hear it."""
        row = self._row(reading_id)
        if row["state"] == "waiting" and row["kind"] == "text":
            self.begin(reading_id)
        elif reading_id in self._jobs:
            self.studio.hurry(self._jobs[reading_id])
        if row["state"] in ("waiting", *WORKING):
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
            self.place(reading_id, position_ms, finished=finished)
        if voice is not None and voice not in catalogue():
            raise problem("reading_voice_unknown", "That voice is not in the reading catalogue.", "Esa voz no está en el catálogo de lectura.")
        if row["kind"] == "sound" and (text is not None or voice is not None):
            raise problem("recording_fixed", "A recording keeps its own sound.", "Una grabación conserva su sonido.")
        if text is not None:
            read = script(text, lang=lang or row["lang"]).phrases
            if not read:
                raise problem("no_text", "There is nothing to read.", "No hay nada que leer.")
        wanted = {"title": one_line(title)[:200] or "—" if title is not None else None, "text": text, "voice": voice, "lang": lang,
                  "speed": speed, "engine": engine}
        values = {key: value for key, value in wanted.items() if value is not None and value != row[key]}
        if values:
            if "text" in values:
                values["letters"] = sum(len(item.spoken) for item in read)
                if row["kind"] == "talk":
                    values["talk"] = None       # the conversation was about another text
            if "voice" in values and row["kind"] == "talk":
                values["voice_b"] = second_voice(voice)
            self._update(reading_id, revision=row["revision"] + 1, **values)
            if values.keys() - {"title"} and row["kind"] != "sound":
                if row["state"] == "waiting" or row["kind"] == "talk" and ("text" in values or not row["talk"]):
                    self._update(reading_id, state="waiting", done=0)
                    self.changed(reading_id, "added")
                else:
                    self._update(reading_id, state="queued", done=0)
                    self.begin(reading_id)
        return self.view(reading_id)

    # ---------------------------------------------------------------- place and marks --
    def place(self, reading_id: str, at_ms: int | None = None, *, finished: bool | None = None, did_at: float | None = None, by: str = "") -> dict:
        """Remember where somebody is. A phone that was away can send a place older than the one known: the newest stays."""
        row = self._row(reading_id)
        when = min(did_at or time(), time() + 60)
        if when < row["place_at"]:
            return {**self._summary(row), "kept": "newer"}
        values: dict = {"place_at": when, "place_by": by[:80] or None}
        if at_ms is not None:
            values["position_ms"] = max(0, at_ms)
            line = self.line_at(row, at_ms)
            values["place_text"] = line[1].text or line[1].say if line else None
        if finished is not None:
            values["finished"] = int(finished)
            if finished:
                values.update(position_ms=0, queue=None, heard_at=now())
            elif row["finished"]:
                values["heard_at"] = None
        self._update(reading_id, touch=False, **values)     # where somebody is does not change the reading
        if finished:
            self.changed(reading_id, "heard")
        return self._summary(self._row(reading_id))

    def line_at(self, row: dict, at_ms: int) -> tuple[int, Phrase] | None:
        times = (json.loads(row["result"] or "null") or {}).get("times") or []
        index = next((index for index in range(len(times) - 1, -1, -1) if times[index][0] <= at_ms + 20), 0)
        read = self._script(row).phrases
        return (index, read[index]) if index < len(read) and times else None

    def marks(self, reading_id: str) -> list[dict]:
        with self._db() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM marks WHERE reading_id=? ORDER BY at_ms, made_at", (reading_id,))]
        return [self._mark(row) for row in rows]

    @staticmethod
    def _mark(row: dict) -> dict:
        return {**{key: row[key] for key in ("id", "reading_id", "line", "at_ms", "quote", "note", "made_at", "state")}, "kept": json.loads(row["kept"] or "null")}

    def mark(self, reading_id: str, *, at_ms: int | None = None, line: int | None = None, note: str = "", did_at: float | None = None, once: str = "") -> dict:
        """«This»: keep the sentence that is sounding. Said in its first moments, it is about the one that has just ended."""
        row = self._row(reading_id)
        read = self._script(row).phrases
        times = (json.loads(row["result"] or "null") or {}).get("times") or []
        first = last = line
        if line is None:
            found = self.line_at(row, at_ms or 0)
            first = last = found[0] if found else 0
            if times and first and (at_ms or 0) - times[first][0] < REACTION_MS and read[first].kind != "heading":
                first = last = first - 1
        if not read or first >= len(read):
            raise problem("mark_missing", "There is no sentence there.", "Ahí no hay ninguna frase.", 404)
        if row["kind"] == "talk":
            refs = [ref["quote"] for ref in talk_lines(json.loads(row["talk"] or "null") or {})[first] if ref.get("quote")]
            quote = " ".join(refs) or read[first].text
        else:
            quote = " ".join(item.text or item.say for item in read[first:last + 1])
        mark_id = once[:64] or uuid4().hex[:16]
        made = datetime.fromtimestamp(did_at, timezone.utc).isoformat(timespec="milliseconds") if did_at else now()
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO marks(id, reading_id, line, at_ms, quote, before, after, note, made_at, state) VALUES (?,?,?,?,?,?,?,?,?,'here')",
                       (mark_id, reading_id, first, at_ms if at_ms is not None else times[first][0] if first < len(times) else 0, quote,
                        read[first - 1].text if first else "", read[last + 1].text if last + 1 < len(read) else "", note.strip()[:2000], made))
        self.changed(reading_id, "marked")
        return self.get_mark(mark_id)

    def get_mark(self, mark_id: str) -> dict:
        with self._db() as db:
            row = db.execute("SELECT * FROM marks WHERE id=?", (mark_id,)).fetchone()
        if row is None:
            raise problem("mark_missing", "That mark does not exist.", "Esa marca no existe.", 404)
        return self._mark(dict(row))

    def edit_mark(self, mark_id: str, **values) -> dict:
        self.get_mark(mark_id)
        with self._db() as db:
            db.execute(f"UPDATE marks SET {', '.join(f'{key}=?' for key in values)} WHERE id=?", (*values.values(), mark_id))
        return self.get_mark(mark_id)

    def drop_mark(self, mark_id: str) -> dict:
        found = self.get_mark(mark_id)
        with self._db() as db:
            db.execute("DELETE FROM marks WHERE id=?", (mark_id,))
        return {"ok": True, "mark": found}

    def retry(self, reading_id: str) -> dict:
        row = self._row(reading_id)
        if row["kind"] == "talk" and not row["talk"]:
            self._update(reading_id, state="waiting", error=None)
            self.changed(reading_id, "added")
        elif row["state"] not in WORKING:
            self.begin(reading_id)
        return self.view(reading_id)

    def cancel(self, reading_id: str) -> dict:
        self._row(reading_id)
        job = self._jobs.get(reading_id)
        if job is not None:
            self.studio.cancel_export(job)
            self._jobs.pop(reading_id, None)
            self._update(reading_id, state="cancelled")
        elif self._row(reading_id)["state"] in ("waiting", "writing"):
            self._update(reading_id, state="cancelled")
        return self.view(reading_id)

    def delete(self, reading_id: str) -> dict:
        self.cancel(reading_id)
        self._update(reading_id, deleted_at=now(), queue=None)
        self.changed(reading_id, "removed")
        return {"ok": True, "id": reading_id, "deleted": True, "restorable_days": KEEP_DELETED.days}

    def restore(self, reading_id: str) -> dict:
        self._row(reading_id, deleted=True)
        self._update(reading_id, deleted_at=None)
        return self.view(reading_id)

    # ---------------------------------------------------------------- files --
    def audio(self, reading_id: str) -> Path:
        row = self._row(reading_id)
        result = json.loads(row["result"] or "null") or {}
        path = self.folder / "sounds" / row["media"] if row["media"] else self.studio.folder / result["audio"] if result.get("audio") else None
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
            raise problem("invalid_format", "Use wav, mp3, m4a, m4b, opus, srt, md or txt.", "Usa wav, mp3, m4a, m4b, opus, srt, md o txt.")
        wav = self.audio(reading_id)
        result = json.loads(row["result"])
        if kind == "srt":
            return srt([{"text": item.text or item.say, "start_ms": start, "end_ms": end}
                        for item, (start, end) in zip(self._script(row).phrases, result["times"], strict=False)]), f"{name}.srt", MIMES[kind]
        if kind == wav.suffix.lstrip(".") or kind == "m4a" and wav.suffix in PLAYS:
            return wav, f"{name}{wav.suffix}", PLAYS.get(wav.suffix, MIMES.get(kind, "audio/wav"))
        target = wav.with_suffix("." + kind)
        with self._encoding:
            if not target.is_file():
                if not (FFmpeg().available() if kind == "wav" else can_encode(kind)):
                    raise problem("reading_format", "That audio format needs FFmpeg, which was not found.",
                                  "Ese formato necesita FFmpeg y no se ha encontrado.", 503)
                partial = target.with_name("part-" + target.name)
                if kind == "wav":
                    FFmpeg().run(["-i", str(wav), "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(partial)])
                else:
                    encode(wav, partial, title=row["title"], chapters=result["chapters"], duration_ms=result["duration_ms"], louder=True)
                partial.replace(target)
        return target, f"{name}.{kind}", MIMES[kind]
