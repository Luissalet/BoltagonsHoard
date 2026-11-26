"""The PCM engine interface and an explicitly selected CPU-only test double."""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from math import pi, sin
from sys import byteorder
from threading import Event
from typing import Protocol


@dataclass(frozen=True)
class VoiceSettings:
    voice: str
    lang: str
    speed: float


class VoiceStopped(Exception):
    """Cooperative shutdown between or during engine calls."""


class VoiceEngine(Protocol):
    """Return nonempty signed 16-bit little-endian mono PCM at the configured rate."""

    def load(self, stop: Event) -> None: ...
    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes: ...
    def close(self) -> None: ...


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
