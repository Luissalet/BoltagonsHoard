"""Look for sustained decoder artifacts near the end of a native PCM clause."""

from __future__ import annotations

from collections import deque
from math import log10, sqrt

import numpy as np


EXPECTED_SECONDS_PER_CHARACTER = 0.065
WINDOW_MS = 20
SILENCE_WINDOWS = 60  # 1.2 seconds below the PCM16 quiet threshold.
QUIET_RMS = 80
LOOP_CYCLES = 4
LOOP_MIN_WINDOWS = 12  # Periods of 240 to 480 ms.
LOOP_MAX_WINDOWS = 24


def expected_frame_count(text: str, sample_rate: int) -> int:
    # Prepared text usually finishes before the absolute duration ceiling.
    return round(sample_rate * max(2.0, len(text) * EXPECTED_SECONDS_PER_CHARACTER))


class EarlyRunawayDetector:
    def __init__(self, sample_rate: int, expected_frames: int) -> None:
        self.start_byte = expected_frames * 2
        self.window_bytes = max(2, round(sample_rate * WINDOW_MS / 1000) * 2)
        self.received_bytes = 0
        self.pending = b""
        self.quiet_windows = 0
        self.history: deque[tuple[float, float]] = deque(maxlen=LOOP_CYCLES * LOOP_MAX_WINDOWS)

    def cutoff(self, pcm: bytes) -> int | None:
        """Return how many bytes of this block to keep if a sustained artifact is found."""
        skip = max(0, self.start_byte - self.received_bytes)
        self.received_bytes += len(pcm)
        if skip >= len(pcm):
            return None

        # Keep just the incomplete window between calls. Forwarding does not
        # wait for it to fill, so no window is added to playback latency.
        samples = self.pending + pcm[skip:]
        block_offset = skip - len(self.pending)
        end = len(samples) // self.window_bytes * self.window_bytes
        for offset in range(0, end, self.window_bytes):
            boundary = offset + self.window_bytes
            if self._observe(samples[offset:boundary]):
                return block_offset + boundary
        self.pending = samples[end:]
        return None

    def _observe(self, pcm: bytes) -> bool:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        rms = sqrt(np.mean(np.square(samples)))
        if rms <= QUIET_RMS:
            self.quiet_windows += 1
            if self.quiet_windows >= SILENCE_WINDOWS:
                return True
            roughness = 0.0
        else:
            self.quiet_windows = 0
            # Average first differences distinguish a repeated envelope with
            # similar timbre from unrelated, similarly loud speech.
            roughness = sqrt(np.mean(np.square(np.diff(samples)))) / rms if samples.size > 1 else 0.0
        self.history.append((20 * log10(max(rms, 1)), roughness))
        return self._repeats()

    def _repeats(self) -> bool:
        if len(self.history) < LOOP_CYCLES * LOOP_MIN_WINDOWS:
            return False

        features = np.asarray(self.history)
        max_period = min(LOOP_MAX_WINDOWS, len(features) // LOOP_CYCLES)
        for period in range(LOOP_MIN_WINDOWS, max_period + 1):
            cycles = features[-LOOP_CYCLES * period:].reshape(LOOP_CYCLES, period, 2)
            reference = cycles[0]
            # A sustained vowel, tone or steady noise has no speech-like
            # envelope to repeat. Demand contrast and agreement in every cycle.
            if np.ptp(reference[:, 0]) < 12:
                continue
            differences = np.abs(cycles[1:] - reference)
            if (np.max(differences[:, :, 0]) <= 4.5
                    and np.max(np.mean(differences[:, :, 0], axis=1)) <= 1.6
                    and np.max(np.mean(differences[:, :, 1], axis=1)) <= 0.06):
                return True
        return False
