"""Bound encoder padding for short live audio on the resident model."""
from __future__ import annotations

from contextlib import contextmanager

from faster_whisper import WhisperModel


class LiveWhisperModel(WhisperModel):
    _live_frames: int | None = None
    _live_check = None

    @contextmanager
    def live_window(self, samples: int, *, check=None):
        previous = self._live_frames, self._live_check
        self._live_check = check
        feature = self.feature_extractor
        if 0 < samples <= 8 * feature.sampling_rate:
            audio_frames = (samples + feature.hop_length - 1) // feature.hop_length
            # Retain enough right context for the decoder to terminate normally.
            one_second = feature.sampling_rate // feature.hop_length
            self._live_frames = max(8 * one_second, audio_frames + 4 * one_second)
        else:
            self._live_frames = None
        try:
            yield
        finally:
            self._live_frames, self._live_check = previous

    def encode(self, features):
        # Faster Whisper pads the input to its full 30-second window. The native
        # encoder accepts shorter inputs. The bound retains all input frames
        # even when VAD removes none, so only right padding is removed.
        if self._live_frames is not None:
            features = features[..., :self._live_frames]
        if self._live_check is not None:
            self._live_check()
        output = super().encode(features)
        if self._live_check is not None:
            self._live_check()
        return output
