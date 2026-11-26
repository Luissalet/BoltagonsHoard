"""Keep one CUDA speech model resident on a single inference worker."""

from __future__ import annotations

import io
import logging
import os
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from time import monotonic

from .hoard_link.media.stt import cuda_dll_dirs, whisper_vram_mb
from .hub_client import NO_HUB, HubClient

log = logging.getLogger(__name__)
GPU_INDEX = 1
DEFAULT_MODEL = "large-v3-turbo"
DEFAULT_FALLBACK_MODEL = "small"
_DLL_HANDLES = {}
_DLL_LOCK = Lock()


class ResidentUnavailable(Exception):
    pass


def load_model(model: str, models_dir: Path, gpu: int):
    if gpu != GPU_INDEX:
        raise ValueError("The resident speech model requires GPU 1")
    with _DLL_LOCK:
        for folder in cuda_dll_dirs():
            if folder not in _DLL_HANDLES and hasattr(os, "add_dll_directory"):
                _DLL_HANDLES[folder] = os.add_dll_directory(folder)
    from faster_whisper import WhisperModel

    return WhisperModel(
        model, device="cuda", device_index=gpu, compute_type="float16",
        download_root=str(models_dir), local_files_only=True, num_workers=1,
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
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cyrano-stt")
        self._model = None
        self._active_name = None
        self._lease = None
        self._retry_at = 0.0
        self._candidate_index = 0
        self._state = "cold" if self.enabled else "disabled"
        if self.enabled and not self.hub_client.available:
            self._state = "no_hub"

    @classmethod
    def from_env(cls, data_dir: Path, *, hub_client: HubClient = NO_HUB):
        gpu = os.getenv("CYRANO_STT_GPU", str(GPU_INDEX)).strip()
        return cls(
            os.getenv("CYRANO_STT_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            os.getenv("CYRANO_STT_MODEL_DIR") or data_dir / "models" / "whisper",
            GPU_INDEX if gpu == str(GPU_INDEX) else None,
            fallback_model=os.getenv("CYRANO_STT_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL).strip(),
            enabled=os.getenv("CYRANO_STT_ENABLED", "1") != "0",
            hub_client=hub_client,
        )

    def health(self):
        return {"engine": "faster-whisper", "model": self._active_name or self.models[0], "gpu": self.gpu,
                "warm": self._state == "ready", "state": self._state}

    def warm(self):
        if self._state not in ("disabled", "no_hub"):
            self.executor.submit(self._infer, _warmup_audio(), "es", "", "", False, None)

    def recognize(self, audio: bytes, *, language, prompt, hotwords, vad, timeout):
        if self._state == "disabled":
            raise ResidentUnavailable("resident_disabled")
        if self._state == "no_hub":
            raise ResidentUnavailable("no_hub")
        deadline = monotonic() + timeout
        future = self.executor.submit(self._infer, audio, language, prompt, hotwords, vad, deadline)
        try:
            return future.result(timeout=timeout)
        except TimeoutError as exc:
            future.cancel()
            raise ResidentUnavailable("resident_timeout") from exc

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
        self._lease = self.hub_client.reserve(
            vram_mb=whisper_vram_mb(name), owner="cyrano", purpose="resident speech recognition",
            gpu=GPU_INDEX, autostart=False, timeout_s=2,
        ).acquire()
        if self._lease.via != "hub" or self._lease.gpu != GPU_INDEX or self._lease.state != "granted":
            raise RuntimeError("Resident GPU lease was not granted")
        self._model = self.loader(name, self.models_dir, GPU_INDEX)
        self._active_name = name
        self._state = "warming"

    def _decode(self, audio, language, prompt, hotwords, vad, deadline):
        _check_deadline(deadline)
        try:
            segments, info = self._model.transcribe(
                io.BytesIO(audio), language=None if language == "auto" else language, beam_size=5,
                vad_filter=vad, word_timestamps=False, condition_on_previous_text=False,
                initial_prompt=prompt or None, hotwords=hotwords or None,
            )
            parts = []
            try:
                for segment in segments:
                    _check_deadline(deadline)
                    if part := segment.text.strip():
                        parts.append(part)
            finally:
                close = getattr(segments, "close", None)
                if close is not None:
                    close()
            return " ".join(parts), info.language, info.duration
        except ValueError as exc:
            if deadline is not None:
                raise ResidentUnavailable("resident_invalid_audio") from exc
            raise

    def _infer(self, audio, language, prompt, hotwords, vad, deadline):
        if self._retry_at:
            if monotonic() < self._retry_at:
                raise ResidentUnavailable("resident_unavailable")
            self._retry_at = 0.0
            self._candidate_index = 0
        visible = os.getenv("CUDA_VISIBLE_DEVICES")
        if not self.enabled or (visible is not None and visible.split(",")[:2] != ["0", "1"]):
            self._release()
            self._state = "unavailable"
            raise ResidentUnavailable("resident_gpu_unavailable")
        failure = None
        for index in range(self._candidate_index, len(self.models)):
            _check_deadline(deadline)
            name = self.models[index]
            try:
                if self._model is None:
                    self._load(name)
                result = self._decode(audio, language, prompt, hotwords, vad, deadline)
            except ResidentUnavailable:
                raise
            except Exception as exc:
                failure = exc
                log.warning("Resident speech model %s failed on GPU %s (%s)", name, self.gpu, type(exc).__name__)
                self._release()
                self._candidate_index = index + 1
                self._state = "cold"
                continue
            self._state = "ready"
            return result
        self._state = "unavailable"
        self._retry_at = monotonic() + 30
        raise ResidentUnavailable("resident_unavailable") from failure
