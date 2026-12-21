"""The shape of a recording, to draw it: the loudest sample of each short step, kept next to the recording."""

from __future__ import annotations

import json
import math
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .hoard_link.atomic import write_text_atomic
from .hoard_link.media.ffmpeg import FFmpeg

STEP_MS = 40
MAX_PEAKS = 12_000
VERSION = 1


def _read(path: Path) -> tuple[float, int, list[int]]:
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2:
            raise wave.Error("only 16-bit sound is read here")
        rate, channels, frames = audio.getframerate(), audio.getnchannels(), audio.getnframes()
        seconds = frames / rate
        step_ms = max(STEP_MS, math.ceil(seconds * 1000 / MAX_PEAKS / 10) * 10)
        size = max(1, rate * step_ms // 1000)
        found: list[np.ndarray] = []
        while data := audio.readframes(size * 512):
            samples = np.abs(np.frombuffer(data, dtype="<i2").astype(np.int32))[::channels]
            whole = samples.size // size * size
            if whole:
                found.append(samples[:whole].reshape(-1, size).max(axis=1))
            if whole < samples.size:
                found.append(samples[whole:].max(keepdims=True))
    peaks = np.concatenate(found) if found else np.zeros(1)
    # A knock or a laugh must not flatten the voices of the rest.
    top = max(1.0, float(np.percentile(peaks, 99.5)))
    return seconds, step_ms, np.clip(np.sqrt(peaks / top) * 100, 0, 100).round().astype(int).tolist()


def shape(path: Path, folder: Path, name: str) -> dict:
    """``{seconds, step_ms, peaks}`` with peaks from 0 to 100. Worked out once per version of the recording."""
    info = path.stat()
    stamp = [VERSION, info.st_size, int(info.st_mtime)]
    kept = folder / f"{name}.peaks.json"
    try:
        saved = json.loads(kept.read_text(encoding="utf-8"))
        if saved["stamp"] == stamp:
            return {key: saved[key] for key in ("seconds", "step_ms", "peaks")}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        seconds, step_ms, peaks = _read(path)
    except (wave.Error, EOFError):
        with TemporaryDirectory(prefix="boltagon-shape-") as work:
            plain = Path(work) / "sound.wav"
            FFmpeg().run(["-i", str(path), "-vn", "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", str(plain)])
            seconds, step_ms, peaks = _read(plain)
    result = {"seconds": round(seconds, 3), "step_ms": step_ms, "peaks": peaks}
    folder.mkdir(parents=True, exist_ok=True)
    write_text_atomic(kept, json.dumps({"stamp": stamp, **result}, separators=(",", ":")))
    return result
