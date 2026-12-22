"""One process listens for the whole family: the networks, the conversations in progress and the recordings to separate."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, RLock, Timer
from time import monotonic
from uuid import uuid4

import numpy as np

from ..config import setting
from ..hoard_link.agentkit import AppError
from .activity import RATE, Activity, open_model
from .embedding import VoicePrinter
from .people import KnownVoices
from .session import Conversation

log = logging.getLogger(__name__)
VERSION = "boltagon.speakers/v1"
ACTIVITY_FILE = "nemotron-3-diarization.int8.onnx"
PRINT_FILE = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
#: The networks leave the memory this long after the last sound.
KEEP_S = 300.0
#: A finished conversation can still be corrected for this long. Its sound is only in memory.
KEEP_CONVERSATION_S = 6 * 3600.0
#: Without sound for this long, whoever was listening is not coming back.
ABANDONED_S = 3600.0
MAX_CONVERSATIONS = 12
LONGEST_S = 8 * 3600


def problem(code: str, message: str, message_es: str, status: int = 422) -> AppError:
    return AppError(code, message, status=status, details={"details": {"message_es": message_es}})


def model_folder(data_dir: Path) -> Path:
    return Path(setting("SPEAKERS_DIR") or Path(data_dir) / "models" / "speakers").expanduser()


class Networks:
    """Opened when somebody needs them, closed a few minutes later. One stretch of sound is worked on at a time."""

    def __init__(self, folder: Path, threads: int | None = None, keep_s: float = KEEP_S):
        self.folder = Path(folder)
        self.threads = threads or int(setting("SPEAKERS_THREADS") or 0) or max(1, min(4, (os.cpu_count() or 4) // 2))
        self.keep_s = keep_s
        self._lock = RLock()
        self._activity = None
        self._printer: VoicePrinter | None = None
        self._users = 0
        self._timer: Timer | None = None

    @property
    def installed(self) -> bool:
        return all((self.folder / name).is_file() for name in (ACTIVITY_FILE, PRINT_FILE))

    def state(self) -> str:
        return "missing" if not self.installed else "loaded" if self._activity is not None else "ready"

    def _load(self) -> None:
        if not self.installed:
            raise problem("speakers_missing", "The model that tells voices apart is not installed yet.",
                          "Falta el modelo que separa las voces. Bájalo en Boltagon, en cualquier transcripción.", 503)
        try:
            if self._activity is None:
                self._activity = open_model(self.folder / ACTIVITY_FILE, self.threads)
            if self._printer is None:
                self._printer = VoicePrinter(self.folder / PRINT_FILE, min(2, self.threads))
        except ImportError as exc:
            raise problem("speakers_missing", "Install onnxruntime to tell voices apart.",
                          "Instala onnxruntime para separar las voces.", 503) from exc

    def open(self, profile: str) -> Activity:
        with self._lock:
            self._load()
            return Activity(_Shared(self), profile)

    def printer(self) -> VoicePrinter:
        with self._lock:
            self._load()
            assert self._printer is not None
            return self._printer

    def run(self, outputs, inputs):
        with self._lock:
            self._load()
            return self._activity.run(outputs, inputs)

    def hold(self) -> None:
        with self._lock:
            self._users += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def release(self) -> None:
        with self._lock:
            self._users = max(0, self._users - 1)
            if not self._users and self._timer is None:
                self._timer = Timer(self.keep_s, self.close)
                self._timer.daemon = True
                self._timer.start()

    def close(self) -> None:
        with self._lock:
            self._timer = None
            if not self._users:
                self._activity = self._printer = None


class _Shared:
    """What ``Activity`` runs on: the network of the service, opened again if it had been put away."""

    def __init__(self, networks: Networks):
        self.networks = networks

    def run(self, outputs, inputs):
        return self.networks.run(outputs, inputs)


@dataclass
class Listening:
    """A conversation and what is being done with it."""

    id: str
    talk: Conversation
    title: str = ""
    source: str = ""
    state: str = "live"                     # live | reviewing | done | error | cancelled
    progress: float = 0.0
    error: str = ""
    error_es: str = ""
    lines: list[dict] | None = None
    cancel: Event = field(default_factory=Event)
    finished: Event = field(default_factory=Event)
    touched: float = field(default_factory=monotonic)


class Speakers:
    """``recognise(samples, language)`` gives timed words; ``decode(path)`` gives blocks of 16 kHz samples."""

    def __init__(self, folder: Path, *, networks: Networks | None = None, recognise: Callable | None = None,
                 decode: Callable | None = None):
        folder = Path(folder)
        self.networks = networks or Networks(model_folder(folder))
        self.people = KnownVoices(folder / "speakers" / "people.sqlite3", PRINT_FILE)
        self.recognise, self.decode = recognise, decode
        self._lock = RLock()
        self._open: dict[str, Listening] = {}
        self._executor: ThreadPoolExecutor | None = None

    def health(self) -> dict:
        return {"state": self.networks.state(), "conversations": sum(item.state == "live" for item in self._open.values()),
                "people": len(self.people.listing()) if self.people.path.is_file() else 0}

    # ------------------------------------------------------------------ conversations
    def _prune(self) -> None:
        limit = monotonic() - KEEP_CONVERSATION_S
        for item in [item for item in self._open.values() if item.state == "live" and item.touched < monotonic() - ABANDONED_S]:
            self._open.pop(item.id)             # whoever was listening went away without saying so
            self.networks.release()
        finished = [item for item in self._open.values() if item.state in ("done", "error", "cancelled")]
        for item in sorted(finished, key=lambda item: item.touched):
            if item.touched < limit or len(self._open) >= MAX_CONVERSATIONS:
                self._open.pop(item.id, None)

    def start(self, *, title: str = "", source: str = "", identifier: str | None = None) -> Listening:
        if not self.networks.installed:
            self.networks._load()
        with self._lock:
            self._prune()
            item = Listening(identifier or "spk-" + uuid4().hex[:12],
                             Conversation(self.networks.open, self.networks.printer, self.people), title, source)
            self._open[item.id] = item
        self.networks.hold()
        return item

    def get(self, identifier: str) -> Listening:
        item = self._open.get(identifier)
        if item is None:
            raise problem("not_found", "That conversation is no longer in memory.", "Esa conversación ya no está en memoria.", 404)
        item.touched = monotonic()
        return item

    def feed(self, item: Listening, pcm: bytes) -> dict | None:
        if item.state != "live":
            raise problem("conversation_ended", "That conversation has already ended.", "Esa conversación ya ha terminado.", 409)
        if item.talk.seconds > LONGEST_S:
            raise problem("too_long", "A conversation may last up to eight hours.", "Una conversación puede durar hasta ocho horas.")
        item.touched = monotonic()
        return item.talk.feed(pcm)

    def skip(self, item: Listening, seconds: float) -> dict | None:
        item.touched = monotonic()
        return item.talk.skip(seconds) if item.state == "live" else None

    def finish(self, identifier: str) -> dict:
        """Go over it all again in the background: it knows more at the end than while people were talking."""
        item = self.get(identifier)
        with self._lock:
            if item.state == "live":
                item.state = "reviewing"
                self._submit(self._review, item)
        return self.view(identifier)

    def _submit(self, work: Callable, item: Listening, *args) -> None:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="boltagon-speakers")
        self._executor.submit(self._guarded, work, item, *args)

    def _guarded(self, work: Callable, item: Listening, *args) -> None:
        try:
            work(item, *args)
            item.state = "cancelled" if item.cancel.is_set() else "done"
            item.progress = 1.0
        except AppError as exc:
            item.state, item.error = "error", exc.message
            item.error_es = str((exc.details.get("details") or {}).get("message_es") or "")
        except Exception as exc:  # noqa: BLE001 - the conversation says how it ended
            log.exception("A conversation could not be separated")
            item.state, item.error = "error", f"{type(exc).__name__}: {exc}"[:300]
        finally:
            item.touched = monotonic()
            item.finished.set()
            self.networks.release()

    def _review(self, item: Listening) -> None:
        item.talk.finish(lambda fraction: setattr(item, "progress", round(fraction, 3)), item.cancel.is_set)

    def recording(self, path: Path, *, lines: list[dict] | None = None, language: str = "auto", owned: bool = False,
                  title: str = "", source: str = "") -> dict:
        """Separate a whole recording. ``lines`` (``{id, start_s, end_s, text, words?}``) come back with who says them."""
        item = self.start(title=title or Path(path).stem, source=source)
        item.state = "reviewing"
        self._submit(self._separate, item, Path(path), lines, language, owned)
        return self.view(item.id)

    def _separate(self, item: Listening, path: Path, lines: list[dict] | None, language: str, owned: bool) -> None:
        assert self.decode is not None
        try:
            for block in self.decode(path):
                item.talk.take(np.asarray(block, "<i2").tobytes())
                if item.talk.seconds > LONGEST_S:
                    raise problem("too_long", "A recording may last up to eight hours.", "Una grabación puede durar hasta ocho horas.")
                if item.cancel.is_set():
                    return
        finally:
            if owned:
                path.unlink(missing_ok=True)
        if not item.talk.seconds:
            raise problem("invalid_audio", "The file has no sound that can be read.", "El fichero no tiene sonido que se pueda leer.")
        share = 0.6 if lines else 1.0
        item.talk.finish(lambda fraction: setattr(item, "progress", round(share * fraction, 3)), item.cancel.is_set)
        if lines and not item.cancel.is_set():
            item.lines = self.attribute(item, lines, language=language, on_progress=lambda f: setattr(item, "progress", round(share + (1 - share) * f, 3)))

    def view(self, identifier: str, wait_s: float = 0.0, since_s: float = 0.0) -> dict:
        item = self.get(identifier)
        if wait_s > 0 and item.state == "reviewing":
            item.finished.wait(wait_s)
        out = {"version": VERSION, "id": item.id, "state": item.state, "progress": item.progress, "title": item.title,
               "seconds": round(item.talk.seconds, 1), **item.talk.view(since_s)}
        if item.lines is not None:
            out["lines"] = item.lines
        if item.error:
            out.update(error=item.error, error_es=item.error_es)
        return out

    def close(self, identifier: str) -> dict:
        item = self.get(identifier)
        item.cancel.set()
        with self._lock:
            self._open.pop(identifier, None)
        if item.state == "live":
            self.networks.release()
        return {"ok": True, "id": identifier}

    def shutdown(self) -> None:
        for item in list(self._open.values()):
            item.cancel.set()
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)

    # ------------------------------------------------------------------ who said each line
    def attribute(self, item: Listening, lines: list[dict], *, language: str = "auto", vocabulary: list[str] | None = None,
                  on_progress: Callable[[float], None] = lambda fraction: None) -> list[dict]:
        """``parts`` of each line: one, or several where people change in the middle of it. When its words have no times
        and more than one person is heard, that stretch is recognised again only to know when each word was said."""
        out = []
        for index, line in enumerate(lines):
            start, end = float(line["start_s"]), float(line["end_s"])
            text = " ".join(str(line.get("text") or "").split())
            tokens = text.split()
            whole = item.talk.attribute(start, end)[0]
            words = line.get("words")
            several = item.talk.changes(start, end)
            if several and tokens and not usable(words, tokens):
                words = self._timed(item, start, end, text, language, vocabulary)
            if several and tokens and usable(words, tokens):
                parts = [{**part, "text": " ".join(tokens[part.pop("from"):part.pop("to")])}
                         for part in item.talk.attribute(start, end, words)]
            else:
                whole.pop("from"), whole.pop("to")
                parts = [{**whole, "text": text}]
            out.append({"id": line.get("id", index), "parts": parts})
            on_progress((index + 1) / len(lines))
        return out

    def _timed(self, item: Listening, start: float, end: float, text: str, language: str, vocabulary) -> list[dict] | None:
        if self.recognise is None or end - start > 40:
            return None
        try:
            words = self.recognise(item.talk.sound(start, end), language, vocabulary or [])
        except AppError as exc:
            log.info("A line could not be timed by words (%s)", exc.code)
            return None
        if not words:
            return None
        from ..transcripts import realigned

        timed = realigned([{"word": w["word"], "start_ms": round(1000 * (start + w["start_s"])), "end_ms": round(1000 * (start + w["end_s"]))}
                           for w in words], text, round(1000 * start), round(1000 * end))
        return [{"word": w["word"], "start_s": w["start_ms"] / 1000, "end_s": w["end_ms"] / 1000} for w in timed]


def usable(words, tokens: list[str]) -> bool:
    return bool(words) and len(words) == len(tokens)
