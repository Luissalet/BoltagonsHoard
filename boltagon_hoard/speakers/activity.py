"""Who is speaking at each moment, for up to eight voices, while the sound arrives.

The network is Nemotron 3 Diarization (NVIDIA, OpenMDW-1.1) in the ONNX form published by sherpa-onnx. It looks at one
stretch of sound at a time next to a memory of how each voice sounded before; that memory and its policy live here.
Only numpy and onnxruntime."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

RATE = 16_000
HOP = 160            # one decision every 10 ms
FFT = 512
STACK = 8            # sound frames in each step of the encoder
VOICES = 8
WIDTH = 512
MEMORY = 264         # encoder steps kept as the memory of the voices
#: name -> (steps decided at once, steps of look-ahead, recent steps kept whole, steps moved to memory at a time)
PROFILES = {"whole": (340, 40, 40, 300), "live": (50, 8, 40, 50)}


def open_model(path: Path | str, threads: int):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    # Between two stretches nothing has to be spinning on the processor.
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.log_severity_level = 3
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


class VoiceMemory:
    """The frames that best describe each voice, in order of arrival, and the most recent ones whole."""

    def __init__(self, recent: int, period: int, silence: np.ndarray):
        self.recent, self.period, self.silence = recent, period, silence
        share = MEMORY // VOICES - 1
        self.enough = share // 2
        self.strong, self.weak = math.floor(share * 0.75), math.floor(share * 1.5)
        self.frames = np.zeros((0, WIDTH), np.float32)
        self.activity = np.zeros((0, VOICES), np.float32)
        self.queue = np.zeros((0, WIDTH), np.float32)
        self.sorted = False

    def context(self) -> np.ndarray:
        return np.concatenate([self.frames, self.queue])

    def add(self, frames: np.ndarray, activity: np.ndarray, count: int) -> None:
        """``frames`` and ``activity`` cover the whole step: this memory, then ``count`` new ones, then the look-ahead."""
        kept, waiting = len(self.frames), len(self.queue)
        queue = np.concatenate([self.queue, frames[kept + waiting:kept + waiting + count]])
        leaving = 0 if len(queue) <= self.recent else min(max(self.period, len(queue) - self.recent), len(queue))
        if leaving:
            before = self.activity if self.sorted else activity[:kept]
            frames = np.concatenate([self.frames, queue[:leaving]])
            activity = np.concatenate([before, activity[kept:kept + leaving]])
            queue = queue[leaving:]
            if len(frames) > MEMORY:
                frames, activity = self._best(frames, activity)
                self.sorted = True
            self.frames, self.activity = frames, activity
        self.queue = queue

    def _best(self, frames: np.ndarray, activity: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        count = len(activity)
        yes, no = np.log(np.maximum(activity, 0.25)), np.log(np.maximum(1 - activity, 0.25))
        score = yes - no + no.sum(1, keepdims=True) - math.log(0.5)
        speaking = activity > 0.5
        score[~speaking] = -np.inf
        clear = score > 0
        score[~clear & speaking & (clear.sum(0, keepdims=True) >= self.enough)] = -np.inf
        score[MEMORY:] += 0.05
        for places, bonus in ((self.strong, -2 * math.log(0.5)), (self.weak, -math.log(0.5))):
            top = np.argpartition(-score, places - 1, axis=0)[:places]
            np.put_along_axis(score, top, np.take_along_axis(score, top, 0) + bonus, 0)
        # One place for each voice stays silent, so that voices do not touch.
        score = np.concatenate([score, np.full((1, VOICES), np.inf, score.dtype)])
        frames = np.concatenate([frames, self.silence[None]])
        activity = np.concatenate([activity, np.zeros((1, VOICES), activity.dtype)])
        flat = score.T.reshape(-1)
        rows, nothing = count + 1, (count + 1) * VOICES
        top = np.argpartition(-flat, MEMORY - 1)[:MEMORY]
        places = np.sort(np.where(np.isneginf(flat[top]), nothing, top))
        chosen = np.where(places == nothing, count, places % rows)
        return frames[chosen], activity[chosen]


class Activity:
    """``feed`` takes 16 kHz samples (-1..1) in pieces of any size and returns the new rows of activity, one per 10 ms
    and eight voices wide; ``finish`` returns the last ones."""

    def __init__(self, model, profile: str = "whole"):
        self.model = model
        self.steps, self.ahead, self.recent, self.period = PROFILES[profile]
        #: The sizes of stretch it can take, the longest first: when it falls behind it catches up in long, cheap ones.
        self.sizes = tuple(dict.fromkeys((PROFILES["whole"][:2], (self.steps, self.ahead))))
        self._sound = np.zeros(FFT // 2, np.float32)       # from sample ``_base`` on, already pre-emphasised
        self._base = -(FFT // 2)
        self._last = 0.0
        self._total = 0
        self._memory: VoiceMemory | None = None
        self.frames = 0                                    # rows decided so far

    @staticmethod
    def _nothing() -> np.ndarray:
        return np.zeros((0, VOICES), np.float32)

    def feed(self, samples: np.ndarray) -> np.ndarray:
        samples = np.asarray(samples, np.float32)
        if len(samples):
            shifted = np.empty_like(samples)
            shifted[0], shifted[1:] = self._last, samples[:-1]
            self._sound = np.concatenate([self._sound, samples - 0.97 * shifted])
            self._last = float(samples[-1])
            self._total += len(samples)
        rows = []
        while True:
            size = next((size for size in self.sizes if self._total >= (self.frames + sum(size) * STACK - 1) * HOP + FFT // 2), None)
            if size is None:
                return np.concatenate(rows) if rows else self._nothing()
            rows.append(self._step(size[0] * STACK, size[1] * STACK))

    def finish(self) -> np.ndarray:
        rows, total = [], self._total // HOP
        while self.frames < total:
            left = total - self.frames
            count = min(self.steps * STACK, left)
            rows.append(self._step(count, min(self.ahead * STACK, left - count)))
        return np.concatenate(rows) if rows else self._nothing()

    def _step(self, count: int, ahead: int) -> np.ndarray:
        start = self.frames * HOP - FFT // 2 - self._base
        size = (count + ahead - 1) * HOP + FFT
        sound = self._sound[start:start + size]
        if len(sound) < size:
            sound = np.pad(sound, (0, size - len(sound)))
        context = self._memory.context() if self._memory else np.zeros((0, WIDTH), np.float32)
        logits, frames, silence = self.model.run(["logits", "embeds", "silence"], {
            "frontend/preemphasized": sound[None], "chunk_mel_length": np.array(count + ahead, np.int64),
            "context_embeds": context[None], "context_length": np.array(len(context), np.int64)})
        if self._memory is None:
            self._memory = VoiceMemory(self.recent, self.period, silence.astype(np.float32))
        activity = 1 / (1 + np.exp(-np.clip(logits[0], -30, 30)))
        steps = activity[:len(activity) // STACK * STACK].reshape(-1, STACK, VOICES).mean(1)
        first = len(context) * STACK
        rows = activity[first:first + count]
        self._memory.add(frames[0], steps, math.ceil(count / STACK))
        self.frames += count
        used = self.frames * HOP - FFT // 2 - self._base
        self._sound, self._base = self._sound[used:], self._base + used
        return rows
