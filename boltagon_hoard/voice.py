"""A resident voice worker, a WAV phrase cache and a buffered PCM stream."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import wave
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, nullcontext
from dataclasses import dataclass, field, replace
from functools import partial
from importlib.util import find_spec
from itertools import chain
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Condition, Event, Lock, Thread
from time import monotonic
from unicodedata import normalize
from uuid import uuid4

from .hoard_link.atomic import write_json_atomic
from .hoard_link.lease import LeaseError
from .config import setting
from .personalization import voice_revision
from .hub_client import NO_HUB, HubClient
from .rules.pronunciation import InvalidSpeechMarkup
from .rules.speech import SYNTHESIS_PROFILE, pause_spans, prepare_for_synthesis
from .voice_engine import (ToneVoiceEngine, VoiceDurationExceeded, VoiceEngine, VoiceHubUnavailable,
                           VoiceInvalidAudio, VoiceLeaseUnavailable, VoiceSettings, VoiceStopped,
                           VoiceStyleUnavailable, VoiceWorkerUnavailable, decode_frame_budget)
from .voice_process import ProcessVoiceEngine, configured_timeout
from .voice_provenance import (WATERMARK, add_wav_metadata, detect_pcm_reader, detect_wav, has_cached_metadata,
                               mark_pcm, period_frames, provenance)
from .voice_quality import (MAX_SILENCE_S, MAX_TAKE_S, REVISION as QUALITY_REVISION, LiveLeveler,
                            TakeRejected, check_join, check_take, transcript_matches)

VERSION = "cyrano.voice/v0"
DEFAULT_ENGINE = "qwen3-tts"
PRELOAD = (("Vale.", "es-ES"), ("Un momento.", "es-ES"), ("Okay.", "en"), ("One moment.", "en"))
TERMINAL = {"succeeded", "error", "cancelled"}
NORMAL_CHARS = 180
SLOW_CHARS = 80
BUFFER_MARGIN_S = 0.025
CACHE_RETRY_FRACTION = 0.8
LOG = logging.getLogger(__name__)
CacheTranscriber = Callable[[bytes, int, str], str | None]

ERRORS = {
    "voice_style_unavailable": ("This voice runtime does not accept style instructions.", "Este motor de voz no admite indicaciones de estilo."),
    "voice_demo_unavailable": ("The active engine does not design demonstration voices.", "El motor activo no diseña voces de demostración."),
    "invalid_voice_demo": ("Use a short sample without a profile, conversation or personal dictionary.", "Usa una muestra breve sin perfil, conversación ni diccionario personal."),
    "invalid_voice_text": ("Voice text must contain at least one non-whitespace character.", "El texto de voz debe contener algún carácter que no sea un espacio."),
    "voice_internal_error": ("The voice job failed.", "La solicitud de voz ha fallado."),
    "voice_disabled": ("No voice engine is configured.", "No hay un motor de voz configurado."),
    "no_hub": ("Voice synthesis is unavailable without a Hub client.", "La síntesis de voz no está disponible sin Hub."),
    "voice_conversation_storage": ("The conversation voice could not be saved.", "No se ha podido guardar la voz de la conversación."),
    "voice_conversation_mismatch": ("The conversation already uses a different voice.", "La conversación ya usa otra voz."),
    "voice_unknown": ("The requested voice is unavailable.", "La voz solicitada no está disponible."),
    "voice_engine_unavailable": ("The requested voice engine is unavailable.", "El motor de voz solicitado no está disponible."),
    "voice_worker_unavailable": ("The voice process is unavailable.", "El proceso de voz no está disponible."),
    "voice_paused": ("Voice is paused. Resume it to synthesize.", "La voz está en pausa. Reanúdala para sintetizar."),
    "voice_load_failed": ("The voice engine could not load.", "No se ha podido cargar el motor de voz."),
    "voice_config_invalid": ("The voice engine configuration is invalid.", "La configuración del motor de voz no es válida."),
    "voice_lease_unavailable": ("The GPU reservation is unavailable. Retry synthesis.", "La reserva de GPU no está disponible. Vuelve a intentar la síntesis."),
    "voice_synthesis_failed": ("The voice engine could not produce audio.", "El motor de voz no ha podido generar audio."),
    "voice_quality_failed": ("The audio failed the quality checks.", "El audio no ha superado las comprobaciones de calidad."),
    "invalid_speech_markup": ("Check the inline pronunciation and pause duration.", "Revisa la pronunciación en línea y la duración de las pausas."),
    "voice_normalization_failed": ("The text could not be prepared for speech.", "No se ha podido preparar el texto para la voz."),
    "voice_cache_failed": ("The voice cache could not store audio.", "La caché de voz no ha podido guardar el audio."),
    "voice_queue_full": ("The voice queue is full.", "La cola de voz está llena."),
    "voice_stopping": ("The voice service is stopping.", "El servicio de voz se está cerrando."),
    "voice_job_missing": ("The voice job was not found.", "No se ha encontrado la solicitud de voz."),
    "voice_not_pending": ("The voice job has already finished.", "La solicitud de voz ya ha terminado."),
    "voice_cancelled": ("The voice job was cancelled.", "La solicitud de voz se ha cancelado."),
    "voice_audio_pending": ("The WAV is still being generated.", "Todavía se está generando el WAV."),
    "voice_provenance_failed": ("Generated audio could not be verified.", "No se ha podido verificar el audio generado."),
    "voice_profile_required": ("A granted voice profile is required for marked audio.", "El audio marcado requiere un perfil de voz autorizado."),
}


class VoiceError(Exception):
    def __init__(self, code: str, status: int = 503, *, cause: str | None = None, error: Exception | None = None):
        super().__init__(ERRORS[code][0])
        self.code = code
        self.status = status
        self.cause = {"code": cause, "exception": type(error).__name__} if cause else None

    def wire(self) -> dict:
        en, es = ERRORS[self.code]
        result = {"code": self.code, "message": en, "message_es": es}
        if self.cause:
            result["cause"] = self.cause
        return result


def failure_cause(exc: Exception) -> str:
    if isinstance(exc, VoiceWorkerUnavailable):
        return str(exc)
    if isinstance(exc, VoiceLeaseUnavailable):
        return "gpu_reservation_busy"
    if isinstance(exc, LeaseError):
        return "gpu_reservation_rejected"
    if isinstance(exc, ImportError):
        return "runtime_missing"
    if isinstance(exc, FileNotFoundError):
        return "assets_missing"
    if isinstance(exc, PermissionError):
        return "assets_inaccessible"
    if isinstance(exc, (TypeError, ValueError, OverflowError)):
        return "invalid_settings"
    return "engine_runtime_error"


def normalize_text(text: str) -> str:
    return " ".join(normalize("NFC", text).split())


def synthesize_pcm(engine: VoiceEngine, text: str, settings: VoiceSettings, stop: Event) -> bytes:
    pcm = engine.synthesize(text, settings, stop)
    if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2:
        raise ValueError("Expected nonempty PCM16 bytes")
    return pcm


def take_chunk(text: str, limit: int) -> tuple[str, str]:
    # Match punctuation only at a word boundary to preserve decimals and abbreviations without spaces.
    punctuation = r"(?<=[.!?…;:])\s" if limit == NORMAL_CHARS else r"(?<=[.!?…;:,])\s"
    boundary = re.search(punctuation, text[:limit + 1])
    if boundary:
        end = boundary.start()
    elif len(text) <= limit:
        return text, ""
    else:
        end = text.rfind(" ", 0, limit + 1)
        if end < 1:
            end = limit
    return text[:end], text[end:].lstrip()


def split_text(text: str, limit: int) -> deque[tuple[str | int, int]]:
    chunks = deque()
    position = 0
    for start, end, milliseconds in chain(pause_spans(text), ((len(text), len(text), None),)):
        pending = text[position:start].lstrip()
        skipped = start - position - len(pending)
        while pending:
            chunk, tail = take_chunk(pending, limit)
            chunks.append((chunk.rstrip(), skipped + len(pending) - len(tail)))
            pending, skipped = tail, 0
        if milliseconds is not None:
            position = end
            while position < len(text) and text[position].isspace():
                position += 1
            chunks.append((milliseconds, skipped + position - start))
    return chunks


@dataclass(frozen=True)
class Clip:
    path: Path
    frames: int
    size: int
    offset_frames: int = 0
    duration_limited: bool = False

    def pcm(self, offset: int = 0, frames: int | None = None) -> bytes:
        with wave.open(str(self.path), "rb") as audio:
            audio.setpos(self.offset_frames + offset)
            return audio.readframes(self.frames - offset if frames is None else frames)


@dataclass(frozen=True)
class PcmBlock:
    samples: bytes

    @property
    def frames(self) -> int:
        return len(self.samples) // 2

    def pcm(self, offset: int = 0, frames: int | None = None) -> bytes:
        end = None if frames is None else (offset + frames) * 2
        return self.samples[offset * 2:end]


class PhraseCache:
    def __init__(self, folder: Path, namespace: str, sample_rate: int, *, generated: bool = False):
        self.folder = folder
        self.namespace = namespace
        self.sample_rate = sample_rate
        self.generated = generated

    def path(self, text: str, settings: VoiceSettings) -> Path:
        parts = [VERSION, self.namespace, self.sample_rate, text, settings.voice, settings.lang, settings.speed]
        if settings.seed is not None:
            parts.append(settings.seed)
        if self.generated:
            parts.append(WATERMARK)
        if settings.style is not None or settings.demo_description is not None:
            parts.extend(("phrase-style-v1", settings.style, settings.demo_description))
        key = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return self.folder / (hashlib.sha256(key).hexdigest() + ".wav")

    def lookup(self, path: Path) -> Clip | None:
        try:
            with wave.open(str(path), "rb") as audio:
                frames = audio.getnframes()
                if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, self.sample_rate):
                    if frames:
                        audio.setpos(frames - 1)
                        if len(audio.readframes(1)) != 2:
                            return None
                        if self.generated:
                            if not has_cached_metadata(path):
                                return None
                            audio.rewind()
                            if not detect_pcm_reader(audio.readframes, sample_rate=self.sample_rate):
                                return None
                        return Clip(path, frames, path.stat().st_size)
        except (OSError, EOFError, wave.Error):
            pass
        return None

    def write(self, path: Path, pieces: Iterator[bytes], *, limited_path: Callable[[], Path] | None = None) -> Clip:
        self.folder.mkdir(parents=True, exist_ok=True)
        frames = 0
        limited = False
        with NamedTemporaryFile(dir=self.folder, suffix=".part", delete=False) as pending:
            scratch = Path(pending.name)
        try:
            with wave.open(str(scratch), "wb") as audio:
                audio.setparams((1, 2, self.sample_rate, 0, "NONE", ""))
                try:
                    for pcm in pieces:
                        audio.writeframesraw(pcm)
                        frames += len(pcm) // 2
                except VoiceDurationExceeded:
                    if limited_path is None:
                        raise
                    path, limited = limited_path(), True
            if self.generated:
                add_wav_metadata(scratch)
            size = scratch.stat().st_size
            os.replace(scratch, path)
        finally:
            scratch.unlink(missing_ok=True)
        return Clip(path, frames, size, duration_limited=limited)


@dataclass
class VoiceJob:
    text: str
    settings: VoiceSettings
    id: str = field(default_factory=lambda: uuid4().hex)
    submitted: float = field(default_factory=monotonic)
    state: str = "queued"
    started: float | None = None
    finished: float | None = None
    first_audio: float | None = None
    start_buffer_s: float | None = None
    buffer_target_s: float | None = None
    buffer_rtf: float | None = None
    buffered_s: float = 0.0
    generation_s: float = 0.0
    rtf: float | None = None
    underruns: int = 0
    cached: bool = False
    quality_warnings: tuple[str, ...] = ()
    clips: list[Clip | PcmBlock] = field(default_factory=list)
    result: Clip | None = None
    error: VoiceError | None = None
    stop: Event = field(default_factory=Event, repr=False)
    profile_app: str | None = None
    revoked: bool = False
    output_folder: TemporaryDirectory | None = field(default=None, repr=False)
    stream_cut_at: float | None = None
    duration_retries: int = 0
    wav_truncated: bool = False
    retry_duration_limit: bool = True
    lip_sync: bool = False
    visemes: list[dict] = field(default_factory=list)
    lip_sync_error: str | None = None


class ResidentVoice:
    def __init__(
        self, cache_dir: Path, *, factory: Callable[[], VoiceEngine] | None = None,
        engine_id: str = "", cache_revision: str = "1", sample_rate: int = 8_000, queue_limit: int = 8,
        prewarm: bool = False, preload: tuple[tuple[str, str], ...] = (),
        voices: tuple[str, ...] | None = None, startup_error: VoiceError | None = None,
        warmup: str | None = None, check_takes: bool = False, cache_transcriber: CacheTranscriber | None = None,
    ):
        if queue_limit < 1:
            raise ValueError("voice queue limit must be positive")
        namespace = f"{engine_id}/{cache_revision}/{SYNTHESIS_PROFILE}/duration-2"
        if check_takes:
            namespace += "/" + QUALITY_REVISION
        self._check_takes = check_takes
        self._cache_transcriber = cache_transcriber
        self.cache = PhraseCache(cache_dir.resolve(), namespace, sample_rate)
        self.sample_rate = sample_rate
        self.engine_id = engine_id
        self.queue_limit = queue_limit
        self.prewarm = prewarm
        self.preload = preload
        self.warmup = warmup
        self.voices = voices
        self._startup_error = startup_error
        self._factory = factory
        self._condition = Condition()
        self._power_lock = Lock()
        self._stop = Event()
        self._thread: Thread | None = None
        self._closing = False
        self._closed = False
        self._engine: VoiceEngine | None = None
        self._loading_engine: VoiceEngine | None = None
        self._last_process: dict | None = None
        self._paused = False
        self._loading = False
        self._starting = bool(factory and (prewarm or preload))
        self._restart_pending = False
        self._active: VoiceJob | None = None
        self._queue: deque[VoiceJob] = deque()
        self._jobs: dict[str, VoiceJob] = {}
        self._conversations: dict[str, list[str] | None] = {}
        self._conversation_path: Path | None = None
        self._conversation_storage_failed = False
        self._revoked_profiles: set[str] = set()
        self._error: VoiceError | None = None
        self._load_error: VoiceError | None = None
        self._load_ms: float | None = None
        self._rtf: float | None = None

    def load_conversations(self, path: Path) -> None:
        with self._condition:
            self._conversation_path = path
            try:
                self._conversations = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(self._conversations, dict) or any(
                    choice is not None and (not isinstance(choice, list) or len(choice) != 2)
                    for choice in self._conversations.values()
                ):
                    raise ValueError("Expected conversation bindings")
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                self._conversations = {}
                self._conversation_storage_failed = True
                LOG.exception("Could not read conversation voice choices")

    def _save_conversations(self, bindings: dict[str, list[str] | None]) -> None:
        if self._conversation_path is not None:
            write_json_atomic(self._conversation_path, bindings)
        self._conversations = bindings

    @classmethod
    def from_env(cls, data_dir: Path, *, hub_client: HubClient = NO_HUB,
                 cache_transcriber: CacheTranscriber | None = None) -> ResidentVoice:
        engine = setting("TTS_ENGINE", DEFAULT_ENGINE).strip().lower()
        fallback = data_dir / "voice-cache"
        if engine == "off":
            return cls(fallback)
        try:
            folder = Path(setting("TTS_CACHE_DIR") or fallback)
            return cls._configured(engine, folder, hub_client, cache_transcriber, data_dir)
        except (OSError, ValueError, OverflowError) as exc:
            if isinstance(exc, FileNotFoundError) or not setting("TTS_ENGINE"):      # nobody chose a voice yet: nothing is broken
                LOG.info("No reading voice is installed yet: %s", exc)
            else:
                LOG.exception("Voice engine configuration failed")
            error = VoiceError("voice_config_invalid", cause=failure_cause(exc), error=exc)
            return cls(fallback, engine_id=engine, startup_error=error)

    @classmethod
    def _configured(cls, engine: str, folder: Path, hub_client: HubClient,
                    cache_transcriber: CacheTranscriber | None, data_dir: Path) -> ResidentVoice:
        prewarm = setting("TTS_PREWARM", "1" if engine == DEFAULT_ENGINE else "0")
        if prewarm not in ("0", "1"):
            raise ValueError("BOLTAGON_TTS_PREWARM must be 0 or 1")
        common = {
            "queue_limit": int(setting("TTS_QUEUE_LIMIT", "8")),
            "prewarm": prewarm == "1",
            "preload": PRELOAD if setting("TTS_PRELOAD") == "1" else (),
        }
        if engine == ToneVoiceEngine.engine_id:
            rtf = float(setting("TTS_DOUBLE_RTF", "0"))
            delay = float(setting("TTS_DOUBLE_DELAY_S", "0"))
            if not (0 <= rtf <= 20 and 0 <= delay <= 60):
                raise ValueError("Invalid tone-double timing settings")
            silence = setting("TTS_DOUBLE_SILENCE") == "1"
            return cls(
                folder, factory=lambda: ToneVoiceEngine(rtf=rtf, delay_s=delay, silence=silence),
                engine_id=engine, cache_revision="1-silence" if silence else "1-tone",
                sample_rate=ToneVoiceEngine.sample_rate, **common,
            )
        if engine == "kokoro":
            from .kokoro_voice import KokoroVoice, model_files

            model, bank, revision = model_files(setting("KOKORO_DIR") or str(data_dir.resolve() / "models" / "kokoro"))
            return cls(
                folder, factory=lambda: KokoroVoice(model, bank), engine_id=engine,
                cache_revision=revision, sample_rate=KokoroVoice.sample_rate,
                voices=KokoroVoice.voices, **common,
            )
        if engine == "voxcpm2":
            from .vox_voice import GPU_INDEX, VoxConfig as Config, VoxVoiceEngine as Backend

            warmup = PRELOAD[0][0] if common["prewarm"] else None
        elif engine == DEFAULT_ENGINE:
            from .qwen_voice import QwenConfig as Config, QwenVoiceEngine as Backend, WARM_TEXT

            warmup = WARM_TEXT
        else:
            raise ValueError("BOLTAGON_TTS_ENGINE must be off, tone-double, kokoro, voxcpm2 or qwen3-tts")
        if not hub_client.available:
            return cls(folder, engine_id=Backend.engine_id, sample_rate=Backend.sample_rate,
                       startup_error=VoiceError("no_hub"), **common)
        try:
            config = Config.from_env()
        except RuntimeError as exc:
            # Resolving the configured voice GPU can fail before the worker exists.
            raise ValueError(str(exc)) from exc
        python = Path(setting("TTS_PYTHON") or sys.executable)
        if not python.is_absolute():
            raise ValueError("BOLTAGON_TTS_PYTHON must be an absolute interpreter path")
        load_timeout = configured_timeout("TTS_WORKER_LOAD_TIMEOUT_S", 240)
        call_timeout = configured_timeout("TTS_WORKER_CALL_TIMEOUT_S", 120)
        gpu = GPU_INDEX if engine == "voxcpm2" else config.gpu
        return cls(
            folder, factory=lambda: ProcessVoiceEngine(
                python, engine_id=Backend.engine_id, sample_rate=Backend.sample_rate, config=config,
                gpu=gpu, hub_client=hub_client, load_timeout=load_timeout, call_timeout=call_timeout,
            ), engine_id=Backend.engine_id,
            sample_rate=Backend.sample_rate, cache_revision=config.cache_revision(),
            voices=("default",), warmup=warmup, check_takes=True, cache_transcriber=cache_transcriber, **common,
        )

    def _start_locked(self) -> None:
        if self._thread is None:
            worker = Thread(target=self._work, name="resident-voice", daemon=False)
            worker.start()
            self._thread = worker

    def start(self) -> None:
        with self._condition:
            if self._starting and not self._closing:
                self._start_locked()

    def _speech_text(self, text: str, settings: VoiceSettings, dictionary: Mapping[str, str] | None = None) -> str:
        body = normalize_text(text)
        if body:
            try:
                body = normalize_text(prepare_for_synthesis(body, language=settings.lang, dictionary=dictionary))
            except InvalidSpeechMarkup as exc:
                raise VoiceError("invalid_speech_markup", 422) from exc
            except (KeyError, OSError, TypeError, ValueError) as exc:
                LOG.exception("Voice text normalization failed")
                raise VoiceError("voice_normalization_failed", cause="speech_rules_unavailable", error=exc) from exc
        if not body:
            raise VoiceError("invalid_voice_text", 422)
        return body

    def submit(
        self, text: str, settings: VoiceSettings, engine_id: str | None = None,
        *, conversation_id: str | None = None, profile_app: str | None = None,
        dictionary: Mapping[str, str] | None = None, retry_duration_limit: bool = True,
        lip_sync: bool = False,
    ) -> VoiceJob:
        with self._condition:
            if self._closing or self._closed:
                raise VoiceError("voice_stopping")
            if self._paused:
                raise VoiceError("voice_paused")
            if self._startup_error is not None:
                raise self._startup_error
            if not self._factory:
                raise VoiceError("voice_disabled")
            if engine_id and engine_id != self.engine_id:
                raise VoiceError("voice_engine_unavailable")
            if settings.demo_description is not None:
                if self.engine_id != "voxcpm2":
                    raise VoiceError("voice_demo_unavailable", 422)
                if (settings.voice != "default" or settings.reference is not None or settings.style is not None
                        or conversation_id is not None or dictionary):
                    raise VoiceError("invalid_voice_demo", 422)
            if settings.style is not None and self.engine_id not in (DEFAULT_ENGINE, "voxcpm2"):
                raise VoiceError("voice_style_unavailable", 422)
            if settings.reference is not None:
                if settings.reference.profile_id in self._revoked_profiles:
                    raise VoiceError("voice_unknown", 422)
                if not conversation_id or not profile_app or self.engine_id not in (DEFAULT_ENGINE, ToneVoiceEngine.engine_id):
                    raise VoiceError("voice_engine_unavailable", 409)
            elif self.voices is not None and settings.voice not in self.voices:
                raise VoiceError("voice_unknown", 422)
            choice = [settings.voice, self.engine_id]
            conversation = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest() if conversation_id else None
            if conversation is not None:
                settings = replace(settings, seed=int(conversation[:16], 16) & ((1 << 63) - 1))
                if self._conversation_storage_failed:
                    raise VoiceError("voice_conversation_storage")
                if self._conversations.get(conversation, choice) != choice:
                    raise VoiceError("voice_conversation_mismatch", 409)
            if len(self._queue) >= self.queue_limit:
                raise VoiceError("voice_queue_full", 429)
            body = self._speech_text(text, settings, dictionary)
            if settings.demo_description is not None and (len(body) > 600 or next(pause_spans(body), None) is not None):
                raise VoiceError("invalid_voice_demo", 422)
            completed = [key for key, job in self._jobs.items() if job.state in TERMINAL]
            for key in completed[:-63]:
                del self._jobs[key]
            if conversation is not None and conversation not in self._conversations:
                try:
                    self._save_conversations({**self._conversations, conversation: choice})
                except OSError as exc:
                    raise VoiceError("voice_conversation_storage", error=exc) from exc
            self._start_locked()
            job = VoiceJob(body, settings, profile_app=profile_app, retry_duration_limit=retry_duration_limit,
                           lip_sync=lip_sync)
            self._jobs[job.id] = job
            self._queue.append(job)
            self._condition.notify_all()
            return job

    def purge_profile(self, profile_id: str, *, wait_s: float = 8) -> bool:
        def matches(job: VoiceJob | None) -> bool:
            return bool(job and job.settings.reference and job.settings.reference.profile_id == profile_id)

        with self._condition:
            self._revoked_profiles.add(profile_id)
            for job in list(self._jobs.values()):
                if not matches(job):
                    continue
                job.revoked = True
                job.stop.set()
                if job.state == "queued":
                    self._queue.remove(job)
                    self._finish_locked(job, "cancelled", VoiceError("voice_cancelled", 409))
            if not self._condition.wait_for(lambda: not matches(self._active), wait_s):
                return False
            closed = {key: None for key, binding in self._conversations.items()
                      if binding is not None and binding[0] == "profile:" + profile_id}
            if closed:
                self._save_conversations({**self._conversations, **closed})
            for key, job in list(self._jobs.items()):
                if matches(job):
                    job.settings = VoiceSettings(job.settings.voice, job.settings.lang, job.settings.speed)
                    job.clips.clear()
                    job.result = None
                    job.text = ""
                    del self._jobs[key]
            return True

    def read_profile_pcm(self, job: VoiceJob, clip: Clip | PcmBlock, offset: int, frames: int) -> bytes:
        with self._condition:
            return b"" if self._is_revoked(job) else clip.pcm(offset, frames)

    def read_profile_wav(self, job: VoiceJob) -> bytes:
        with self._condition:
            if self._is_revoked(job):
                raise VoiceError("voice_job_missing", 404)
            if job.error is not None:
                raise job.error
            if job.state != "succeeded" or job.result is None:
                raise VoiceError("voice_audio_pending", 409)
            try:
                wav = job.result.path.read_bytes()
                receipt = detect_wav(wav)
            except (OSError, ValueError) as exc:
                raise VoiceError("voice_provenance_failed") from exc
            if not receipt["detected"] or not receipt["metadata"]:
                raise VoiceError("voice_provenance_failed")
            return wav

    def _find_locked(self, job_id: str) -> VoiceJob:
        try:
            return self._jobs[job_id]
        except KeyError:
            raise VoiceError("voice_job_missing", 404) from None

    def cancel(self, job_id: str) -> dict:
        with self._condition:
            job = self._find_locked(job_id)
            if job.state == "queued":
                self._queue.remove(job)
                self._finish_locked(job, "cancelled", VoiceError("voice_cancelled", 409))
            elif job.state == "running":
                job.stop.set()
                self._condition.notify_all()
            elif job.state != "cancelled":
                raise VoiceError("voice_not_pending", 409)
            return self._view_locked(job)

    def request_close(self, *, drain: bool = False) -> None:
        with self._condition:
            self._closing = True
            if not drain:
                self._stop.set()
                self._cancel_all_locked()
            self._condition.notify_all()
            if self._thread is None:
                self._closed = True

    def _cancel_all_locked(self) -> None:
        if self._active is not None:
            self._active.stop.set()
        while self._queue:
            self._finish_locked(self._queue.popleft(), "cancelled", VoiceError("voice_cancelled", 409))

    def power(self, *, paused: bool) -> dict:
        """Release only voice. Resuming follows the configured cold/warm policy."""
        with self._power_lock, self._condition:
            if self._closing or self._closed:
                raise VoiceError("voice_stopping")
            if not self._factory:
                raise self._startup_error or VoiceError("voice_disabled")
            changed = self._paused != paused
            if changed and not paused:
                self._await_release_locked()
                if self._closing:
                    raise VoiceError("voice_stopping")
            self._paused = paused
            if paused:
                self._stop.set()
                self._cancel_all_locked()
                if self._thread is None:
                    self._starting = False
                self._condition.notify_all()
                self._await_release_locked()
                if self._last_process and self._last_process.get("pid") is not None:
                    raise VoiceError("voice_worker_unavailable", cause="worker_exit_timeout")
            elif changed:
                self._stop.clear()
                self._error = self._load_error = None
                self._starting = bool(self.prewarm or self.preload)
                if self._starting:
                    self._start_locked()
                self._condition.notify_all()
            result = self.health()
            if changed:
                result["undo"] = {"paused": not paused}
            return result

    def _await_release_locked(self) -> None:
        if not self._condition.wait_for(
            lambda: not (self._engine or self._loading or self._active or self._starting), timeout=15,
        ):
            raise VoiceError("voice_worker_unavailable", cause="worker_stop_timeout")

    def close(self, *, drain: bool = False) -> None:
        self.request_close(drain=drain)
        if self._thread is not None:
            self._thread.join()
        with self._condition:
            folders = [job.output_folder for job in self._jobs.values() if job.output_folder is not None]
        for folder in folders:
            folder.cleanup()

    def _finish_locked(self, job: VoiceJob, state: str, error: VoiceError | None = None) -> None:
        job.state = state
        job.error = error
        job.finished = monotonic()
        self._condition.notify_all()

    def _load(self, stop: Event | None = None) -> VoiceEngine:
        stop = self._stop if stop is None else stop
        if self._engine is not None:
            if not isinstance(self._engine, ProcessVoiceEngine) or self._engine.process_status()["state"] == "ready":
                return self._engine
            if not self._discard_process(self._engine):
                raise VoiceError("voice_worker_unavailable", cause="worker_exit_timeout")
        if self._load_error is not None and self._load_error.code not in ("voice_lease_unavailable", "voice_worker_unavailable"):
            raise self._load_error
        if stop.is_set():
            raise VoiceStopped()
        warm_settings = VoiceSettings("default", "es-ES", 1.0)
        warmup = self._speech_text(self.warmup, warm_settings) if self.warmup is not None else None
        start = monotonic()
        with self._condition:
            self._loading = True
        engine = None
        try:
            assert self._factory is not None
            engine = self._factory()
            with self._condition:
                self._loading_engine = engine
            # A model load belongs to the resident, not the job that first needs it.
            load_stop = self._stop
            engine.load(load_stop)
            if warmup is not None:
                # Prepare native inference without updating playback RTF or the phrase cache.
                for attempt in range(2):
                    try:
                        synthesize_pcm(engine, warmup, warm_settings, load_stop)
                        break
                    except VoiceDurationExceeded:
                        if attempt:
                            LOG.warning("Voice warmup reached its audio duration limit twice")
        except Exception as exc:
            if not self._release(engine):
                with self._condition:
                    self._engine = engine
            if isinstance(exc, VoiceStopped):
                raise
            if isinstance(exc, VoiceHubUnavailable):
                error = VoiceError("no_hub")
                with self._condition:
                    self._load_error = error
                raise error from exc
            if isinstance(exc, VoiceLeaseUnavailable):
                LOG.info("Voice engine admission unavailable: %s", exc)
                code = "voice_lease_unavailable"
            elif isinstance(exc, VoiceWorkerUnavailable):
                LOG.info("Voice child unavailable during startup: %s", exc)
                code = "voice_worker_unavailable"
            else:
                LOG.exception("Voice engine load failed")
                code = "voice_load_failed"
            error = VoiceError(code, cause=failure_cause(exc), error=exc)
            with self._condition:
                self._load_error = error
            raise error from exc
        else:
            with self._condition:
                self._engine = engine
                self._load_error = None
            return engine
        finally:
            with self._condition:
                self._load_ms = (monotonic() - start) * 1000
                self._loading = False
                self._loading_engine = None
                self._condition.notify_all()

    def _release(self, engine: VoiceEngine | None) -> bool:
        if engine is not None:
            try:
                engine.close()
            except Exception:
                LOG.exception("Voice engine close failed")
            if isinstance(engine, ProcessVoiceEngine):
                with self._condition:
                    self._last_process = engine.process_status()
                    return self._last_process["pid"] is None
        return True

    def _discard_process(self, engine: ProcessVoiceEngine) -> bool:
        if not self._release(engine):
            return False
        with self._condition:
            self._engine = None
            self._condition.notify_all()
        return True

    def _recover_cancelled_process(self, engine: VoiceEngine) -> None:
        if (isinstance(engine, ProcessVoiceEngine) and engine.process_status()["state"] == "stopped"
                and self._discard_process(engine)):
            with self._condition:
                if not (self._paused or self._closing):
                    self._restart_pending = self._starting = True
                    self._condition.notify_all()

    def _take(self, text: str, settings: VoiceSettings, stop: Event, cache: PhraseCache,
              path: Path, publish: Callable[[PcmBlock], None] | None, *, stream: bool,
              limited_path: Callable[[], Path] | None, attempts: int = 1) -> tuple[Clip, str | None]:
        for attempt in range(attempts):
            selected = settings if attempt == 0 else replace(settings, seed=(settings.seed or 0) ^ 1)
            engine = self._load(stop)
            if stop.is_set():
                raise VoiceStopped()
            leveler = LiveLeveler() if self._check_takes else None
            issue = None
            publisher = publish if leveler is not None or isinstance(engine, ProcessVoiceEngine) else None

            def pieces() -> Iterator[bytes]:
                nonlocal issue
                produced = False
                try:
                    if stream and isinstance(engine, ProcessVoiceEngine):
                        packets = engine.stream_pcm(text, selected, stop)
                        context = closing(packets)
                    else:
                        packet = (engine.synthesize(text, selected, stop) if leveler is not None else
                                  synthesize_pcm(engine, text, selected, stop))
                        context = nullcontext(iter((packet,)))
                    with context as blocks:
                        for packet in blocks:
                            if stop.is_set():
                                raise VoiceStopped()
                            pcm = leveler.apply(packet) if leveler is not None else packet
                            produced = True
                            yield pcm
                except VoiceDurationExceeded:
                    raise
                except VoiceStopped:
                    self._recover_cancelled_process(engine)
                    raise
                except VoiceStyleUnavailable as exc:
                    raise VoiceError("voice_style_unavailable", 422) from exc
                except VoiceWorkerUnavailable as exc:
                    cause = failure_cause(exc)
                    if cause == "VoiceStyleUnavailable":
                        raise VoiceError("voice_style_unavailable", 422) from exc
                    if isinstance(engine, ProcessVoiceEngine):
                        self._discard_process(engine)
                    if leveler is None or cause not in {"VoiceInvalidAudio", "invalid_worker_audio"}:
                        raise VoiceError("voice_worker_unavailable", cause=cause, error=exc) from exc
                    issue = "invalid_audio"
                except (VoiceInvalidAudio, TakeRejected) as exc:
                    if leveler is None:
                        raise VoiceError("voice_synthesis_failed") from exc
                    issue = str(exc) if isinstance(exc, TakeRejected) else "invalid_audio"
                except Exception as exc:
                    LOG.exception("Voice synthesis failed")
                    raise VoiceError("voice_synthesis_failed") from exc
                if stop.is_set():
                    raise VoiceStopped()
                if not produced:
                    if leveler is None:
                        raise VoiceError("voice_synthesis_failed")
                    raise TakeRejected(issue or "empty_audio")

            try:
                with closing(pieces()) as blocks:
                    clip = cache.write(path, self._output_blocks(blocks, cache.generated, publisher),
                                       limited_path=limited_path)
            except TakeRejected as exc:
                LOG.info("Synthesis take %d has no usable PCM: %s", attempt + 1, exc)
                if attempt + 1 == attempts:
                    raise VoiceError("voice_quality_failed", cause=str(exc)) from exc
            else:
                if cache.generated and leveler is not None and leveler.gain is None and issue is None:
                    issue = "silence"
                return clip, issue or ("clipping" if leveler is not None and leveler.clipped else None)
        raise AssertionError("Synthesis must return or raise")

    def _output_blocks(self, raw: Iterator[bytes], generated: bool,
                       publish: Callable[[PcmBlock], None] | None) -> Iterator[bytes]:
        frames = 0
        for pcm in raw:
            if generated:
                pcm = mark_pcm(pcm, frames, sample_rate=self.sample_rate)
            if publish is not None:
                publish(PcmBlock(pcm))
            frames += len(pcm) // 2
            yield pcm
        marker_frames = period_frames(self.sample_rate)
        if generated and 0 < frames < marker_frames:
            pcm = mark_pcm(bytes((marker_frames - frames) * 2), frames, sample_rate=self.sample_rate)
            if publish is not None:
                publish(PcmBlock(pcm))
            yield pcm

    def _job_cache(self, job: VoiceJob, cache: PhraseCache) -> PhraseCache:
        if job.output_folder is None:
            cache.folder.mkdir(parents=True, exist_ok=True)
            job.output_folder = TemporaryDirectory(prefix=".job-", dir=cache.folder, ignore_cleanup_errors=True)
        return PhraseCache(Path(job.output_folder.name), cache.namespace, cache.sample_rate, generated=cache.generated)

    def _render(self, text: str, settings: VoiceSettings, path: Path, *, stop: Event | None = None,
                publish: Callable[[PcmBlock], None] | None = None, cache: PhraseCache | None = None,
                job: VoiceJob | None = None) -> tuple[Clip, Clip, float, str | None]:
        cache = self.cache if cache is None else cache
        stop = self._stop if stop is None else stop
        if stop.is_set():
            raise VoiceStopped()
        hit = cache.lookup(path)
        if hit is not None:
            return hit, hit, 0.0, None

        start = monotonic()
        first_published = len(job.clips) if job is not None else 0
        if self._check_takes:
            assert job is not None
            staging = self._job_cache(job, cache)
            destination = staging.folder / f"{uuid4().hex}.wav"
            live, issue = self._take(text, settings, stop, staging, destination, publish, stream=True,
                                     limited_path=lambda: destination, attempts=2)
        else:
            def live_path() -> Path:
                return self._job_cache(job, cache).folder / f"live-{job.duration_retries}.wav"

            live, issue = self._take(text, settings, stop, cache, path, publish, stream=job is not None,
                                     limited_path=live_path if job is not None else None)

        clip = live
        if job is not None and live.duration_limited:
            if job.lip_sync:
                # The bounded prefix is all the stream will receive, even if the WAV is retried.
                self._publish(job, live, speech=text)
            self._seal_blocks(job, first_published, live)
            with self._condition:
                if not job.retry_duration_limit:
                    job.wav_truncated = True
                if job.stream_cut_at is None:
                    job.stream_cut_at = monotonic()
                    self._condition.notify_all()
            if not job.retry_duration_limit:
                return live, live, monotonic() - start, issue
            staging = self._job_cache(job, cache)
            retry_path = staging.folder / f"retry-{job.duration_retries}.wav"
            # A duration retry differs from both the first take and the invalid-PCM retry.
            retry_settings = replace(settings, seed=(settings.seed or 0) ^ 2) if self._check_takes else settings
            try:
                clip, issue = self._take(text, retry_settings, stop, staging, retry_path, None, stream=True,
                                         limited_path=lambda: retry_path)
            except VoiceError as exc:
                if exc.code != "voice_quality_failed":
                    raise
                # Keep the bounded first take available if the retry produced no usable PCM.
                issue = "invalid_duration_retry"
            if stop.is_set():
                raise VoiceStopped()
            with self._condition:
                job.duration_retries += 1
                job.wav_truncated |= clip.duration_limited
            if not clip.duration_limited:
                eligible = clip.frames * settings.speed <= CACHE_RETRY_FRACTION * decode_frame_budget(text, self.sample_rate)
                if eligible and not self._check_takes:
                    os.replace(clip.path, path)
                    clip = replace(clip, path=path)
                elif not eligible and self._check_takes:
                    issue = issue or "near_duration_limit"

        elapsed = monotonic() - start
        if not live.duration_limited:
            with self._condition:
                sample_rtf = elapsed * self.sample_rate / clip.frames
                self._rtf = max(sample_rtf, (self._rtf or 0) * 0.9)
        return live, clip, elapsed, issue

    def _publish(self, job: VoiceJob, clip: Clip | PcmBlock, *, remaining_chars: int = 0,
                 max_next_chars: int = 0, speech: str = "") -> None:
        if job.lip_sync and job.stream_cut_at is None and not job.lip_sync_error and not (job.cached and job.visemes):
            try:
                from .visemes import align
                offset = round(job.buffered_s * self.sample_rate)
                cues = align(speech, job.settings.lang, clip.pcm(), self.sample_rate, offset)
                if job.visemes and cues and job.visemes[-1]["shape"] == cues[0]["shape"]:
                    cues = cues[1:]
                job.visemes.extend(cues)
            except Exception:
                # Alignment is optional. Do not log the phonemizer's input or drop any audio.
                job.lip_sync_error = "alignment_unavailable"
        now = monotonic()
        duration = clip.frames / self.sample_rate
        with self._condition:
            if job.stream_cut_at is not None:
                return
            if job.first_audio is not None and now - job.first_audio > job.buffered_s:
                job.underruns += 1
            job.buffered_s += duration
            job.clips.append(clip)
            if job.first_audio is None:
                job.first_audio = now
                job.start_buffer_s = duration
                rtf = 1.0 if job.cached else max(1.0, self._rtf or 0.0)
                job.buffer_rtf = rtf
                job.buffer_target_s = 0.0
                if remaining_chars:
                    seconds_per_char = duration / max(1, len(job.text) - remaining_chars)
                    remaining_s = remaining_chars * seconds_per_char
                    next_s = min(max_next_chars, remaining_chars) * seconds_per_char
                    # Advisory only. Transport exposes this packet immediately.
                    job.buffer_target_s = (rtf - 1) * remaining_s + rtf * next_s + BUFFER_MARGIN_S
            self._condition.notify_all()

    def _seal_blocks(self, job: VoiceJob, first: int, clip: Clip) -> None:
        # Preserve stream indices while moving completed PCM out of memory.
        with self._condition:
            offset = 0
            for index in range(first, len(job.clips)):
                frames = job.clips[index].frames
                job.clips[index] = Clip(clip.path, frames, clip.size, offset)
                offset += frames

    def _check_cache(self, job: VoiceJob, cache: PhraseCache,
                     speech: list[tuple[str, Clip, str | None]]) -> bool:
        issues: dict[str, None] = {}
        left_tail = b""
        join_frames = round(self.sample_rate * MAX_SILENCE_S) + 1
        for text, clip, issue in speech:
            if job.stop.is_set():
                raise VoiceStopped()
            if left_tail:
                try:
                    check_join(left_tail, clip.pcm(0, min(clip.frames, join_frames)), self.sample_rate)
                except TakeRejected as exc:
                    issues[str(exc)] = None
            tail = clip.pcm(max(0, clip.frames - join_frames))
            left_tail = (left_tail + tail)[-2 * join_frames:]
            if clip.path.parent == cache.folder:
                continue
            if issue:
                issues[issue] = None
                continue
            if clip.duration_limited:
                continue
            if clip.frames > self.sample_rate * MAX_TAKE_S:
                issues["audio_too_long"] = None
                continue
            pcm = clip.pcm()
            try:
                check_take(pcm, self.sample_rate)
            except TakeRejected as exc:
                issues[str(exc)] = None
                continue
            try:
                heard = self._cache_transcriber(pcm, self.sample_rate, job.settings.lang) if self._cache_transcriber else None
                if heard is None:
                    issues["transcription_unavailable"] = None
                    continue
                if not transcript_matches(text, heard, job.settings.lang):
                    issues["transcript_mismatch"] = None
                    continue
            except Exception:
                LOG.warning("Voice cache transcription failed", exc_info=True)
                issues["transcription_unavailable"] = None
                continue
            if job.stop.is_set():
                raise VoiceStopped()
            phrase = cache.path(text, job.settings)
            if cache.lookup(phrase) is None:
                cache.write(phrase, iter((pcm,)))
        with self._condition:
            job.quality_warnings = tuple(issues)
        return not issues

    def _perform(self, job: VoiceJob) -> None:
        reference = job.settings.reference
        cache = self.cache if reference is None else PhraseCache(
            reference.cache_dir, self.cache.namespace + voice_revision(reference), self.sample_rate, generated=True,
        )
        path = cache.path(job.text, job.settings)
        hit = cache.lookup(path)
        if hit is not None:
            with self._condition:
                job.cached = True
                if job.lip_sync:
                    # Preserve clause boundaries on replay, without changing the shared WAV cache.
                    previous = next((other for other in reversed(self._jobs.values())
                                     if other.result == hit and other.state == "succeeded" and other.visemes
                                     and not other.lip_sync_error and other.stream_cut_at is None), None)
                    if previous is not None:
                        job.visemes = previous.visemes.copy()
                job.result = hit
            self._publish(job, hit, remaining_chars=0, max_next_chars=0, speech=job.text)
            return

        limit = SLOW_CHARS if (self._rtf or 0.0) > 1 else NORMAL_CHARS
        remaining = job.text
        chunks = (deque([(remaining, len(remaining))]) if job.settings.demo_description is not None
                  else split_text(remaining, limit))
        max_chunk_chars = max((len(text) for text, _ in chunks if isinstance(text, str)), default=0)
        clip = None
        pause_frames = 0
        mark_pauses = cache.generated and not max_chunk_chars
        marker_frames = period_frames(self.sample_rate)
        speech: list[tuple[str, Clip, str | None]] = []
        final_clips: list[Clip | PcmBlock] = []
        while chunks:
            if job.stop.is_set():
                raise VoiceStopped()
            text, consumed = chunks.popleft()
            remaining = remaining[consumed:]
            if isinstance(text, int):
                frames = max(1, round(self.sample_rate * text / 1000))
                silence = bytes(frames * 2)
                if mark_pauses:
                    silence = mark_pcm(silence, pause_frames, sample_rate=self.sample_rate)
                    pause_frames += frames
                pause = PcmBlock(silence)
                self._publish(job, pause, remaining_chars=len(remaining), max_next_chars=max_chunk_chars)
                final_clips.append(pause)
                clip = None
                continue
            first = len(job.clips)
            live, clip, elapsed, issue = self._render(
                text, job.settings, cache.path(text, job.settings), stop=job.stop, cache=cache,
                publish=None if job.lip_sync else partial(
                    self._publish, job, remaining_chars=len(remaining), max_next_chars=max_chunk_chars),
                job=job,
            )
            final_clips.append(clip)
            with self._condition:
                job.generation_s += elapsed
                if elapsed and not live.duration_limited:
                    job.rtf = max(job.rtf or 0.0, elapsed * self.sample_rate / clip.frames)
            if live.duration_limited and not job.retry_duration_limit:
                break
            if chunks and limit == NORMAL_CHARS and (self._rtf or 0.0) > 1:
                limit = SLOW_CHARS
                chunks = split_text(remaining, limit)
                max_chunk_chars = max((len(text) for text, _ in chunks if isinstance(text, str)), default=0)
            if len(job.clips) == first:
                self._publish(job, live, remaining_chars=len(remaining), max_next_chars=max_chunk_chars, speech=text)
            elif not live.duration_limited:
                self._seal_blocks(job, first, live)
            if self._check_takes:
                speech.append((text, clip, issue))
        if mark_pauses and pause_frames < marker_frames:
            # A pause-only job still needs a complete detectable period.
            remaining = bytes((marker_frames - pause_frames) * 2)
            padding = PcmBlock(mark_pcm(remaining, pause_frames, sample_rate=self.sample_rate))
            self._publish(job, padding)
            final_clips.append(padding)
        # A cut live job finalizes the emitted prefix without cache verification.
        live_cut = job.stream_cut_at is not None and not job.retry_duration_limit
        clean = not live_cut and (not self._check_takes or self._check_cache(job, cache, speech))
        if job.stream_cut_at is not None or not clean:
            cache = self._job_cache(job, cache)
            path = cache.folder / "audio.wav"
        if job.stop.is_set():
            raise VoiceStopped()
        result = (clip if clip is not None and clip.path == path else
                  cache.lookup(path) or cache.write(path, (part.pcm() for part in final_clips)))
        with self._condition:
            job.result = result

    def _prepare(self) -> None:
        with self._condition:
            restarting, self._restart_pending = self._restart_pending, False
        try:
            if self.prewarm or restarting:
                self._load()
            for text, lang in (() if restarting else self.preload):
                if self._stop.is_set():
                    raise VoiceStopped()
                settings = VoiceSettings("default", lang, 1.0)
                body = self._speech_text(text, settings)
                try:
                    if self._check_takes:
                        self._perform(VoiceJob(body, settings, stop=self._stop))
                    else:
                        self._render(body, settings, self.cache.path(body, settings))
                except VoiceDurationExceeded:
                    LOG.warning("Voice preload reached its audio duration limit")
                except VoiceError as exc:
                    if exc.code != "voice_quality_failed":
                        raise
                    LOG.info("Voice preload skipped after two rejected takes")
        except VoiceStopped:
            pass
        except VoiceError as exc:
            with self._condition:
                self._error = exc
        except Exception:
            LOG.exception("Voice preload failed")
            with self._condition:
                self._error = VoiceError("voice_cache_failed")
        finally:
            with self._condition:
                self._starting = False
                self._condition.notify_all()

    def _work(self) -> None:
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._starting or self._queue or self._closing
                                             or (self._paused and self._engine is not None))
                    if self._closing and not self._queue:
                        break
                    releasing = self._engine if self._paused else None
                    preparing = self._starting and not self._paused
                    job = None
                    if self._paused:
                        self._starting = False
                        self._restart_pending = False
                        self._condition.notify_all()
                    elif not preparing:
                        job = self._queue.popleft()
                        self._active = job
                        self._error = None
                        job.started = monotonic()
                        job.state = "running"
                if releasing is not None:
                    if isinstance(releasing, ProcessVoiceEngine):
                        self._discard_process(releasing)
                    else:
                        self._release(releasing)
                        with self._condition:
                            self._engine = None
                            self._condition.notify_all()
                if preparing:
                    self._prepare()
                if job is None:
                    continue
                state, error = "succeeded", None
                try:
                    self._perform(job)
                except VoiceStopped:
                    state, error = "cancelled", VoiceError("voice_cancelled", 409)
                except VoiceError as exc:
                    state, error = "error", exc
                except (OSError, wave.Error, EOFError):
                    LOG.exception("Voice cache failed")
                    state, error = "error", VoiceError("voice_cache_failed")
                except Exception:
                    LOG.exception("Voice job failed")
                    state, error = "error", VoiceError("voice_internal_error")
                finally:
                    with self._condition:
                        self._active = None
                        if state != "succeeded":
                            # A failed clause may have streamed a prefix without a complete WAV.
                            job.clips[:] = [part for part in job.clips if isinstance(part, Clip)]
                        if job.stop.is_set():
                            state, error = "cancelled", VoiceError("voice_cancelled", 409)
                        if state == "error":
                            self._error = error
                        self._finish_locked(job, state, error)
        finally:
            self._release(self._engine)
            with self._condition:
                self._engine = None
                self._starting = False
                self._closed = True
                self._condition.notify_all()

    def health(self) -> dict:
        with self._condition:
            error = self._startup_error or self._load_error or self._error
            engine = self._loading_engine or self._engine
            child = engine.process_status() if isinstance(engine, ProcessVoiceEngine) else self._last_process
            lost = isinstance(self._engine, ProcessVoiceEngine) and child["state"] != "ready"
            if self._closed:
                state = "closed"
            elif self._closing:
                state = "stopping"
            elif self._paused:
                state = "paused"
            elif error and error.code == "no_hub":
                state = "no_hub"
            elif self._startup_error is not None:
                state = "error"
            elif not self._factory:
                state = "disabled"
            elif self._starting or self._loading:
                state = "loading"
            elif self._active is not None:
                state = "busy"
            elif lost:
                state = "error"
                cause = "worker_lease_lost" if self._engine.lease_lost else "worker_exited"
                error = error or VoiceError("voice_worker_unavailable", cause=cause)
            elif error:
                state = "error"
            else:
                state = "ready" if self._engine is not None else "cold"
            slow = self._rtf is not None and self._rtf > 1
            return {
                "version": VERSION, "state": state, "engine_id": self.engine_id or None,
                "lip_sync": all(find_spec(name) is not None for name in ("phonemizer", "espeakng_loader")),
                "loaded": self._engine is not None and not lost, "load_ms": self._load_ms,
                "paused": self._paused, "power_available": bool(self._factory), "child": child,
                "rtf": self._rtf, "degraded": slow, "queue_length": len(self._queue),
                "queue_limit": self.queue_limit,
                "active_job_id": self._active.id if self._active else None,
                "active_ms": ((monotonic() - self._active.started) * 1000
                              if self._active and self._active.started is not None else None),
                "warnings": ([{
                    "code": "voice_slower_than_realtime",
                    "message": "Synthesis is slower than real time. The player can buffer more audio.",
                    "message_es": "La síntesis tarda más que el audio. El reproductor puede acumular más audio.",
                }] if slow else []),
                "error": error.wire() if error else None,
            }

    def _is_revoked(self, job: VoiceJob) -> bool:
        reference = job.settings.reference
        return job.revoked or (reference is not None and reference.profile_id in self._revoked_profiles)

    def _view_locked(self, job: VoiceJob) -> dict:
        revoked = self._is_revoked(job)
        state = "cancelled" if revoked else job.state
        error = VoiceError("voice_cancelled", 409) if revoked else job.error
        result = job.result if state == "succeeded" else None
        duration_guard = ({
            "code": "voice_duration_limited", "retries": job.duration_retries, "stream_truncated": True,
            "wav_truncated": job.wav_truncated, "wav_duration_s": result.frames / self.sample_rate,
        } if result is not None and job.stream_cut_at is not None else None)
        return {
            "version": VERSION, "job_id": job.id, "state": state,
            **({"demo": True} if job.settings.demo_description is not None else {}),
            "ok": state not in {"error", "cancelled"}, "engine_id": self.engine_id,
            "cached": job.cached, "rtf": job.rtf, "duration_s": job.buffered_s,
            **({"lip_sync": True, "sample_rate": self.sample_rate} if job.lip_sync else {}),
            **({"visemes": job.visemes} if job.lip_sync and result and job.stream_cut_at is None else {}),
            **({"lip_sync_error": job.lip_sync_error} if job.lip_sync_error else {}),
            **({"provenance": provenance()} if job.profile_app is not None else {}),
            **({"duration_guard": duration_guard} if duration_guard is not None else {}),
            **({"truncated": True, "reason": "duration_guard"} if result is not None and job.wav_truncated else {}),
            "quality_warnings": list(job.quality_warnings),
            "path": str(result.path) if result and job.profile_app is None else None,
            "bytes": result.size if result else None,
            "undo_token": job.id if job.state not in TERMINAL else None,
            "cancelling": job.state == "running" and job.stop.is_set(),
            "underruns": job.underruns, "start_buffer_ms": (
                job.start_buffer_s * 1000 if job.start_buffer_s is not None else None
            ),
            "buffer_target_ms": job.buffer_target_s * 1000 if job.buffer_target_s is not None else None,
            "buffer_rtf": job.buffer_rtf,
            "timings_ms": {
                "queue": (job.started - job.submitted) * 1000 if job.started is not None else None,
                "first_audio": (job.first_audio - job.submitted) * 1000 if job.first_audio is not None else None,
                "generation": job.generation_s * 1000,
                "total": (job.finished - job.submitted) * 1000 if job.finished is not None else None,
            },
            "error": error.wire() if error else None,
        }

    def view(self, job: VoiceJob, *, wait_s: float = 0) -> dict:
        with self._condition:
            if wait_s:
                self._condition.wait_for(lambda: job.state in TERMINAL, wait_s)
            return self._view_locked(job)

    def get(self, job_id: str) -> VoiceJob:
        with self._condition:
            return self._find_locked(job_id)

    def stream_item(self, job: VoiceJob, index: int) -> tuple[str, float | Clip | PcmBlock | dict] | None:
        with self._condition:
            if self._is_revoked(job) or job.state == "cancelled":
                return "end", self._view_locked(job)
            if job.start_buffer_s is not None and not job.stop.is_set():
                if index == -1:
                    return "start", job.start_buffer_s
                if index < len(job.clips):
                    return "audio", job.clips[index]
            if job.stream_cut_at is not None:
                view = self._view_locked(job)
                view.update(state="succeeded", ok=True, error=None, truncated=True, reason="duration_guard",
                            undo_token=None, cancelling=False)
                view["timings_ms"]["total"] = (job.stream_cut_at - job.submitted) * 1000
                return "end", view
            if job.state in TERMINAL:
                return "end", self._view_locked(job)
            return None
