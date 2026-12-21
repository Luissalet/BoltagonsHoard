"""Keep one CUDA speech model resident on a single inference worker."""

from __future__ import annotations

import io
import logging
import os
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock
from time import monotonic

from . import APP_ID
from .config import setting
from .hoard_link.lease import LeaseError, LeaseTimeout
from .hoard_link.media.stt import cuda_dll_dirs, whisper_vram_mb
from .hub_client import NO_HUB, HubClient
from .personalization import artifact

log = logging.getLogger(__name__)
GPU_INDEX = 1
DEFAULT_MODEL = "large-v3-turbo"
DEFAULT_FALLBACK_MODEL = "small"
SPANISH_DIGIT_BEAM_SIZE = 2
SPANISH_DIGIT_REPETITION_PENALTY = 1.043
SPANISH_DIGIT_LANGUAGE_CONFIDENCE = 0.9
_DLL_HANDLES = {}
_DLL_LOCK = Lock()
_REQUEST_TIMEOUTS = {"resident_timeout", "resident_queue_timeout"}
_GPU_HEALTH_MESSAGES = {
    "gpu_busy": (
        "The speech recognition GPU is busy or reserved.",
        "La GPU de transcripción está ocupada o reservada.",
    ),
    "gpu_memory_pressure": (
        "The speech recognition GPU has insufficient available memory.",
        "La GPU de transcripción no tiene suficiente memoria disponible.",
    ),
}


class ResidentUnavailable(Exception):
    def __init__(self, code: str, *, health_reason: str | None = None):
        super().__init__(code)
        self.health_reason = health_reason or code


@dataclass
class LiveSpeechPhases:
    prepare_ms: float | None = None
    encoder_ms: float | None = None
    decoder_ms: float | None = None


@dataclass
class ResidentAttempt:
    queued_at: float | None = None
    started_at: float | None = None
    model: str | None = None
    fallback_reason: str | None = None
    live_phases: LiveSpeechPhases | None = None
    words: list[dict] | None = None

    @property
    def queue_ms(self) -> float | None:
        if self.queued_at is None or self.started_at is None:
            return None
        return (self.started_at - self.queued_at) * 1000


def load_model(model: str, models_dir: Path, gpu: int):
    if gpu != GPU_INDEX:
        raise ValueError("The resident speech model requires GPU 1")
    with _DLL_LOCK:
        for folder in cuda_dll_dirs():
            if folder not in _DLL_HANDLES and hasattr(os, "add_dll_directory"):
                _DLL_HANDLES[folder] = os.add_dll_directory(folder)
    from .live_whisper import LiveWhisperModel

    return LiveWhisperModel(
        model, device="cuda", device_index=gpu, compute_type="float16",
        download_root=str(models_dir), local_files_only=True, cpu_threads=1, num_workers=1,
    )


def _warmup_audio() -> bytes:
    audio = io.BytesIO()
    with wave.open(audio, "wb") as sample:
        sample.setparams((1, 2, 16_000, 0, "NONE", ""))
        sample.writeframes(b"\0\0" * 16_000)
    return audio.getvalue()


def _check_deadline(deadline: float | None) -> None:
    if deadline is not None and monotonic() >= deadline:
        raise ResidentUnavailable("resident_timeout")


def _gpu_memory_error(exc: Exception) -> bool:
    if not isinstance(exc, RuntimeError):
        return False
    detail = str(exc).casefold()
    return (
        "cublas_status_alloc_failed" in detail or "cudaerrormemoryallocation" in detail
        or ("cuda" in detail and "out of memory" in detail)
    )


class ResidentSpeech:
    def __init__(
        self, model, models_dir, gpu=GPU_INDEX, *, fallback_model=None, enabled=True,
        loader=None, hub_client: HubClient = NO_HUB,
    ):
        self.models = tuple(dict.fromkeys(name for name in (model, fallback_model) if name))
        self.models_dir = Path(models_dir)
        self.gpu = gpu
        self.enabled = enabled and gpu == GPU_INDEX
        self.loader = loader if loader is not None else load_model
        self.hub_client = hub_client
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="boltagon-stt")
        self._warmup_future: Future | None = None
        self._model = None
        self._active_name = None
        self._lease = None
        self._personal = self._rejected = None
        self._retry_at = 0.0
        self._candidate_index = 0
        self._candidate_failure = None
        self._failure_reason: str | None = None
        self._health_lock = Lock()
        self._last_request: tuple[float, str | None] = (float("-inf"), None)
        self._state = "cold" if self.enabled else "disabled"
        if self.enabled and not self.hub_client.available:
            self._state = "no_hub"

    @classmethod
    def from_env(cls, data_dir: Path, *, hub_client: HubClient = NO_HUB):
        gpu = setting("STT_GPU", str(GPU_INDEX)).strip()
        return cls(
            setting("STT_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            setting("STT_MODEL_DIR") or data_dir / "models" / "whisper",
            GPU_INDEX if gpu == str(GPU_INDEX) else None,
            fallback_model=setting("STT_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL).strip(),
            enabled=setting("STT_ENABLED", "1") != "0" and setting("STT_ENGINE", "auto").strip().lower() != "cpu",
            hub_client=hub_client,
        )

    def health(self):
        state = self._state
        reason = self._failure_reason if state == "unavailable" else None
        _, request_reason = self._last_request
        if state == "ready" and request_reason is not None:
            state = "degraded"
            reason = request_reason
        status = {"engine": "faster-whisper", "model": self._active_name or self.models[0], "gpu": self.gpu,
                  "warm": state == "ready", "state": state}
        if self._personal is not None and self._model is not None:
            status["personalized"] = True
        if self._rejected is not None:
            status["personalization_error"] = True
        if reason is not None:
            status["reason"] = reason
            if messages := _GPU_HEALTH_MESSAGES.get(reason):
                status["message"], status["message_es"] = messages
        return status

    def _record_request(self, queued_at: float, reason: str | None) -> None:
        # An older caller can return after a newer one has already reported its outcome.
        with self._health_lock:
            if queued_at >= self._last_request[0]:
                self._last_request = queued_at, reason

    def warm(self) -> Future | None:
        if self._warmup_future is None and self._state not in ("disabled", "no_hub"):
            self._warmup_future = self.executor.submit(self._warmup)
        return self._warmup_future

    def _warmup(self) -> None:
        audio = _warmup_audio()
        self._infer(audio, "auto", "Confirmación", "Confirmación", True, None, prewarm=True)

    def recognize(
        self, audio: bytes, *, language, prompt, hotwords, vad, timeout,
        attempt: ResidentAttempt | None = None, beam_size: int = 5, streaming: bool = False,
        stop: Event | None = None,
    ):
        if self._state == "disabled":
            raise ResidentUnavailable("resident_disabled")
        if self._state == "no_hub":
            raise ResidentUnavailable("no_hub")
        # After the startup grace period, the common path can answer immediately.
        if self._warmup_future is not None and not self._warmup_future.done():
            raise ResidentUnavailable("resident_prewarming")
        attempt = attempt if attempt is not None else ResidentAttempt()
        queued_at = attempt.queued_at = monotonic()
        deadline = queued_at + timeout

        def run():
            attempt.started_at = monotonic()
            if attempt.started_at >= deadline:
                raise ResidentUnavailable("resident_queue_timeout")
            return self._infer(
                audio, language, prompt, hotwords, vad, deadline,
                attempt=attempt, beam_size=beam_size, streaming=streaming, stop=stop,
            )

        future = self.executor.submit(run)
        try:
            result = future.result(timeout=max(0.0, deadline - monotonic()))
        except TimeoutError as exc:
            code = "resident_queue_timeout" if future.cancel() else "resident_timeout"
            self._record_request(queued_at, code)
            raise ResidentUnavailable(code) from exc
        except ResidentUnavailable as exc:
            if str(exc) in _REQUEST_TIMEOUTS:
                self._record_request(queued_at, str(exc))
            raise
        self._record_request(queued_at, None)
        return result

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
        self._release()
        if self._state != "no_hub":
            self._state = "disabled"

    def _release(self):
        model, self._model = self._model, None
        self._active_name = None
        held, self._lease = self._lease, None
        unload = getattr(getattr(model, "model", None), "unload_model", None)
        try:
            if unload is not None:
                unload()
        except Exception as exc:
            log.warning("Could not unload resident speech model (%s)", type(exc).__name__)
        finally:
            if held is not None:
                held.release()

    def _load(self, name):
        self._state = "loading"
        reservation = None
        try:
            reservation = self.hub_client.reserve(
                vram_mb=whisper_vram_mb(name), owner=APP_ID, purpose="resident speech recognition",
                gpu=GPU_INDEX, autostart=False, timeout_s=2,
            )
            self._lease = reservation.acquire()
        except LeaseTimeout as exc:
            reply = getattr(reservation, "info", {})
            detail = reply.get("lease")
            # The Hub adds a note when its GPU inventory cannot be verified.
            busy = reply.get("state") == "queued" and isinstance(detail, dict) and detail.get("note") == ""
            raise ResidentUnavailable("resident_lease_timeout", health_reason="gpu_busy" if busy else None) from exc
        except TimeoutError as exc:
            raise ResidentUnavailable("resident_lease_timeout") from exc
        except LeaseError as exc:
            raise ResidentUnavailable("resident_lease_rejected") from exc
        except Exception as exc:
            raise ResidentUnavailable("resident_lease_error") from exc
        if self._lease.via != "hub" or self._lease.gpu != GPU_INDEX or self._lease.state != "granted":
            raise ResidentUnavailable("resident_lease_not_granted")
        if self._personal and name == DEFAULT_MODEL:
            try:
                self._model = self.loader(str(self._personal), self.models_dir, GPU_INDEX)
            except Exception:
                log.warning("Personal speech model failed to load, recovering the base model")
                self._rejected, self._personal = self._personal, None
        if self._model is None:
            self._model = self.loader(name, self.models_dir, GPU_INDEX)
        self._active_name = name
        self._state = "warming"

    def _decode(
        self, audio, language, prompt, hotwords, vad, deadline, *,
        beam_size=5, streaming=False, stop=None, live_phases=None, words=None,
    ):
        def check():
            if stop is not None and stop.is_set():
                raise ResidentUnavailable("resident_superseded")
            _check_deadline(deadline)

        check()
        prepared_at = monotonic() if live_phases is not None else None
        encoder_before = (live_phases.encoder_ms or 0.0) if live_phases is not None else 0.0
        prompt = (prompt or "").strip()
        hotwords = (hotwords or "").strip()
        # Hotwords also reach later windows, so use them when the first-window hints match.
        initial_prompt = prompt if prompt and prompt != hotwords else None
        spanish_digit_policy = (
            not streaming and self._active_name == "large-v3-turbo"
            and beam_size == 5 and not (prompt or hotwords)
        )
        source = io.BytesIO(audio)
        window = nullcontext()
        options = {}
        try:
            if streaming:
                options = {"temperature": 0.0}
                live_window = getattr(self._model, "live_window", None)
                if live_window is not None:
                    # Streaming snapshots are normalized to signed 16-bit mono WAV.
                    import numpy as np

                    with wave.open(source, "rb") as wav:
                        pcm = wav.readframes(wav.getnframes())
                    source = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
                    window = live_window(len(source), check=check, phases=live_phases)
            elif spanish_digit_policy and language == "es":
                beam_size = SPANISH_DIGIT_BEAM_SIZE
                options = {"repetition_penalty": SPANISH_DIGIT_REPETITION_PENALTY}
            with window:
                segments, info = self._model.transcribe(
                    source, language=None if language == "auto" else language, beam_size=beam_size,
                    # Interrupt long decoder loops while allowing short repeated sequences.
                    no_repeat_ngram_size=64,
                    vad_filter=vad, vad_parameters={"min_silence_duration_ms": 500} if vad else None,
                    word_timestamps=words is not None, condition_on_previous_text=False,
                    initial_prompt=initial_prompt, hotwords=hotwords or None, **options,
                )
                if (
                    spanish_digit_policy and language == "auto" and info.language == "es"
                    and getattr(info, "language_probability", 0.0) >= SPANISH_DIGIT_LANGUAGE_CONFIDENCE
                ):
                    decoder_options = getattr(info, "transcription_options", None)
                    if decoder_options is not None:
                        # Language detection has run, but the segments still share these lazy decode options.
                        decoder_options.beam_size = SPANISH_DIGIT_BEAM_SIZE
                        decoder_options.repetition_penalty = SPANISH_DIGIT_REPETITION_PENALTY
                if live_phases is not None:
                    # Automatic language detection may have already run an encoder pass.
                    encoder_ms = (live_phases.encoder_ms or 0.0) - encoder_before
                    prepare_ms = max(0.0, (monotonic() - prepared_at) * 1000 - encoder_ms)
                    live_phases.prepare_ms = (live_phases.prepare_ms or 0.0) + prepare_ms
                parts = []
                try:
                    for segment in segments:
                        check()
                        if part := segment.text.strip():
                            parts.append(part)
                            if words is not None:
                                words.extend(dict(word=w.word, start=w.start, end=w.end, probability=w.probability)
                                             for w in segment.words or ())
                finally:
                    close = getattr(segments, "close", None)
                    if close is not None:
                        close()
            return " ".join(parts), info.language, info.duration
        except (ValueError, wave.Error) as exc:
            if deadline is not None:
                raise ResidentUnavailable("resident_invalid_audio") from exc
            raise

    def _infer(
        self, audio, language, prompt, hotwords, vad, deadline, *,
        attempt=None, beam_size=5, streaming=False, stop=None, prewarm=False,
    ):
        if self._retry_at:
            if monotonic() < self._retry_at:
                raise ResidentUnavailable(self._candidate_failure or "resident_unavailable")
            self._retry_at = 0.0
            self._candidate_index = 0
            self._candidate_failure = None
        visible = os.getenv("CUDA_VISIBLE_DEVICES")
        if not self.enabled or (visible is not None and visible.split(",")[:2] != ["0", "1"]):
            self._release()
            self._failure_reason = "resident_gpu_unavailable"
            self._state = "unavailable"
            raise ResidentUnavailable("resident_gpu_unavailable")
        if self.models[0] == DEFAULT_MODEL:
            selected = artifact("asr")
            if self._rejected != selected:
                self._rejected = None
            elif selected:
                selected = None
            if selected != self._personal:
                self._release()
                self._candidate_index = 0
                self._personal = selected
        failure = None
        for index in range(self._candidate_index, len(self.models)):
            _check_deadline(deadline)
            name = self.models[index]
            try:
                if self._model is None:
                    self._load(name)
                if prewarm:
                    # VAD can discard the entire sample before it reaches the decoder.
                    self._decode(audio, language, prompt, hotwords, False, deadline)
                # Discard partial alignments if a failed decoder needs a second model.
                aligned = [] if attempt is not None and attempt.words is not None else None
                result = self._decode(
                    audio, language, prompt, hotwords, vad, deadline, beam_size=beam_size, streaming=streaming, stop=stop,
                    live_phases=attempt.live_phases if attempt is not None else None, words=aligned,
                )
                if prewarm and getattr(self._model, "live_window", None) is not None:
                    self._decode(audio, "es", prompt, hotwords, False, deadline, beam_size=1, streaming=True)
            except ResidentUnavailable as exc:
                if str(exc) in ("resident_timeout", "resident_invalid_audio", "resident_superseded"):
                    raise
                failure = exc
                self._candidate_failure = str(exc)
                self._failure_reason = exc.health_reason
            except Exception as exc:
                failure = exc
                self._candidate_failure = "resident_inference_failed" if self._model is not None else "resident_model_load_failed"
                self._failure_reason = "gpu_memory_pressure" if _gpu_memory_error(exc) else self._candidate_failure
            else:
                self._failure_reason = None
                self._state = "ready"
                if attempt is not None:
                    attempt.model = name
                    attempt.words = aligned
                    attempt.fallback_reason = self._candidate_failure
                return result
            log.warning("Resident speech model %s failed on GPU %s (%s)", name, self.gpu, self._candidate_failure)
            self._release()
            if self._personal and index == 0:
                self._rejected, self._personal = self._personal, None
                self._candidate_index = 0
                return self._infer(audio, language, prompt, hotwords, vad, deadline, attempt=attempt,
                                   beam_size=beam_size, streaming=streaming, stop=stop, prewarm=prewarm)
            self._candidate_index = index + 1
            self._state = "cold"
        self._state = "unavailable"
        self._retry_at = monotonic() + 30
        raise ResidentUnavailable(self._candidate_failure or "resident_unavailable") from failure
