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

from .config import setting
from .hub_client import NO_HUB, HubClient
from .voice_engine import (VoiceHubUnavailable, VoiceSettings, VoiceStopped, check_voice_gpu_uuid, pcm16le,
                           reserve_voice_gpu, resample_pcm16)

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
        model = setting("TTS_VOX_MODEL_DIR", "").strip()
        wav = setting("TTS_VOX_REFERENCE_WAV", "").strip()
        text = setting("TTS_VOX_REFERENCE_TEXT", "").strip()
        if not (model and wav and text):
            raise ValueError("VoxCPM2 needs a local model directory, a reference WAV and its transcript")
        steps = int(setting("TTS_VOX_STEPS", "6"))
        vram_mb = int(setting("TTS_VOX_VRAM_MB", "8192"))
        if not (1 <= steps <= 32 and vram_mb > 0):
            raise ValueError("Invalid VoxCPM2 inference steps or VRAM budget")
        return cls(Path(model).resolve(), Path(wav).resolve(), text, steps,
                   setting("TTS_VOX_COMPILE") == "1", vram_mb)

    def cache_revision(self) -> str:
        # The directory is an immutable model snapshot. Changing its weights or
        # reference must invalidate all previously cached audio for this voice.
        weights = (self.model_dir / "model.safetensors").stat()
        with self.reference_wav.open("rb") as sample:
            reference = hashlib.file_digest(sample, "sha256").hexdigest()
        key = [str(self.model_dir), weights.st_size, weights.st_mtime_ns, reference, self.reference_text,
               self.steps, self.compile_model]
        return "1-" + hashlib.sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()


class VoxVoiceEngine:
    engine_id = "voxcpm2"
    sample_rate = 48_000

    def __init__(self, config: VoxConfig, *, hub_client: HubClient = NO_HUB):
        self.config = config
        self._hub_client = hub_client
        self._held = None
        self._torch = None
        self._model = None
        self._prompt = None
        self._style_prompt = None

    def load(self, stop: Event) -> None:
        if stop.is_set():
            raise VoiceStopped()
        if not self._hub_client.available:
            raise VoiceHubUnavailable("No Hub client configured for voice synthesis")
        # Changing a process-wide mask after another CUDA user has started does
        # not remap its devices. Require the caller to set it before launch.
        if os.environ.get("CUDA_VISIBLE_DEVICES") != str(GPU_INDEX):
            raise RuntimeError("VoxCPM2 requires CUDA_VISIBLE_DEVICES=2 before process startup")
        self._held = reserve_voice_gpu(self.config.vram_mb, gpu=GPU_INDEX, hub_client=self._hub_client)
        self.load_reserved(stop)

    def load_reserved(self, stop: Event) -> None:
        """Load in the child after its owner passes the matching lease."""
        if stop.is_set():
            raise VoiceStopped()
        if os.environ.get("CUDA_VISIBLE_DEVICES") != str(GPU_INDEX):
            raise RuntimeError("VoxCPM2 requires CUDA_VISIBLE_DEVICES=2 before process startup")

        import torch
        from voxcpm import VoxCPM

        self._torch = torch
        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise RuntimeError("VoxCPM2 requires exactly one visible CUDA device")
        check_voice_gpu_uuid(torch, 0)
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

    def pcm_chunks(
        self, text: str, stop: Event, *, steps: int | None = None, settings: VoiceSettings | None = None,
        seed: int | None = None,
    ) -> Iterator[bytes]:
        if stop.is_set():
            raise VoiceStopped()
        assert self._model is not None and self._prompt is not None
        if seed is not None:
            self._torch.manual_seed(seed)
        core = self._model.tts_model
        prompt = self._prompt
        if settings is not None and settings.demo_description is not None:
            text = f"({settings.demo_description}){text}"
            prompt = None
        elif settings is not None and settings.style is not None:
            text = f"({settings.style}){text}"
            if self._style_prompt is None:
                self._style_prompt = core.build_prompt_cache(reference_wav_path=str(self.config.reference_wav))
            prompt = self._style_prompt

        audio = core.generate_with_prompt_cache_streaming(
            target_text=text, prompt_cache=prompt, inference_timesteps=self.config.steps if steps is None else steps,
            cfg_value=2.0, retry_badcase=False,
        )
        try:
            for tensor, _, _ in audio:
                if stop.is_set():
                    raise VoiceStopped()
                pcm = pcm16le(tensor.detach().cpu().float().numpy())
                if pcm:
                    yield pcm
        finally:
            audio.close()

    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes:
        return resample_pcm16(b"".join(self.pcm_chunks(text, stop, seed=settings.seed, settings=settings)), settings.speed)

    def close(self) -> None:
        self._prompt = self._style_prompt = self._model = None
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
