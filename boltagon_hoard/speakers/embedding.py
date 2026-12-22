"""A voice as a list of numbers: two recordings of one person give similar lists, whatever they say."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

from .activity import RATE, open_model

WINDOW, HOP, FFT, BANDS = 400, 160, 512, 80
#: Shorter pieces say too little about who it is.
SHORTEST_S = 0.5


@lru_cache(maxsize=1)
def _tables() -> tuple[np.ndarray, np.ndarray]:
    """The analysis window and the bank of 80 mel bands from 20 Hz to 8 kHz."""
    angle = 2 * np.pi * np.arange(WINDOW) / (WINDOW - 1)
    window = (0.5 - 0.5 * np.cos(angle)) ** 0.85

    def mel(hertz):
        return 1127.0 * np.log(1.0 + np.asarray(hertz) / 700.0)

    edges = np.linspace(mel(20.0), mel(RATE / 2), BANDS + 2)
    points = mel(np.arange(FFT // 2) * RATE / FFT)
    left, centre, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bank = np.maximum(0.0, np.minimum((points - left) / (centre - left), (right - points) / (right - centre)))
    return window.astype(np.float32), np.pad(bank, ((0, 0), (0, 1))).astype(np.float32)


def bands(samples: np.ndarray) -> np.ndarray:
    """Energy by mel band every 10 ms, without the colour of the microphone (its mean is taken out)."""
    samples = np.asarray(samples, np.float32) * 32768.0
    count = 1 + (len(samples) - WINDOW) // HOP
    if count < 1:
        return np.zeros((0, BANDS), np.float32)
    window, bank = _tables()
    frames = np.lib.stride_tricks.sliding_window_view(samples, WINDOW)[::HOP][:count].astype(np.float32)
    frames = frames - frames.mean(1, keepdims=True)
    previous = np.concatenate([frames[:, :1], frames[:, :-1]], axis=1)
    spectrum = np.fft.rfft((frames - 0.97 * previous) * window, FFT)
    power = (spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float32)
    energy = np.log(np.maximum(power @ bank.T, np.finfo(np.float32).eps))
    return energy - energy.mean(0, keepdims=True)


class VoicePrinter:
    """``print_of(samples)`` gives the unit vector of a voice, or ``None`` when there is too little of it."""

    def __init__(self, path: Path | str, threads: int = 2):
        self.model = open_model(path, threads)
        self._input = self.model.get_inputs()[0].name
        self._output = self.model.get_outputs()[0].name

    def print_of(self, samples: np.ndarray) -> np.ndarray | None:
        if len(samples) < SHORTEST_S * RATE:
            return None
        vector = self.model.run([self._output], {self._input: bands(samples)[None]})[0].reshape(-1).astype(np.float32)
        length = float(np.linalg.norm(vector))
        return vector / length if np.isfinite(length) and length > 0 else None
