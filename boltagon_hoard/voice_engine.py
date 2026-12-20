"""Shared resident voice engine operations and a CPU-only test double."""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from math import pi, sin
from pathlib import Path
from sys import byteorder
from threading import Event
from typing import Protocol

from .hoard_link.lease import LeaseTimeout
from . import APP_ID
from .config import setting
from .hub_client import HubClient


@dataclass(frozen=True)
class VoiceReference:
    profile_id: str
    wav: Path
    transcript: str
    cache_dir: Path


@dataclass(frozen=True)
class VoiceSettings:
    voice: str
    lang: str
    speed: float
    reference: VoiceReference | None = None
    seed: int | None = None
    style: str | None = None
    demo_description: str | None = None


class VoiceStopped(Exception):
    """Cooperative shutdown between or during engine calls."""


class VoiceStyleUnavailable(ValueError):
    """The configured voice runtime cannot take an instruction."""


class VoiceHubUnavailable(RuntimeError):
    """A GPU voice engine has no explicit Hub client."""


class VoiceLeaseUnavailable(RuntimeError):
    """A transient GPU admission failure. The next voice job can retry."""


class VoiceInvalidAudio(ValueError):
    """An inference produced samples outside the audio contract."""


class VoiceWorkerUnavailable(RuntimeError):
    """The owned inference interpreter could not complete the current request."""


class VoiceDurationExceeded(RuntimeError):
    """The decoder produced more audio than the request's text budget."""


DECODE_SECONDS_PER_CHARACTER = 0.085


def decode_frame_budget(text: str, sample_rate: int) -> int:
    seconds = min(45, max(6, len(text) * DECODE_SECONDS_PER_CHARACTER + 2))
    return round(sample_rate * seconds)


MAX_VOICE_IPC_MESSAGE = 16 * 1024 * 1024


class VoiceEngine(Protocol):
    """Return nonempty signed 16-bit little-endian mono PCM at the configured rate."""

    def load(self, stop: Event) -> None: ...
    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes: ...
    def close(self) -> None: ...


def reserve_voice_gpu(vram_mb: int, *, gpu: int, hub_client: HubClient):
    try:
        held = hub_client.reserve(
            vram_mb=vram_mb, owner=APP_ID, purpose="resident voice synthesis",
            gpu=gpu, autostart=False, timeout_s=2,
        ).acquire()
    except LeaseTimeout as exc:
        raise VoiceLeaseUnavailable(f"Resident voice GPU{gpu} lease timed out") from exc
    if held.via != "hub" or held.gpu != gpu or held.state != "granted":
        held.release()
        raise VoiceLeaseUnavailable(f"Resident voice GPU{gpu} lease was not granted")
    return held


def check_voice_gpu_uuid(torch, ordinal: int) -> None:
    expected = setting("TTS_EXPECTED_GPU_UUID")
    if expected:
        actual = str(torch.cuda.get_device_properties(ordinal).uuid)
        if actual.lower().removeprefix("gpu-") != expected.lower().removeprefix("gpu-"):
            raise RuntimeError("The GPU UUID does not match the configured voice device")


def pcm16le(samples) -> bytes:
    import numpy as np

    wave = np.asarray(samples, dtype=np.float32).reshape(-1)
    if not np.isfinite(wave).all():
        raise VoiceInvalidAudio("nonfinite_audio")
    return np.clip(np.rint(wave * 32768.0), -32768, 32767).astype("<i2").tobytes()


def resample_pcm16(pcm: bytes, speed: float) -> bytes:
    if speed == 1.0 or not pcm:
        return pcm

    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2")
    positions = np.arange(max(1, round(len(samples) / speed))) * speed
    return np.rint(np.interp(positions, np.arange(len(samples)), samples)).astype("<i2").tobytes()


class ToneVoiceEngine:
    engine_id = "tone-double"
    sample_rate = 8_000

    def __init__(self, *, rtf: float = 0.0, delay_s: float = 0.0, silence: bool = False):
        self.rtf = rtf
        self.delay_s = delay_s
        self.silence = silence

    def load(self, stop: Event) -> None:
        if stop.wait(self.delay_s):
            raise VoiceStopped()

    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes:
        frames = max(1, round(len(text) * 0.025 * self.sample_rate / settings.speed))
        if stop.wait(self.delay_s + self.rtf * frames / self.sample_rate):
            raise VoiceStopped()
        if self.silence:
            return bytes(frames * 2)
        hz = 220 + sum(map(ord, settings.voice + settings.lang)) % 180
        # A short envelope avoids clicks at chunk boundaries.
        fade = min(frames / 2, self.sample_rate * 0.004)
        pcm = array("h", (
            round(4500 * min(1, index / fade, (frames - 1 - index) / fade)
                  * sin(2 * pi * hz * index / self.sample_rate))
            for index in range(frames)
        ))
        if byteorder != "little":
            pcm.byteswap()
        return pcm.tobytes()

    def close(self) -> None:
        pass
