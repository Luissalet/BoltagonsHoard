"""Reading aloud with a cast: phrases rendered ahead, kept by text and voice, and joined into a chapter.

Two routes give the same catalogue of voices. ``cpu`` renders with the local stock model and never touches a graphics
card. ``gpu`` sends each phrase to the resident engine with a synthetic reference of that voice, one phrase at a time, so
a conversation waits for one phrase at most.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import wave
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Condition, Event, Thread
from time import monotonic, time
from uuid import uuid4

import numpy as np

from .config import setting
from .hoard_link.atomic import write_json_atomic
from .hoard_link.media.ffmpeg import FFmpeg
from .reading_voices import Recipe, catalogue
from .rules.pronunciation import InvalidSpeechMarkup
from .rules.speech import SYNTHESIS_PROFILE, prepare_for_reading
from .rules.wording import plain
from .voice import DEFAULT_ENGINE, TERMINAL, ResidentVoice, VoiceError, normalize_text, split_text
from .voice_engine import ToneVoiceEngine, VoiceReference, VoiceSettings, VoiceStopped

VERSION = "boltagon.reading/v1"
REVISION = 2
LOG = logging.getLogger(__name__)
SAMPLE_RATE = 24_000
IDLE_S = 600.0
LEVEL_DBFS = -20.0
CHUNK_CHARS = 180
FORMATS = ("wav", "mp3", "m4b", "opus")
KEY = re.compile(r"^[0-9a-f]{40}$")
DONE = {"done", "error", "cancelled"}
APP = "boltagon-reading"
BACKGROUND = 3      # phrases of this rank wait until the machine has nothing better to do

# How a phrase is said. gain dB, pace, semitones, share of breathy voice, and the direction for engines that take one.
DELIVERIES = {
    "neutral": (0.0, 1.0, 0.0, 0.0, None),
    "whisper": (-6.0, 0.95, 0.0, 0.45, "susurrando, muy cerca, casi sin voz"),
    "murmur": (-3.5, 0.97, -0.5, 0.2, "en voz baja, para sí"),
    "shout": (3.0, 1.06, 1.5, 0.0, "a gritos, con mucha fuerza"),
    "exclaim": (1.5, 1.04, 0.7, 0.0, "con energía, exclamando"),
    "hurried": (0.5, 1.16, 0.5, 0.0, "deprisa, sin aliento"),
    "slow": (-1.0, 0.88, -0.4, 0.0, "despacio, cansado"),
    "trembling": (-2.0, 0.93, 0.7, 0.15, "con la voz temblorosa"),
    "cold": (-0.5, 0.95, -0.7, 0.0, "frío y seco, sin emoción"),
    "thought": (-3.0, 0.97, 0.0, 0.12, "como un pensamiento, íntimo y tranquilo"),
}
BREATHY = "af_nicole"
REFERENCE_TEXT = {
    "es": "Aquella mañana abrí la ventana y el pueblo seguía en silencio. Nadie había recogido la ropa del patio, "
          "y pensé que quizá aún quedaba tiempo para contarlo todo.",
    "en": "That morning I opened the window and the village was still quiet. Nobody had taken in the washing, "
          "and I thought there might still be time to tell the whole story.",
}
ERRORS = {
    "reading_voice_unknown": ("That voice is not in the reading catalogue.", "Esa voz no está en el catálogo de lectura.", 422),
    "reading_engine_off": ("The local reading voices are not installed.", "Las voces de lectura locales no están instaladas.", 503),
    "reading_gpu_off": ("The resident engine cannot read with this cast right now.", "El motor residente no puede leer con este reparto ahora mismo.", 503),
    "reading_text": ("There is nothing to say in this phrase.", "Esta frase no tiene nada que decir.", 422),
    "reading_markup": ("Check the pronunciation or pause marks in this phrase.", "Revisa las marcas de pronunciación o de pausa de esta frase.", 422),
    "reading_failed": ("The phrase could not be spoken.", "No se ha podido leer la frase.", 503),
    "reading_clip_missing": ("That phrase has not been prepared.", "Esa frase no se ha preparado.", 404),
    "reading_export_missing": ("That export was not found.", "No se ha encontrado esa exportación.", 404),
    "reading_export_empty": ("There are no phrases to export.", "No hay frases que exportar.", 422),
    "reading_format": ("That audio format needs FFmpeg, which was not found.", "Ese formato necesita FFmpeg y no se ha encontrado.", 503),
    "reading_closing": ("The reading service is closing.", "El servicio de lectura se está cerrando.", 503),
}


class ReadingError(Exception):
    def __init__(self, code: str, *, cause: str | None = None):
        self.code = code
        self.en, self.es, self.status = ERRORS[code]
        self.cause = cause
        super().__init__(self.en)

    def wire(self) -> dict:
        return {"code": self.code, "message": self.en, "message_es": self.es, **({"cause": self.cause} if self.cause else {})}


@dataclass(frozen=True)
class Line:
    text: str
    voice: str
    lang: str = "es-ES"
    speed: float = 1.0
    delivery: str = "neutral"
    key: str = ""
    speaker: str = ""
    pause_ms: int = 0
    mark: str = ""
    say: str = ""       # what the voice says, when it is not the text


@dataclass
class Clip:
    key: str
    body: str
    voice: str
    lang: str
    speed: float
    delivery: str
    engine: str
    wants: dict[str, tuple[int, int]] = field(default_factory=dict)
    state: str = "queued"
    error: ReadingError | None = None
    duration_ms: int | None = None


@dataclass
class Export:
    id: str
    title: str
    format: str
    engine: str
    lines: list[tuple[Line, str]]
    folder: Path
    state: str = "queued"
    done: int = 0
    error: ReadingError | None = None
    created: float = field(default_factory=time)
    stop: Event = field(default_factory=Event)
    result: dict | None = None


def level(samples: np.ndarray, gain_db: float) -> np.ndarray:
    """Trim the edges and bring speech to one loudness, so voices sit together."""
    window = SAMPLE_RATE // 50
    if samples.size < window:
        return samples
    frames = samples[:samples.size // window * window].reshape(-1, window)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    loud = np.flatnonzero(rms > max(1e-4, rms.max() * 0.02))
    if not loud.size:
        return samples
    voiced = np.sqrt((rms[rms > rms.max() * 0.15] ** 2).mean())
    start, end = max(0, (loud[0] - 1) * window), min(samples.size, (loud[-1] + 4) * window)
    out = samples[start:end] * (10 ** ((LEVEL_DBFS + gain_db) / 20) / voiced)
    peak = np.abs(out).max()
    if peak > 0.93:
        # A soft knee keeps a shout loud without flattening the rest of the phrase.
        over = np.abs(out) > 0.7
        out[over] = np.sign(out[over]) * (0.7 + 0.23 * np.tanh((np.abs(out[over]) - 0.7) / 0.23))
    fade = min(out.size // 2, SAMPLE_RATE // 200)
    ramp = np.linspace(0, 1, fade)
    out[:fade] *= ramp
    out[-fade:] *= ramp[::-1]
    return out


def stretch(samples: np.ndarray, ratio: float) -> np.ndarray:
    if abs(ratio - 1) < 1e-3 or not samples.size:
        return samples
    positions = np.arange(max(1, round(samples.size / ratio))) * ratio
    return np.interp(positions, np.arange(samples.size), samples).astype(np.float32)


def to_pcm(samples: np.ndarray) -> bytes:
    return np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


def write_wav(path: Path, pcm: bytes, rate: int = SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as pending:
        scratch = Path(pending.name)
    try:
        with wave.open(str(scratch), "wb") as audio:
            audio.setparams((1, 2, rate, 0, "NONE", ""))
            audio.writeframes(pcm)
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


class CpuVoices:
    """The stock model, or tones when the checks ask for them. Loaded on the first phrase and released when idle."""

    def __init__(self, folder: Path):
        self.choice = setting("READING_ENGINE", "auto").strip().lower()
        self.folder = Path(setting("KOKORO_DIR") or folder / "models" / "kokoro")
        self.runtime = None
        self._revision: str | None = None

    @property
    def engine_id(self) -> str:
        return ToneVoiceEngine.engine_id if self.choice == ToneVoiceEngine.engine_id else "kokoro"

    def problem(self) -> str | None:
        from importlib.util import find_spec

        if self.choice == "off":
            return "off"
        if self.choice == ToneVoiceEngine.engine_id:
            return None
        if not all((self.folder / name).is_file() for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin")):
            return "model_missing"
        return None if find_spec("kokoro_onnx") else "package_missing"

    def revision(self) -> str:
        if self._revision is None:
            if self.choice == ToneVoiceEngine.engine_id:
                self._revision = "tone-1"
            else:
                # Sizes tell apart the model files without reading 120 MB on the first request.
                self._revision = "kokoro-" + "-".join(
                    str((self.folder / name).stat().st_size) for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"))
        return self._revision

    def _style(self, recipe: Recipe, breath: float) -> np.ndarray:
        bank = self.runtime.runtime.voices
        style = sum(bank[name] * share for name, share in recipe.mix)
        return ((1 - breath) * style + breath * bank[BREATHY]).astype(np.float32) if breath else style.astype(np.float32)

    def speak(self, body: str, recipe: Recipe, lang: str, speed: float, delivery: str, stop: Event, voice: str = "") -> np.ndarray:
        gain, pace, tone, breath, _ = DELIVERIES[delivery]
        ratio = 2 ** ((recipe.pitch + tone) / 12)
        rate = min(2.0, max(0.5, recipe.speed * speed * pace / ratio))
        if self.choice != ToneVoiceEngine.engine_id and self.runtime is None:
            from .kokoro_voice import KokoroVoice

            runtime = KokoroVoice(self.folder / "kokoro-v1.0.int8.onnx", self.folder / "voices-v1.0.bin")
            runtime.load(stop)
            self.runtime = runtime
        parts: list[np.ndarray] = []
        for text, _ in split_text(body, CHUNK_CHARS):
            if stop.is_set():
                raise VoiceStopped()
            if isinstance(text, int):
                parts.append(np.zeros(round(SAMPLE_RATE * text / 1000), dtype=np.float32))
            elif self.choice == ToneVoiceEngine.engine_id:
                pcm = ToneVoiceEngine().synthesize(plain(text), VoiceSettings(voice, lang, rate), stop)
                raw = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
                parts.append(stretch(raw, ToneVoiceEngine.sample_rate / SAMPLE_RATE))
            else:
                parts.append(stretch(self.runtime.render(text, self._style(recipe, breath), lang, rate), ratio))
        return level(np.concatenate(parts) if parts else np.zeros(1, dtype=np.float32), gain)

    def close(self) -> None:
        if self.runtime is not None:
            self.runtime.close()
            self.runtime = None


class ReadingStudio:
    def __init__(self, folder: Path, resident: ResidentVoice):
        self.folder = folder / "reading"
        self.cpu = CpuVoices(folder)
        self.resident = resident
        self.limit_bytes = int(setting("READING_CACHE_MB", "2048")) * 1024 * 1024
        self._condition = Condition()
        self._stop = Event()
        self._clips: dict[str, Clip] = {}
        self._workers: dict[str, Thread] = {}
        self._exports: dict[str, Export] = {}
        self._active: dict[str, str] = {}
        self._written = 0
        self.rendered = 0
        self.free = lambda: True        # is it a good moment for what nobody is waiting for?
        self.pace: dict[str, float] = {}        # seconds of work for each second of sound, by engine

    # -- what can speak -------------------------------------------------
    def engines(self) -> list[dict]:
        problem = self.cpu.problem()
        health = self.resident.health()
        capable = health["engine_id"] in (DEFAULT_ENGINE, ToneVoiceEngine.engine_id)
        usable = capable and problem is None and health["state"] in ("ready", "cold", "busy", "loading")
        return [
            {"id": "cpu", "engine_id": self.cpu.engine_id, "available": problem is None, "reason": problem,
             "loaded": self.cpu.runtime is not None},
            {"id": "gpu", "engine_id": health["engine_id"], "available": usable, "loaded": health["loaded"],
             "reason": None if usable else (problem or ("unsupported" if not capable else health["state"]))},
        ]

    def voices(self, lang: str | None = None) -> dict:
        return {"version": VERSION, "voices": [voice.wire() for voice in catalogue().values()],
                "engines": self.engines(), "deliveries": list(DELIVERIES), "formats": self.formats()}

    def formats(self) -> list[str]:
        return list(FORMATS) if FFmpeg().available() else ["wav"]

    def _check_engine(self, engine: str) -> None:
        cpu, gpu = self.engines()
        if not cpu["available"]:
            raise ReadingError("reading_engine_off", cause=cpu["reason"])
        if engine == "gpu" and not gpu["available"]:
            raise ReadingError("reading_gpu_off", cause=gpu["reason"])

    # -- phrases --------------------------------------------------------
    def _path(self, key: str) -> Path:
        return self.folder / "clips" / key[:2] / f"{key}.wav"

    def _clip(self, line: Line, engine: str, dictionary: Mapping[str, str] | None) -> Clip:
        voice = catalogue().get(line.voice)
        if voice is None:
            raise ReadingError("reading_voice_unknown")
        body = normalize_text(line.say or line.text)
        try:
            body = normalize_text(prepare_for_reading(body, language=line.lang, dictionary=dictionary)) if body else ""
        except InvalidSpeechMarkup as exc:
            raise ReadingError("reading_markup") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise ReadingError("reading_failed", cause="speech_rules") from exc
        if not any(c.isalnum() for c in body):
            raise ReadingError("reading_text")
        speed = round(line.speed, 2)
        source = self.cpu.revision() if engine == "cpu" else f"{self.resident.cache.namespace}/{self.cpu.revision()}"
        parts = [VERSION, REVISION, SYNTHESIS_PROFILE, source, voice.recipe(line.lang).key(), voice.id, line.lang[:2].lower(),
                 line.lang, speed, line.delivery, DELIVERIES[line.delivery][:4], body]
        key = hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:40]
        return Clip(key, body, voice.id, line.lang, speed, line.delivery, engine)

    def _ready_ms(self, key: str) -> int | None:
        try:
            with wave.open(str(self._path(key)), "rb") as audio:
                return round(audio.getnframes() * 1000 / audio.getframerate()) if audio.getnframes() else None
        except (OSError, EOFError, wave.Error):
            return None

    def _want(self, fresh: Clip, owner: str, rank: tuple[int, int]) -> Clip:
        clip = self._clips.get(fresh.key)
        if clip is None or clip.state == "error":
            clip = self._clips[fresh.key] = fresh
        if clip.state == "ready" and self._ready_ms(clip.key) is None:
            clip.state = "queued"
        if clip.state == "queued":
            ready = self._ready_ms(clip.key)
            if ready is not None:
                clip.state, clip.duration_ms = "ready", ready
                try:
                    os.utime(self._path(clip.key))
                except OSError:
                    pass
            else:
                clip.wants[owner] = min(rank, clip.wants.get(owner, rank))
        return clip

    def prepare(self, lines: list[Line], *, engine: str = "cpu", session: str = "", urgent: int = 1,
                dictionary: Mapping[str, str] | None = None, wait_ms: int = 0) -> dict:
        """Ask for phrases in reading order. A later call of the same session replaces what it still had waiting."""
        self._check_engine(engine)
        owner = f"session:{session or uuid4().hex}"
        rows: list[Clip | ReadingError] = []
        for line in lines:
            try:
                rows.append(self._clip(line, engine, dictionary))
            except ReadingError as exc:
                rows.append(exc)
        with self._condition:
            if self._stop.is_set():
                raise ReadingError("reading_closing")
            self._release_owner(owner)
            for index, row in enumerate(rows):
                if isinstance(row, Clip):
                    rows[index] = self._want(row, owner, (0 if index < urgent else 1, index))
            self._start(engine)
            self._condition.notify_all()
            first = next((row for row in rows if isinstance(row, Clip)), None)
            if wait_ms and first is not None:
                self._condition.wait_for(lambda: first.state in ("ready", "error") or self._stop.is_set(), wait_ms / 1000)
            return {"version": VERSION, "engine": engine, "session": session, "lines": [
                {"index": index, "key": lines[index].key, **(self._view(row) if isinstance(row, Clip)
                                                              else {"state": "error", "error": row.wire()})}
                for index, row in enumerate(rows)
            ]}

    def _release_owner(self, owner: str) -> None:
        for key in [key for key, clip in self._clips.items() if owner in clip.wants]:
            clip = self._clips[key]
            del clip.wants[owner]
            if not clip.wants and clip.state == "queued":
                del self._clips[key]

    def forget(self, session: str) -> dict:
        with self._condition:
            before = sum(clip.state == "queued" for clip in self._clips.values())
            self._release_owner(f"session:{session}")
            return {"version": VERSION, "dropped": before - sum(clip.state == "queued" for clip in self._clips.values())}

    @staticmethod
    def _view(clip: Clip) -> dict:
        return {"clip": clip.key, "state": clip.state, "voice": clip.voice, "url": f"/api/reading/clips/{clip.key}",
                "duration_ms": clip.duration_ms, **({"error": clip.error.wire()} if clip.error else {})}

    def status(self, keys: list[str]) -> dict:
        with self._condition:
            queue = {engine: sum(c.state == "queued" and c.engine == engine for c in self._clips.values()) for engine in ("cpu", "gpu")}
            rows = [self._view(self._clips[key]) if key in self._clips else self._stored(key) for key in keys]
        return {"version": VERSION, "engines": self.engines(), "queued": queue, "rendered": self.rendered, "clips": rows}

    def _stored(self, key: str) -> dict:
        ready = self._ready_ms(key)
        return ({"clip": key, "state": "ready", "url": f"/api/reading/clips/{key}", "duration_ms": ready} if ready is not None
                else {"clip": key, "state": "missing"})

    def audio(self, key: str, *, wait_ms: int = 0) -> Path:
        if not KEY.match(key):
            raise ReadingError("reading_clip_missing")
        with self._condition:
            clip = self._clips.get(key)
            if clip is not None and wait_ms:
                self._condition.wait_for(lambda: clip.state in ("ready", "error") or self._stop.is_set(), wait_ms / 1000)
            if clip is not None and clip.error is not None:
                raise clip.error
        path = self._path(key)
        if self._ready_ms(key) is None:
            if clip is not None:
                raise PendingClip()
            raise ReadingError("reading_clip_missing")
        return path

    # -- workers --------------------------------------------------------
    def _start(self, engine: str) -> None:
        worker = self._workers.get(engine)
        if worker is None or not worker.is_alive():
            worker = self._workers[engine] = Thread(target=self._work, args=(engine,), name=f"reading-{engine}", daemon=True)
            worker.start()

    def _next(self, engine: str) -> Clip | None:
        best = min(self._waiting(engine), key=lambda clip: min(clip.wants.values()), default=None)
        return None if best is not None and min(best.wants.values())[0] >= BACKGROUND and not self.free() else best

    def _waiting(self, engine: str) -> list[Clip]:
        return [clip for clip in self._clips.values() if clip.state == "queued" and clip.engine == engine and clip.wants]

    def _work(self, engine: str) -> None:
        idle_since = monotonic()
        while not self._stop.is_set():
            with self._condition:
                self._condition.wait_for(lambda: self._stop.is_set() or self._next(engine) is not None, 4 if self._waiting(engine) else IDLE_S)
                clip = None if self._stop.is_set() else self._next(engine)
                if clip is None and not self._stop.is_set() and (self._waiting(engine) or monotonic() - idle_since < IDLE_S):
                    continue
                if clip is None:
                    if engine == "cpu":
                        self.cpu.close()
                    self._workers.pop(engine, None)
                    return
                clip.state = "working"
                self._active[engine] = clip.key
            error, duration, began = None, None, monotonic()
            try:
                samples = (self._speak_cpu if engine == "cpu" else self._speak_gpu)(clip)
                pcm = to_pcm(samples)
                write_wav(self._path(clip.key), pcm)
                duration = round(len(pcm) / 2 * 1000 / SAMPLE_RATE)
                share = (monotonic() - began) * 1000 / max(1, duration)
                self.pace[engine] = share if engine not in self.pace else 0.9 * self.pace[engine] + 0.1 * share
                self._written += len(pcm)
            except VoiceStopped:
                error = ReadingError("reading_closing")
            except ReadingError as exc:
                error = exc
            except VoiceError as exc:
                error = ReadingError("reading_failed", cause=exc.code)
            except Exception as exc:
                LOG.exception("A reading phrase failed")
                error = ReadingError("reading_failed", cause=type(exc).__name__)
            with self._condition:
                self._active.pop(engine, None)
                clip.state = "error" if error else "ready"
                clip.error, clip.duration_ms = error, duration
                clip.wants.clear()
                self.rendered += error is None
                self._condition.notify_all()
            idle_since = monotonic()
            if self._written > 64 * 1024 * 1024:
                self._written = 0
                self._prune()

    def _speak_cpu(self, clip: Clip) -> np.ndarray:
        return self.cpu.speak(clip.body, catalogue()[clip.voice].recipe(clip.lang), clip.lang, clip.speed, clip.delivery,
                              self._stop, clip.voice)

    def _reference(self, voice: str, lang: str) -> VoiceReference:
        """A short synthetic recording of the catalogue voice, made once with the stock model."""
        locale = "en" if lang.lower().startswith("en") else "es"
        recipe = catalogue()[voice].recipe(locale)
        stamp = hashlib.sha256(json.dumps([REVISION, self.cpu.revision(), recipe.key()]).encode()).hexdigest()[:10]
        folder = self.folder / "voices" / f"{voice}-{locale}-{stamp}"
        wav = folder / "reference.wav"
        if not wav.is_file():
            samples = self.cpu.speak(REFERENCE_TEXT[locale], recipe, "en-US" if locale == "en" else "es-ES", 1.0, "neutral",
                                     self._stop, voice)
            write_wav(wav, to_pcm(samples))
        return VoiceReference(f"reading-{voice}-{locale}-{stamp}", wav, REFERENCE_TEXT[locale], folder / "cache")

    def _speak_gpu(self, clip: Clip) -> np.ndarray:
        gain, pace, _, _, direction = DELIVERIES[clip.delivery]
        reference = self._reference(clip.voice, clip.lang)
        speed = min(2.0, max(0.5, clip.speed * pace))
        settings = VoiceSettings("reading:" + reference.profile_id, clip.lang, speed, reference,
                                 style=direction if self.resident.engine_id == DEFAULT_ENGINE else None)
        while True:
            try:
                job = self.resident.submit(plain(clip.body), settings, conversation_id=reference.profile_id, profile_app=APP)
                break
            except VoiceError as exc:
                if exc.code == "voice_style_unavailable" and settings.style:
                    settings = VoiceSettings(settings.voice, settings.lang, settings.speed, reference)
                elif exc.code != "voice_queue_full" or self._stop.wait(0.5):
                    raise
        while job.state not in TERMINAL:
            self.resident.view(job, wait_s=0.5)
            if self._stop.is_set():
                job.stop.set()
                raise VoiceStopped()
        if job.error is not None:
            if job.error.code == "voice_style_unavailable" and settings.style:
                job = self.resident.submit(plain(clip.body), VoiceSettings(settings.voice, settings.lang, settings.speed, reference),
                                           conversation_id=reference.profile_id, profile_app=APP)
                self.resident.view(job, wait_s=120)
            if job.error is not None:
                raise job.error
        self.resident.read_profile_wav(job)  # Checks the generated-audio mark before anything is kept.
        with wave.open(str(job.result.path), "rb") as audio:
            rate = audio.getframerate()
            raw = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32) / 32768
        return level(stretch(raw, rate / SAMPLE_RATE), gain)

    def _prune(self) -> None:
        files = []
        for path in (self.folder / "clips").glob("*/*.wav"):
            try:
                stat = path.stat()
            except OSError:
                continue
            files.append((stat.st_mtime, stat.st_size, path))
        excess = sum(size for _, size, _ in files) - self.limit_bytes
        with self._condition:
            held = {key for job in self._exports.values() if job.state not in DONE for _, key in job.lines}
        for _, size, path in sorted(files):
            if excess <= 0:
                break
            if path.stem in held:
                continue
            path.unlink(missing_ok=True)
            excess -= size

    # -- a whole chapter ------------------------------------------------
    def export(self, lines: list[Line], *, title: str, format: str = "wav", engine: str = "cpu",
               dictionary: Mapping[str, str] | None = None, rank: int = 2) -> dict:
        self._check_engine(engine)
        if format != "wav" and not FFmpeg().available():
            raise ReadingError("reading_format")
        kept: list[tuple[Line, str]] = []
        fresh: list[Clip] = []
        for line in lines:
            try:
                clip = self._clip(line, engine, dictionary)
            except ReadingError as exc:
                if exc.code == "reading_text":
                    continue  # A line of dots or a separator only lengthens the pause before the next one.
                raise
            fresh.append(clip)
            kept.append((line, clip.key))
        if not kept:
            raise ReadingError("reading_export_empty")
        job = Export(uuid4().hex, title.strip() or "Lectura", format, engine, kept, self.folder / "exports")
        with self._condition:
            if self._stop.is_set():
                raise ReadingError("reading_closing")
            self._exports[job.id] = job
            for index, clip in enumerate(fresh):
                self._want(clip, f"export:{job.id}", (rank, index))
            self._start(engine)
            self._condition.notify_all()
        Thread(target=self._assemble, args=(job,), name="reading-export", daemon=True).start()
        return self.export_view(job.id)

    def hurry(self, job_id: str) -> None:
        """Somebody is waiting for this export: do not leave it for a quiet moment."""
        with self._condition:
            owner = f"export:{self._find_export(job_id).id}"
            for clip in self._clips.values():
                if owner in clip.wants:
                    clip.wants[owner] = (min(2, clip.wants[owner][0]), clip.wants[owner][1])
            self._condition.notify_all()

    def _find_export(self, job_id: str) -> Export:
        job = self._exports.get(job_id)
        if job is None:
            raise ReadingError("reading_export_missing")
        return job

    def export_view(self, job_id: str) -> dict:
        with self._condition:
            job = self._find_export(job_id)
            return {"version": VERSION, "export_id": job.id, "title": job.title, "format": job.format, "state": job.state,
                    "done": job.done, "total": len(job.lines), "error": job.error.wire() if job.error else None,
                    **(job.result or {})}

    def export_file(self, job_id: str, name: str) -> Path:
        with self._condition:
            job = self._find_export(job_id)
            entry = next((item for item in (job.result or {}).get("files", ()) if item["kind"] == name), None)
        if entry is None or not Path(entry["path"]).is_file():
            raise ReadingError("reading_export_missing")
        return Path(entry["path"])

    def cancel_export(self, job_id: str) -> dict:
        with self._condition:
            job = self._find_export(job_id)
            if job.state not in DONE:
                job.stop.set()
                self._release_owner(f"export:{job.id}")
                self._condition.notify_all()
                self._condition.wait_for(lambda: job.state in DONE, 10)
        return self.export_view(job_id)

    def _assemble(self, job: Export) -> None:
        folder: Path | None = None
        try:
            with self._condition:
                job.state = "speaking"
            for index, (_, key) in enumerate(job.lines):
                with self._condition:
                    self._condition.wait_for(lambda: job.stop.is_set() or self._stop.is_set() or key not in self._clips
                                             or self._clips[key].state in ("ready", "error"))
                    if job.stop.is_set() or self._stop.is_set():
                        raise VoiceStopped()
                    clip = self._clips.get(key)
                    if clip is not None and clip.error is not None:
                        raise clip.error
                    job.done = index + 1
            with self._condition:
                job.state = "joining"
            slug = re.sub(r"[^\w-]+", "-", job.title, flags=re.UNICODE).strip("-_")[:60] or "lectura"
            folder = job.folder / f"{slug}-{job.id[:8]}"
            folder.mkdir(parents=True, exist_ok=True)
            job.result = self._join(job, folder, slug)
            state, error = "done", None
        except VoiceStopped:
            state, error = "cancelled", None
        except ReadingError as exc:
            state, error = "error", exc
        except Exception as exc:
            LOG.exception("A reading export failed")
            state, error = "error", ReadingError("reading_failed", cause=type(exc).__name__)
        with self._condition:
            job.state, job.error = state, error
            self._release_owner(f"export:{job.id}")
            self._condition.notify_all()

    def _join(self, job: Export, folder: Path, slug: str) -> dict:
        marks: list[dict] = []
        chapters: list[dict] = []
        frames = 0
        wav = folder / f"{slug}.wav"
        with wave.open(str(wav), "wb") as out:
            out.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
            for index, (line, key) in enumerate(job.lines):
                if job.stop.is_set() or self._stop.is_set():
                    raise VoiceStopped()
                with wave.open(str(self._path(key)), "rb") as clip:
                    pcm = clip.readframes(clip.getnframes())
                start = frames
                out.writeframesraw(pcm)
                frames += len(pcm) // 2
                if line.mark or not chapters:
                    chapters.append({"title": line.mark or job.title, "start_ms": round(start * 1000 / SAMPLE_RATE)})
                marks.append({"index": index, "key": line.key, "speaker": line.speaker, "voice": line.voice, "text": line.text,
                              "start_ms": round(start * 1000 / SAMPLE_RATE), "end_ms": round(frames * 1000 / SAMPLE_RATE)})
                if line.pause_ms and index + 1 < len(job.lines):
                    silence = round(SAMPLE_RATE * line.pause_ms / 1000)
                    out.writeframesraw(bytes(silence * 2))
                    frames += silence
        total = round(frames * 1000 / SAMPLE_RATE)
        for chapter, following in zip(chapters, [*chapters[1:], {"start_ms": total}], strict=True):
            chapter["end_ms"] = following["start_ms"]
        write_json_atomic(folder / f"{slug}.json", {"version": VERSION, "title": job.title, "duration_ms": total,
                                                    "chapters": chapters, "lines": marks})
        (folder / f"{slug}.srt").write_text(srt(marks), encoding="utf-8", newline="\n")
        (folder / f"{slug}.txt").write_text("".join(
            f"{m['start_ms'] / 1000:.3f}\t{m['end_ms'] / 1000:.3f}\t{m['speaker'] + ': ' if m['speaker'] else ''}{one_line(m['text'])}\n"
            for m in marks), encoding="utf-8", newline="\n")
        audio = wav
        if job.format != "wav":
            audio = folder / f"{slug}.{job.format}"
            encode(wav, audio, title=job.title, chapters=chapters, duration_ms=total)
            wav.unlink(missing_ok=True)
        files = [("audio", audio), ("srt", folder / f"{slug}.srt"), ("labels", folder / f"{slug}.txt"), ("marks", folder / f"{slug}.json")]
        return {"duration_ms": total, "chapters": chapters, "files": [
            {"kind": kind, "name": path.name, "path": str(path), "bytes": path.stat().st_size,
             "url": f"/api/reading/exports/{job.id}/files/{kind}"} for kind, path in files]}

    def export_clips(self, job_id: str) -> list[dict]:
        """The phrases of an export in order, each with the state of its clip, to listen before it is joined."""
        with self._condition:
            return [self._view(self._clips[key]) if key in self._clips else self._stored(key)
                    for _, key in self._find_export(job_id).lines]

    def close(self) -> None:
        self._stop.set()
        with self._condition:
            self._condition.notify_all()
            workers = list(self._workers.values())
        for worker in workers:
            worker.join(timeout=10)


class PendingClip(Exception):
    """The phrase exists and is still being spoken."""


CODECS = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "3"],
    "m4b": ["-c:a", "aac", "-b:a", "96k", "-f", "mp4", "-movflags", "+faststart"],
    "m4a": ["-c:a", "aac", "-b:a", "64k", "-f", "mp4", "-movflags", "+faststart"],
    "opus": ["-c:a", "libopus", "-b:a", "48k"],
}


#: The same formats with the codecs that come with PyAV, for a machine without the FFmpeg program.
INSIDE = {"mp3": ("libmp3lame", 128_000, "mp3", 24_000), "m4b": ("aac", 96_000, "mp4", 24_000), "m4a": ("aac", 64_000, "mp4", 24_000), "opus": ("libopus", 48_000, "ogg", 48_000)}
#: What the voices say is as quiet as a film leaves its dialogues, and on a train that is not heard. The peaks are held.
LOUDER = (("volume", "5dB"), ("alimiter", "level=false:limit=0.85:attack=5:release=60"))


def can_encode(kind: str) -> bool:
    if FFmpeg().available():
        return kind in CODECS
    try:
        import av
    except ImportError:
        return False
    return kind in INSIDE and INSIDE[kind][0] in av.codecs_available


def encode_inside(wav: Path, target: Path, *, title: str, chapters: list[dict], louder: bool = False) -> None:
    from fractions import Fraction

    import av
    codec, bits, container, rate = INSIDE[target.suffix.lstrip(".")]
    with av.open(str(wav)) as source, av.open(str(target), "w", format=container, options={"movflags": "+faststart"} if container == "mp4" else {}) as out:
        sound = source.streams.audio[0]
        stream = out.add_stream(codec, rate=rate, layout="mono")
        stream.bit_rate = bits
        out.metadata["title"] = one_line(title)
        if hasattr(out, "set_chapters"):
            out.set_chapters([{"id": n, "start": c["start_ms"], "end": max(c["end_ms"], c["start_ms"] + 1), "time_base": Fraction(1, 1000), "metadata": {"title": one_line(c["title"])}}
                              for n, c in enumerate(chapters)])
        graph = av.filter.Graph()
        steps = [graph.add_abuffer(template=sound), *(graph.add(name, args) for name, args in (LOUDER if louder else ())),
                 graph.add("aformat", f"sample_fmts={stream.format.name}:sample_rates={rate}:channel_layouts=mono"), graph.add("abuffersink")]
        graph.link_nodes(*steps).configure()

        def drain() -> None:
            while True:
                try:
                    frame = graph.pull()
                except (av.error.BlockingIOError, av.error.EOFError):
                    return
                out.mux(stream.encode(frame))

        for frame in source.decode(sound):
            graph.push(frame)
            drain()
        graph.push(None)
        drain()
        out.mux(stream.encode(None))


def encode(wav: Path, target: Path, *, title: str, chapters: list[dict], duration_ms: int, louder: bool = False) -> None:
    """Write ``wav`` in the format of the target's extension, with its title and its chapters. ``louder``: to be heard on the road."""
    if not FFmpeg().available():
        return encode_inside(wav, target, title=title, chapters=chapters, louder=louder)
    info = target.with_name(target.name + ".ffmeta")
    info.write_text(ffmetadata(title, chapters), encoding="utf-8", newline="\n")
    try:
        FFmpeg().run(["-i", str(wav), "-i", str(info), "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
                      *(["-af", ",".join(f"{name}={args}" for name, args in LOUDER)] if louder else []), *CODECS[target.suffix.lstrip(".")], str(target)], duration_s=duration_ms / 1000)
    finally:
        info.unlink(missing_ok=True)


def one_line(text: str) -> str:
    return " ".join(text.split())


def stamp(ms: int) -> str:
    seconds, rest = divmod(ms, 1000)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d},{rest:03d}"


def srt(marks: list[dict]) -> str:
    return "".join(f"{n}\n{stamp(m['start_ms'])} --> {stamp(m['end_ms'])}\n{one_line(m['text'])}\n\n" for n, m in enumerate(marks, 1))


def ffmetadata(title: str, chapters: list[dict]) -> str:
    def safe(text: str) -> str:
        return re.sub(r"([=;#\\])", r"\\\1", one_line(text))

    return ";FFMETADATA1\n" + f"title={safe(title)}\n" + "".join(
        f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={c['start_ms']}\nEND={max(c['end_ms'], c['start_ms'] + 1)}\ntitle={safe(c['title'])}\n"
        for c in chapters)
