"""Local VoxCPM2 inference on the resident voice worker."""

from __future__ import annotations

import gc
import hashlib
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from .hoard_link.lease import lease
from .voice_engine import VoiceSettings, VoiceStopped

GPU_INDEX = 2


@dataclass(frozen=True)
class VoxConfig:
    model_dir: Path
    reference_wav: Path
    reference_text: str
    steps: int = 6
    compile_model: bool = False
    vram_mb: int = 8_192

    @classmethod
    def from_env(cls) -> VoxConfig:
        model = os.getenv("CYRANO_TTS_VOX_MODEL_DIR", "").strip()
        wav = os.getenv("CYRANO_TTS_VOX_REFERENCE_WAV", "").strip()
        text = os.getenv("CYRANO_TTS_VOX_REFERENCE_TEXT", "").strip()
        if not (model and wav and text):
            raise ValueError("VoxCPM2 needs a local model directory, a reference WAV and its transcript")
        steps = int(os.getenv("CYRANO_TTS_VOX_STEPS", "6"))
        vram_mb = int(os.getenv("CYRANO_TTS_VOX_VRAM_MB", "8192"))
        if not (1 <= steps <= 32 and vram_mb > 0):
            raise ValueError("Invalid VoxCPM2 inference steps or VRAM budget")
        return cls(Path(model).resolve(), Path(wav).resolve(), text, steps,
                   os.getenv("CYRANO_TTS_VOX_COMPILE") == "1", vram_mb)

    def cache_revision(self) -> str:
        # The directory is an immutable model snapshot. Changing its weights or
        # reference must invalidate all previously cached audio for this voice.
        weights = (self.model_dir / "model.safetensors").stat()
        with self.reference_wav.open("rb") as sample:
            reference = hashlib.file_digest(sample, "sha256").hexdigest()
        key = [str(self.model_dir), weights.st_size, weights.st_mtime_ns, reference, self.reference_text,
               self.steps, self.compile_model]
        return "1-" + hashlib.sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()


def reserve_gpu2(vram_mb: int):
    held = lease(
        vram_mb=vram_mb, owner="cyrano", purpose="resident voice synthesis",
        gpu=GPU_INDEX, autostart=False, timeout_s=2,
    ).acquire()
    if held.via != "hub" or held.gpu != GPU_INDEX or held.state != "granted":
        held.release()
        raise RuntimeError("Resident voice GPU2 lease was not granted")
    return held


class VoxVoiceEngine:
    engine_id = "voxcpm2"
    sample_rate = 48_000

    def __init__(self, config: VoxConfig, *, reserve=reserve_gpu2):
        self.config = config
        self._reserve = reserve
        self._held = None
        self._torch = None
        self._model = None
        self._prompt = None

    def load(self, stop: Event) -> None:
        if stop.is_set():
            raise VoiceStopped()
        # Changing a process-wide mask after another CUDA user has started does
        # not remap its devices. Require the caller to set it before launch.
        if os.environ.get("CUDA_VISIBLE_DEVICES") != str(GPU_INDEX):
            raise RuntimeError("VoxCPM2 requires CUDA_VISIBLE_DEVICES=2 before process startup")
        self._held = self._reserve(self.config.vram_mb)
        if stop.is_set():
            raise VoiceStopped()

        import torch
        from voxcpm import VoxCPM

        self._torch = torch
        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise RuntimeError("VoxCPM2 requires exactly one visible CUDA device")
        self._model = VoxCPM.from_pretrained(
            str(self.config.model_dir), load_denoiser=False, local_files_only=True,
            optimize=self.config.compile_model, device="cuda",
        )
        core = self._model.tts_model
        if int(core.sample_rate) != self.sample_rate:
            raise RuntimeError(f"Expected {self.sample_rate} Hz output from VoxCPM2")
        if self.config.compile_model and not hasattr(core.base_lm.forward_step, "_torchdynamo_orig_callable"):
            raise RuntimeError("VoxCPM2 reported that compilation was disabled")
        if stop.is_set():
            raise VoiceStopped()
        reference = str(self.config.reference_wav)
        self._prompt = core.build_prompt_cache(
            prompt_text=self.config.reference_text, prompt_wav_path=reference, reference_wav_path=reference,
        )

    def pcm_chunks(self, text: str, stop: Event, *, steps: int | None = None) -> Iterator[bytes]:
        import numpy as np

        if stop.is_set():
            raise VoiceStopped()
        assert self._model is not None and self._prompt is not None
        audio = self._model.tts_model.generate_with_prompt_cache_streaming(
            target_text=text, prompt_cache=self._prompt, inference_timesteps=self.config.steps if steps is None else steps,
            cfg_value=2.0, retry_badcase=False,
        )
        try:
            for tensor, _, _ in audio:
                if stop.is_set():
                    raise VoiceStopped()
                wave = tensor.detach().cpu().float().numpy().reshape(-1)
                if wave.size:
                    yield np.clip(np.rint(wave * 32768.0), -32768, 32767).astype("<i2").tobytes()
        finally:
            audio.close()

    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes:
        pcm = b"".join(self.pcm_chunks(text, stop))
        if settings.speed == 1.0 or not pcm:
            return pcm
        import numpy as np

        samples = np.frombuffer(pcm, dtype="<i2")
        positions = np.arange(max(1, round(len(samples) / settings.speed))) * settings.speed
        return np.rint(np.interp(positions, np.arange(len(samples)), samples)).astype("<i2").tobytes()

    def close(self) -> None:
        self._prompt = self._model = None
        torch, self._torch = self._torch, None
        held, self._held = self._held, None
        try:
            if torch is not None and torch.cuda.is_initialized():
                try:
                    # Inductor retains CUDA graphs in the inference thread. Drop
                    # them before releasing the device reservation.
                    if self.config.compile_model:
                        torch.compiler.reset()
                finally:
                    gc.collect()
                    torch.cuda.empty_cache()
        finally:
            if held is not None:
                held.release()
