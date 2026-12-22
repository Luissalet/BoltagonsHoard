"""What comes next to listen, and having it ready in time.

The library keeps the readings; this is the order they are heard in. A thing of any app is added by its address, what fits in
a while is worked out from the lengths, and what has no sound yet is prepared while the machine is quiet. When there is a
time to leave by and the quiet moments are not going to be enough, it stops waiting for them, and says so if not even
that will do.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep, time
from urllib.parse import quote, urlencode

from . import APP_ID
from .hoard_link import fam_notify, family
from .hoard_link.agentkit import AppError
from .hoard_link.launch import host_stats
from .hub_client import HubClient
from .listening import PENDING, WORKING, ListeningLibrary
from .reading import BACKGROUND
from .talk import TalkError, TalkWriter
from .transcripts import now, problem

log = logging.getLogger(__name__)
TEXTS = ("text/markdown", "text/plain", "page/markdown", "text/html", "document/epub", "document/docx", "document/odt", "document/html", "document/rtf", "document/pptx", "document/pdf")
SOUNDS = ("audio/m4a", "audio/mp3", "audio/ogg", "audio/opus", "audio/wav", "audio/flac")
BUSY = 60.0             # per cent of the processor in use, over which nothing is prepared in the background
BUSY_AT_NIGHT = 88.0
NIGHT = (1, 7)
START_COST_S = 20       # loading the voice, joining the phrases
MODEL_RETRY_S = 600


class ListeningList:
    def __init__(self, library: ListeningLibrary, hub: HubClient, token: str, writer: TalkWriter | None = None):
        self.library, self.studio = library, library.studio
        self.hub, self.token = hub, token
        self.writer = writer or TalkWriter(hub, token)
        self._wake, self._stop = Event(), Event()
        self._thread: Thread | None = None
        self._quiet = True
        self._looked = 0.0
        self._model_after = 0.0
        self._marks_after = 0.0
        self._announced: dict[str, float] = {}
        library.changed = self._changed
        self.studio.free = lambda: self._quiet

    # ---------------------------------------------------------------- lifecycle --
    def start(self) -> None:
        if self.library.path.exists():
            self._watch()

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _watch(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = Thread(target=self._tend, name="listening-list", daemon=True)
            self._thread.start()

    def _changed(self, reading_id: str, what: str) -> None:
        """The library tells: a reading was added, is ready, failed, was heard, marked or removed."""
        row = self.library._row(reading_id, deleted=True)
        job = {"job_id": f"listening-{reading_id}", "title": row["title"], "kind": "listening", "url": f"/#/escuchar/{reading_id}"}
        if what == "ready":
            family.emit(f"{APP_ID}.job.done", {**job, "progress": 1})
        elif what == "failed":
            error = json.loads(row["error"] or "null") or {}
            family.emit(f"{APP_ID}.job.failed" if row["state"] == "error" else f"{APP_ID}.job.cancelled", {**job, "error": error.get("message", "")})
        if what in ("ready", "failed", "removed"):
            self._announced.pop(reading_id, None)
        self._watch()
        self._wake.set()

    # ---------------------------------------------------------------- settings --
    def settings(self) -> dict:
        found = {"ready_by": None, "when": "free", "language": "es"}
        if self.library.path.exists():
            with self.library._db() as db:
                found.update({row["name"]: json.loads(row["value"]) for row in db.execute("SELECT name, value FROM settings")})
        return {key: found[key] for key in ("ready_by", "when", "language")}

    def change_settings(self, **values) -> dict:
        if values.get("ready_by"):
            try:
                moment = datetime.fromisoformat(values["ready_by"])
            except ValueError:
                raise problem("invalid_time", "Give the date and time as 2026-12-22T10:30.", "Indica la fecha y la hora como 2026-12-22T10:30.") from None
            values["ready_by"] = moment.isoformat(timespec="minutes")
        self._save(**values)
        self._watch()
        self._wake.set()
        return self.view()

    def _save(self, **values) -> None:
        with self.library._db() as db:
            db.executemany("INSERT INTO settings(name, value) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                           [(name, json.dumps(value)) for name, value in values.items()])

    @staticmethod
    def _moment(text: str | None) -> float | None:
        try:
            return datetime.fromisoformat(text).timestamp() if text else None
        except ValueError:
            return None

    # ---------------------------------------------------------------- the list --
    def _rows(self, *, states: tuple[str, ...] = ()) -> list[dict]:
        if not self.library.path.exists():
            return []
        with self.library._db() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM readings WHERE deleted_at IS NULL AND queue IS NOT NULL ORDER BY queue, created_at")]
        return [row for row in rows if not states or row["state"] in states]

    def view(self) -> dict:
        rows = self._rows()
        heard: list[dict] = []
        if self.library.path.exists():
            with self.library._db() as db:
                heard = [dict(row) for row in db.execute(
                    "SELECT * FROM readings WHERE deleted_at IS NULL AND queue IS NULL AND heard_at IS NOT NULL ORDER BY heard_at DESC LIMIT 30")]
        left = sum(self._left(row) for row in rows)
        return {"items": [{**self.library._summary(row), "left_ms": self._left(row)} for row in rows], "heard": [self.library._summary(row) for row in heard],
                "left_ms": left, "settings": self.settings(), "forecast": self.forecast(rows)}

    def _left(self, row: dict) -> int:
        return max(0, self.library.length(row) - row["position_ms"])

    def order(self, ids: list[str]) -> dict:
        """The listed ones first, in this order; the rest stay behind as they were."""
        rows = self._rows()
        known = {row["id"] for row in rows}
        wanted = [reading_id for reading_id in dict.fromkeys(ids) if reading_id in known]
        final = [*wanted, *(row["id"] for row in rows if row["id"] not in wanted)]
        with self.library._db() as db:
            db.executemany("UPDATE readings SET queue=? WHERE id=?", [(index, reading_id) for index, reading_id in enumerate(final, 1)])
        self._wake.set()
        return self.view()

    def remove(self, reading_id: str) -> dict:
        """Out of the list; the reading stays in the library."""
        self.library._row(reading_id)
        self.library._update(reading_id, touch=False, queue=None)
        return self.view()

    def put(self, reading_id: str, *, first: bool = False) -> None:
        row = self.library._row(reading_id)
        rows = self._rows()
        edge = (min((item["queue"] for item in rows), default=1) - 1) if first else (max((item["queue"] for item in rows), default=0) + 1)
        values = {"queue": edge if first or row["queue"] is None else row["queue"]}
        if row["finished"]:
            values.update(finished=0, heard_at=None, position_ms=0)
        self.library._update(reading_id, touch=False, **values)

    def fit(self, minutes: float, *, rate: float = 1.0) -> dict:
        """What fits in a while, in the order of the list. What is longer than what is left goes in up to the end of a chapter."""
        budget = left = round(minutes * 60_000)
        chosen, rest = [], []
        for row in self._rows():
            length = round(self._left(row) / rate)
            if not length or row["state"] in ("error", "cancelled"):
                continue
            if length <= left:
                chosen.append({"id": row["id"], "title": row["title"], "from_ms": row["position_ms"], "ms": length, "ready": row["state"] == "done"})
                left -= length
            else:
                rest.append(row)
        if left > 4 * 60_000:
            for row in rest:
                ends = [chapter["end_ms"] for chapter in (json.loads(row["result"] or "null") or {}).get("chapters", ())[:-1]]
                stop = max((end for end in ends if 60_000 < (end - row["position_ms"]) / rate <= left), default=None)
                if stop is not None:
                    length = round((stop - row["position_ms"]) / rate)
                    chosen.append({"id": row["id"], "title": row["title"], "from_ms": row["position_ms"], "until_ms": stop, "ms": length, "ready": True})
                    left -= length
                    break
        return {"minutes": minutes, "rate": rate, "items": chosen, "ms": budget - left, "free_ms": left, "ready": all(item["ready"] for item in chosen)}

    # ---------------------------------------------------------------- adding --
    def add(self, *, uri: str | None = None, text: str | None = None, path: str | None = None, url: str | None = None, title: str = "", voice: str | None = None, speed: float = 1.0,
            lang: str | None = None, style: str = "read", when: str | None = None, first: bool = False, source: dict | None = None) -> dict:
        kind = "talk" if style == "talk" else "text"
        if url:
            uri = self._save_page(url)
        existing = None
        if uri:
            made, existing = self._from_uri(uri, title=title, voice=voice, lang=lang, kind=kind)
        elif path and Path(path).suffix.lower() in (".mp3", ".m4a", ".m4b", ".aac", ".wav", ".ogg", ".opus", ".flac"):
            made = self.library.add_sound(path, title=title, source=source)
        else:
            made = self.library.create(title=title, text=text, path=path, voice=voice, lang=lang, speed=speed, source=source, kind=kind, start=False)
        if first or existing:
            self.put(made["id"], first=first)
        if (when or self.settings()["when"]) == "now" and self.library._row(made["id"])["state"] == "waiting" and made["kind"] == "text":
            self.library.begin(made["id"])
        self._watch()
        self._wake.set()
        summary = self.library._summary(self.library._row(made["id"]))
        return {"ok": True, "reading": summary, "existing": bool(existing), "place": [row["id"] for row in self._rows()].index(made["id"]) + 1}

    def _ask(self, path: str, timeout: float = 40) -> dict:
        return self.hub.request(path, token=self.token, timeout=timeout)

    def _save_page(self, url: str) -> str:
        """A web page goes through the app that keeps pages, so that it also stays there to be read."""
        saved = self.hub.call_app("links", "save_link", {"url": url}, token=self.token, timeout_s=60)
        link_id = saved.get("id") or (saved.get("link") or {}).get("id")
        if not link_id:
            raise problem("page_not_saved", "The page could not be saved in Links.", "No se ha podido guardar la página en Links.", 502)
        return f"hoard://links/link/{link_id}"

    def _from_uri(self, uri: str, *, title: str, voice: str | None, lang: str | None, kind: str) -> tuple[dict, bool]:
        thing = self._ask("/api/things/one?" + urlencode({"uri": uri}, quote_via=quote))
        thing = thing.get("thing") or thing
        uri = thing.get("uri") or uri
        known = self._known(uri, kind)
        if known is not None and thing.get("revision") and (json.loads(known["source"] or "null") or {}).get("revision") == thing["revision"]:
            return self.library.view(known["id"]), True
        formats = [str(item) for item in thing.get("formats") or ()]
        sounds = [item for item in SOUNDS if item in formats]
        heard = str(thing.get("type") or "").split("/")[0] in ("audio", "video") and sounds
        wanted = [*sounds] if heard else [*TEXTS]
        source = {"uri": uri, "title": thing.get("title") or title, "revision": thing.get("revision"), "app": thing.get("app"), "app_name": thing.get("app_name")}
        with TemporaryDirectory(prefix="boltagon-listen-") as folder:
            given = self._material(uri, wanted, Path(folder))
            source["revision"] = given.get("revision") or source["revision"]
            name = title or given.get("title") or thing.get("title") or ""
            if heard:
                return self.library.add_sound(given["path"], title=name, source=source, lang=lang, **self._what_is_said(uri)), False
            if known is not None:       # the same thing, written again since then
                text = given.get("text")
                if text is None:
                    from .listening import read_document
                    text = read_document(given["path"], given.get("name") or "")[1]
                self.library._update(known["id"], touch=False, source=json.dumps(source, ensure_ascii=False))
                return self.library.edit(known["id"], text=text), True
            return self.library.create(title=name, text=given.get("text"), path=given.get("path"), name=given.get("name") or "", voice=voice, lang=lang, source=source,
                                       kind=kind, start=False), False

    def _known(self, uri: str, kind: str) -> dict | None:
        if not self.library.path.exists():
            return None
        with self.library._db() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM readings WHERE deleted_at IS NULL AND source LIKE ? ORDER BY created_at DESC", (f'%{json.dumps(uri)[1:-1]}%',))]
        return next((row for row in rows if (json.loads(row["source"]) or {}).get("uri") == uri and (row["kind"] == kind or row["kind"] == "sound")), None)

    def _material(self, uri: str, wanted: list[str], folder: Path) -> dict:
        where = "/api/things/material?" + urlencode({"uri": uri, "type": ",".join(wanted)}, quote_via=quote)
        for attempt in range(8):        # a page that has just been saved is still being read
            try:
                given = self._ask(where)
                if given.get("text", "x"):
                    break
            except AppError as exc:
                if exc.code == "no_format":
                    raise problem("nothing_to_hear", "That has neither text nor sound to listen to.", "Eso no tiene texto ni sonido que escuchar.", 415) from exc
                if exc.status != 404 and exc.status < 500 or attempt == 7 or "links/link" not in uri:
                    raise
            sleep(2)
        if given.get("path") and not Path(given["path"]).is_file():     # the app is on another machine
            target = folder / Path(given.get("name") or "material").name
            self.hub.download(where + "&raw=1", target, token=self.token)
            given["path"] = str(target)
        if not given.get("text") and not given.get("path"):
            raise problem("nothing_to_hear", "That has neither text nor sound to listen to.", "Eso no tiene texto ni sonido que escuchar.", 415)
        return given

    def _what_is_said(self, uri: str) -> dict:
        try:
            blocks = self._ask("/api/things/preview?" + urlencode({"uri": uri}, quote_via=quote)).get("blocks") or ()
        except AppError:
            return {}
        sound = next((block for block in blocks if block.get("as") in ("audio", "video")), {})
        return {"chapters": sound.get("chapters") or [], "lines": sound.get("lines") or []}

    # ---------------------------------------------------------------- marks in their place --
    def _keep_marks(self) -> None:
        """A mark goes to where its text lives: a highlight in Links, a passage with its source in the memory for the rest."""
        if not self.hub.available or time() < self._marks_after or not self.library.path.exists():
            return
        with self.library._db() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT m.*, r.source, r.title FROM marks m JOIN readings r ON r.id = m.reading_id WHERE m.state='here' ORDER BY m.made_at LIMIT 20")]
        for row in rows:
            source = json.loads(row["source"] or "null") or {}
            uri = source.get("uri") or self.library.uri(row["reading_id"])
            app, _, rest = uri.removeprefix("hoard://").partition("/")
            try:
                if app == "links" and rest.startswith("link/"):
                    made = self.hub.call_app("links", "add_highlight", {"id": rest.removeprefix("link/"), "text": row["quote"][:5000], "note": row["note"]},
                                             token=self.token, timeout_s=20)
                    kept = {"app": "links", "uri": f"hoard://links/highlight/{made['id']}" if made.get("id") else uri}
                else:
                    self.hub.call_app("mopple", "mopple_keep", {"quote": {"uri": uri, "title": source.get("title") or row["title"], "text": row["quote"]}, "origin": uri},
                                      token=self.token, timeout_s=20)
                    if row["note"]:
                        self.hub.call_app("mopple", "mopple_note", {"uri": uri, "text": f"{row['note']} — «{row['quote'][:300]}»"}, token=self.token, timeout_s=20)
                    kept = {"app": "mopple", "uri": uri}
            except AppError as exc:
                if exc.status in (400, 404, 409, 422):      # it will not be taken however many times it is sent
                    self.library.edit_mark(row["id"], state="refused", kept=json.dumps({"app": app, "error": exc.message}, ensure_ascii=False))
                    continue
                self._marks_after = time() + 120
                return
            self.library.edit_mark(row["id"], state="kept", kept=json.dumps(kept, ensure_ascii=False))

    # ---------------------------------------------------------------- having it ready --
    def work_left(self, row: dict) -> float:
        """Seconds of work until this one can be heard."""
        if row["state"] not in PENDING:
            return 0.0
        share = 1 - row["done"] / row["total"] if row["total"] else 1.0
        writing = self.writer.expected_s(row) if row["kind"] == "talk" and not row["talk"] else 0
        return self.library.length(row) / 1000 * share * self.studio.pace.get(row["engine"], 0.45) + START_COST_S + writing

    def forecast(self, rows: list[dict] | None = None) -> dict:
        """When everything will be ready and, if there is a time to leave by, whether it will be in time and what will not."""
        rows = [row for row in (rows if rows is not None else self._rows()) if row["state"] in PENDING]
        due = self._moment(self.settings()["ready_by"])
        clock, late, first_late = time(), [], None
        for row in rows:
            clock += self.work_left(row)
            if due and clock > due:
                late.append(row["id"])
                first_late = first_late or row["title"]
        busy = [row for row in rows if row["state"] in ("speaking", "writing", "queued")]
        return {"pending": len(rows), "work_s": round(clock - time()), "ready_at": datetime.fromtimestamp(clock).isoformat(timespec="minutes") if rows else None,
                "late": late, "first_late": first_late, "waiting_for_quiet": bool(rows) and not busy and not self._quiet,
                "voices": self.studio.cpu.problem() is None}

    def _look(self) -> None:
        """Is the machine quiet? Half an eye on the clock: at night only something really heavy counts."""
        if monotonic() - self._looked < 4:
            return
        self._looked = monotonic()
        used = host_stats().get("cpu_pct")
        limit = BUSY_AT_NIGHT if NIGHT[0] <= datetime.now().hour < NIGHT[1] else BUSY
        self._quiet = used is None or used < limit

    def _tend(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(5)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self._look()
                self._step()
            except Exception:  # noqa: BLE001 - the list has to go on tending the rest
                log.exception("The listening list could not be tended")
                self._stop.wait(10)

    def _step(self) -> None:
        self._keep_marks()
        rows = self._rows(states=PENDING)
        if not rows or self.studio.cpu.problem() is not None and all(row["engine"] == "cpu" for row in rows):
            return
        due = self._moment(self.settings()["ready_by"])
        needed = sum(self.work_left(row) for row in rows)
        pressed = bool(due) and time() < due and time() + needed * 1.3 + 600 >= due
        if pressed:
            for job in list(self.library._jobs.values()):
                self.studio.hurry(job)
            if time() + needed > due:
                self._warn(rows, due, needed)
        self._report(rows)
        if any(row["state"] in WORKING for row in rows):
            return
        for row in rows:
            if row["state"] != "waiting" or not (self._quiet or pressed):
                continue
            if row["kind"] == "talk" and not row["talk"]:
                if time() < self._model_after or not self._write(row):
                    continue
            self.library.begin(row["id"], rank=2 if pressed else BACKGROUND)
            return

    def _write(self, row: dict) -> bool:
        """Have the conversation written. Without a model it waits for one, and the rest of the list goes on."""
        self.library._update(row["id"], state="writing", error=None, touch=False)
        try:
            talk = self.writer.write(row["text"], title=row["title"], lang=row["lang"], stop=self._stop,
                                     progress=lambda done, total: self.library._update(row["id"], done=done, total=total, touch=False))
        except TalkError as exc:
            waits = exc.code in ("model_unavailable", "stopped")
            self._model_after = time() + MODEL_RETRY_S if waits else self._model_after
            self.library._update(row["id"], state="waiting" if waits else "error", done=0, total=0, touch=False,
                                 error=json.dumps({"code": exc.code, "message": exc.en, "message_es": exc.es}, ensure_ascii=False))
            if not waits:
                self._changed(row["id"], "failed")
            return False
        if self.library._row(row["id"], deleted=True)["state"] != "writing":
            return False        # cancelled or deleted meanwhile
        letters = sum(len(line) for section in talk["sections"] for turn in section["turns"] for line in turn["lines"])
        self.library._update(row["id"], talk=json.dumps(talk, ensure_ascii=False), letters=letters, revision=row["revision"] + 1, done=0, total=0, state="waiting", touch=False)
        return True

    def _report(self, rows: list[dict]) -> None:
        """What is being prepared shows with the rest of the family's work."""
        for row in rows:
            if row["state"] in ("speaking", "writing") and row["total"]:
                share = round(row["done"] / row["total"], 2)
                if share >= self._announced.get(row["id"], -1) + 0.1:
                    kind = "started" if row["id"] not in self._announced else "progress"
                    self._announced[row["id"]] = share
                    family.emit(f"{APP_ID}.job.{kind}", {"job_id": f"listening-{row['id']}", "title": row["title"], "kind": "listening", "progress": share,
                                                         "eta_s": round(self.work_left(row)), "url": f"/#/escuchar/{row['id']}"})

    def _warn(self, rows: list[dict], due: float, needed: float) -> None:
        key = datetime.fromtimestamp(due).isoformat(timespec="minutes")
        with self.library._db() as db:
            told = db.execute("SELECT value FROM settings WHERE name='warned'").fetchone()
        if told and json.loads(told["value"]) == key:
            return
        self._save(warned=key)
        late = self.forecast(rows)["late"]
        spanish = self.settings()["language"] != "en"
        hour = datetime.fromtimestamp(due).strftime("%H:%M")
        names = [row["title"] for row in rows if row["id"] in late][:3]
        count = len(late)
        title = (f"No da tiempo a preparar {'una lectura' if count == 1 else f'{count} lecturas'} para las {hour}" if spanish
                 else f"{'One reading' if count == 1 else f'{count} readings'} will not be ready by {hour}")
        fam_notify.notify(title, ", ".join(names), priority="high", expires=datetime.fromtimestamp(due).astimezone().isoformat(), group="listening",
                          url="/#/escuchar", dedupe_key=f"listening-late:{key}", action="Ver la lista" if spanish else "See the list", topic="listening")

