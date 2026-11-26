"""Retain one CUDA speech model and serialize decoding on its own worker."""

from __future__ import annotations

import io
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from time import monotonic

from .hoard_link.lease import lease
from .hoard_link.media.stt import cuda_dll_dirs, whisper_vram_mb

log = logging.getLogger(__name__)
GPU_INDEX = 1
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


class ResidentSpeech:
    def __init__(self, model, models_dir, gpu=GPU_INDEX, *, enabled=True, loader=None, reserve=None):
        self.model = model
        self.models_dir = Path(models_dir)
        self.gpu = gpu
        self.enabled = enabled
        self.loader = loader if loader is not None else load_model
        self.reserve = reserve if reserve is not None else lease
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cyrano-stt")
        self._model = None
        self._lease = None
        self._retry_at = 0.0
        self._state = "cold" if enabled and gpu == GPU_INDEX else "disabled"

    @classmethod
    def from_env(cls, data_dir: Path):
        gpu = os.getenv("CYRANO_STT_GPU", str(GPU_INDEX)).strip()
        return cls(
            os.getenv("CYRANO_STT_MODEL", "small").strip() or "small",
            os.getenv("CYRANO_STT_MODEL_DIR") or data_dir / "models" / "whisper",
            int(gpu) if gpu == str(GPU_INDEX) else None,
            enabled=os.getenv("CYRANO_STT_ENABLED", "1") != "0",
        )

    def health(self):
        return {"engine": "faster-whisper", "model": self.model, "gpu": self.gpu,
                "warm": self._state == "ready", "state": self._state}

    def warm(self):
        if self._state != "disabled":
            self.executor.submit(self._ensure_model)

    def recognize(self, audio: bytes, *, language, prompt, hotwords, vad, timeout):
        if self._state == "disabled":
            raise ResidentUnavailable("resident_disabled")
        future = self.executor.submit(self._infer, audio, language, prompt, hotwords, vad)
        try:
            return future.result(timeout=timeout)
        except TimeoutError as exc:
            future.cancel()
            raise ResidentUnavailable("resident_timeout") from exc

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
        self._release()
        self._state = "disabled"

    def _release(self):
        self._model = None
        held, self._lease = self._lease, None
        if held is not None:
            held.release()

    def _failed(self, exc):
        log.warning("Resident speech unavailable on GPU %s (%s)", self.gpu, type(exc).__name__)
        self._state = "unavailable"
        self._retry_at = monotonic() + 30
        self._release()

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        if monotonic() < self._retry_at:
            raise ResidentUnavailable("resident_unavailable")
        visible = os.environ.get("CUDA_VISIBLE_DEVICES")
        try:
            if self.gpu != GPU_INDEX or (visible is not None and visible.split(",")[:2] != ["0", "1"]):
                raise ValueError("GPU 1 must be visible without remapping")
            self._state = "loading"
            self._lease = self.reserve(
                vram_mb=whisper_vram_mb(self.model), owner="cyrano", purpose="resident speech recognition",
                gpu=GPU_INDEX, autostart=False, timeout_s=2,
            ).acquire()
            if self._lease.via != "hub" or self._lease.gpu != GPU_INDEX or self._lease.state != "granted":
                raise ResidentUnavailable("resident_lease_unavailable")
            self._model = self.loader(self.model, self.models_dir, GPU_INDEX)
            self._state = "ready"
            return self._model
        except Exception as exc:
            self._failed(exc)
            raise ResidentUnavailable("resident_unavailable") from exc

    def _infer(self, audio, language, prompt, hotwords, vad):
        model = self._ensure_model()
        try:
            segments, info = model.transcribe(
                io.BytesIO(audio), language=None if language == "auto" else language, beam_size=5,
                vad_filter=vad, word_timestamps=False, condition_on_previous_text=False,
                initial_prompt=prompt or None, hotwords=hotwords or None,
            )
            text = " ".join(part.text.strip() for part in segments if part.text.strip())
            return text, info.language, info.duration
        except ValueError as exc:
            raise ResidentUnavailable("resident_invalid_audio") from exc
        except Exception as exc:
            self._failed(exc)
            raise ResidentUnavailable("resident_unavailable") from exc
