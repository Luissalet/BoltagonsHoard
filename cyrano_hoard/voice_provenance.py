"""Versioned provenance for generated profile audio, independent of voice engines."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

import numpy as np

VERSION = "cyrano.voice-provenance/v1"
WATERMARK = "pcm-spectrum/v2"


def provenance() -> dict:
    return {"version": VERSION, "generated": True, "source": "voice_profile", "watermark": WATERMARK}


# A 40 ms code spreads the fixed signature across the speech band.
# Frequencies and phases carry no speaker, profile, caller or utterance data.
_PERIODS_PER_SECOND = 25
_BINS = np.array(sorted(sorted(
    range(42, 142), key=lambda bin_: sha256(f"provenance carrier {bin_}".encode()).digest(),
)[:64]))
_PHASES = np.exp(2j * np.pi * np.array([
    int.from_bytes(sha256(f"provenance phase {bin_}".encode()).digest()[:4], "big") / 2**32
    for bin_ in _BINS
]))
_MATCH = 0.58
_FOLD_PERIODS = 8
_COMMENT = f"Generated audio / Audio generado; {VERSION}; {WATERMARK}".encode("ascii") + b"\0"


def _chunk(name: bytes, content: bytes) -> bytes:
    return name + pack("<I", len(content)) + content + b"\0" * (len(content) % 2)


_INFO = b"INFO" + _chunk(b"ICMT", _COMMENT)
_FOOTER = _chunk(b"LIST", _INFO)


def period_frames(sample_rate: int) -> int:
    return sample_rate // _PERIODS_PER_SECOND


def _supported_rate(sample_rate: int) -> bool:
    return 8_000 <= sample_rate <= 192_000 and sample_rate % _PERIODS_PER_SECOND == 0


@lru_cache(maxsize=8)
def _pattern(sample_rate: int) -> np.ndarray:
    frames = period_frames(sample_rate)
    spectrum = np.zeros(frames // 2 + 1, dtype=np.complex128)
    spectrum[_BINS] = _PHASES
    pattern = np.fft.irfft(spectrum, n=frames)
    return pattern / np.sqrt(np.mean(pattern**2))


def mark_pcm(pcm: bytes, offset_frames: int = 0, *, sample_rate: int = 24_000) -> bytes:
    """Add the phase-continuous code before publishing or persisting a PCM block."""
    if not _supported_rate(sample_rate):
        raise ValueError("Unsupported watermark sample rate")
    samples = np.frombuffer(pcm, dtype="<i2").astype(float)
    pattern = _pattern(sample_rate)
    phase = offset_frames % len(pattern)
    code = np.resize(pattern, len(samples) + phase)[phase:]
    strength = np.clip(50 + abs(samples) * 0.018, 50, 180)
    marked = np.rint(samples + code * strength)
    return np.clip(marked, -32768, 32767).astype("<i2").tobytes()


def _detect_pcm_blocks(blocks: Iterable[bytes | memoryview], sample_rate: int) -> bool:
    frames = period_frames(sample_rate)
    spectrum = np.zeros(frames // 2 + 1, dtype=np.complex128)
    # Fold repetitions to suppress speech and scan circular delays to recover crop alignment.
    # Normalising each cross-spectrum phase makes the comparison insensitive to gain.
    def matches(periods: np.ndarray) -> bool:
        folded = periods.mean(axis=0)
        if not folded.any():
            return False
        cross = np.fft.rfft(folded)[_BINS] * _PHASES.conj()
        spectrum[_BINS] = cross / np.maximum(abs(cross), 1)
        peak = np.fft.irfft(spectrum, n=frames).max() * frames / (2 * len(_BINS))
        return peak >= _MATCH

    half = _FOLD_PERIODS // 2
    for block in blocks:
        if len(block) % 2:
            return False
        samples = np.frombuffer(block, dtype="<i2")
        usable = len(samples) // frames * frames
        if not usable:
            continue
        periods = samples[:usable].reshape(-1, frames)
        if matches(periods):
            return True
        if len(periods) > half:
            # A loud phoneme in one part of a window can mask quieter marked periods.
            for start in range(0, len(periods) - half + 1, half // 2):
                if matches(periods[start:start + half]):
                    return True
    return False


def detect_pcm(pcm: bytes | memoryview, *, sample_rate: int = 24_000) -> bool:
    if not _supported_rate(sample_rate):
        return False
    span = 2 * _FOLD_PERIODS * period_frames(sample_rate)
    samples = memoryview(pcm)
    blocks = (samples[start:start + span] for start in range(0, len(samples), span))
    return _detect_pcm_blocks(blocks, sample_rate)


def detect_pcm_reader(read_frames: Callable[[int], bytes], *, sample_rate: int) -> bool:
    """Search a PCM reader through EOF in the same windows as the download detector."""
    if not _supported_rate(sample_rate):
        return False
    span = _FOLD_PERIODS * period_frames(sample_rate)
    return _detect_pcm_blocks(iter(lambda: read_frames(span), b""), sample_rate)


def add_wav_metadata(path: Path) -> None:
    """Append a standard RIFF INFO comment after the PCM data and extend RIFF."""
    with path.open("r+b") as wav:
        wav.seek(0, 2)
        wav.write(_FOOTER)
        size = wav.tell()
        wav.seek(4)
        wav.write(pack("<I", size - 8))


def has_cached_metadata(path: Path) -> bool:
    """Check the canonical footer emitted by this writer on private cache entries."""
    with path.open("rb") as wav:
        if wav.seek(0, 2) < len(_FOOTER):
            return False
        wav.seek(-len(_FOOTER), 2)
        return wav.read() == _FOOTER


def _chunks(data: memoryview):
    position = 0
    while position < len(data):
        if position + 8 > len(data):
            raise ValueError("Incomplete RIFF chunk")
        name, size = unpack_from("<4sI", data, position)
        start = position + 8
        end = start + size
        position = end + size % 2
        if position > len(data):
            raise ValueError("Incomplete RIFF chunk")
        yield name, data[start:end]


def detect_wav(wav: bytes) -> dict:
    """Report PCM detection separately from the WAV's declared metadata."""
    if len(wav) < 12 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError("Expected RIFF/WAVE")
    end = unpack_from("<I", wav, 4)[0] + 8
    if not 12 <= end <= len(wav):
        raise ValueError("Incomplete RIFF file")
    supported, detected, metadata, has_audio = False, False, False, False
    for name, chunk in _chunks(memoryview(wav)[12:end]):
        if name == b"fmt ":
            if len(chunk) < 16:
                raise ValueError("Incomplete WAV format")
            codec, channels, rate, _, align, width = unpack_from("<HHIIHH", chunk)
            supported = codec == 1 and channels == 1 and width == 16 and align == 2 and rate > 0
        elif name == b"data":
            if not supported or len(chunk) % 2:
                raise ValueError("Expected mono PCM16 WAV")
            has_audio = has_audio or bool(chunk)
            detected = detected or detect_pcm(chunk, sample_rate=rate)
        elif name == b"LIST" and chunk[:4] == b"INFO":
            metadata = metadata or any(tag == b"ICMT" and value == _COMMENT for tag, value in _chunks(chunk[4:]))
    if not has_audio:
        raise ValueError("Expected nonempty PCM audio")
    return {"version": VERSION, "detected": detected, "metadata": provenance() if metadata else None}
