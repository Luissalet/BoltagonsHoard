"""Bound encoder padding for short live audio on the resident model."""
from __future__ import annotations

from contextlib import contextmanager
from time import monotonic

from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio
import numpy as np


def _trim_leading_silence(segments, samples, rate):
    """Keep 30 ms of context when a word starts in a long, near-silent pause."""
    for segment in segments:
        for word in segment.words or ():
            start = max(0, int(word.start * rate))
            stop = min(len(samples), int(word.end * rate))
            if stop - start < rate * 0.12:
                continue
            audible = np.flatnonzero(np.abs(samples[start:stop]) >= 0.001)
            if audible.size and audible[0] >= rate * 0.12:
                word.start = round((start + int(audible[0])) / rate - 0.03, 3)
        yield segment


class LiveWhisperModel(WhisperModel):
    _live_frames: int | None = None
    _live_check = None
    _live_phases = None

    def transcribe(self, audio, *args, **kwargs):
        if not kwargs.get("word_timestamps"):
            return super().transcribe(audio, *args, **kwargs)
        rate = self.feature_extractor.sampling_rate
        samples = audio if isinstance(audio, np.ndarray) else decode_audio(audio, sampling_rate=rate)
        segments, info = super().transcribe(samples, *args, **kwargs)
        return _trim_leading_silence(segments, samples, rate), info

    @contextmanager
    def live_window(self, samples: int, *, check=None, phases=None):
        previous = self._live_frames, self._live_check, self._live_phases
        self._live_check = check
        self._live_phases = phases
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
            self._live_frames, self._live_check, self._live_phases = previous

    def encode(self, features):
        # Faster Whisper pads the input to its full 30-second window. The native
        # encoder accepts shorter inputs. The bound retains all input frames
        # even when VAD removes none, so only right padding is removed.
        if self._live_frames is not None:
            features = features[..., :self._live_frames]
        if self._live_check is not None:
            self._live_check()
        phases = self._live_phases
        started = monotonic() if phases is not None else None
        output = super().encode(features)
        if phases is not None:
            phases.encoder_ms = (phases.encoder_ms or 0.0) + (monotonic() - started) * 1000
        if self._live_check is not None:
            self._live_check()
        return output

    def generate_with_fallback(self, encoder_output, prompt, tokenizer, options):
        if self._live_check is not None:
            self._live_check()
        phases = self._live_phases
        started = monotonic() if phases is not None else None
        result = super().generate_with_fallback(encoder_output, prompt, tokenizer, options)
        if phases is not None:
            phases.decoder_ms = (phases.decoder_ms or 0.0) + (monotonic() - started) * 1000
        if self._live_check is not None:
            self._live_check()
        return result
