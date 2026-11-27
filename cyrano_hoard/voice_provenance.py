"""Versioned provenance for generated profile audio, independent of voice engines."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

import numpy as np

VERSION = "cyrano.voice-provenance/v1"
WATERMARK = "pcm-lsb/v1"


def provenance() -> dict:
    return {"version": VERSION, "generated": True, "source": "voice_profile", "watermark": WATERMARK}


# The code contains no speaker, profile, caller or utterance data.
_CODE = bytes((value >> shift) & 1 for value in sha256(VERSION.encode()).digest()[:12]
              for shift in range(7, -1, -1))
MARK_FRAMES = len(_CODE)
_PERIOD = np.frombuffer(_CODE, dtype=np.uint8)
_LOW_BIT = bytes(value & 1 for value in range(256))
_COMMENT = f"Generated audio / Audio generado; {VERSION}; {WATERMARK}".encode("ascii") + b"\0"


def _chunk(name: bytes, content: bytes) -> bytes:
    return name + pack("<I", len(content)) + content + b"\0" * (len(content) % 2)


_INFO = b"INFO" + _chunk(b"ICMT", _COMMENT)
_FOOTER = _chunk(b"LIST", _INFO)


def mark_pcm(pcm: bytes, offset_frames: int = 0) -> bytes:
    """Carry one phase across consecutive mono PCM16 chunks without buffering audio."""
    samples = np.frombuffer(pcm, dtype=np.uint8).copy()
    low = samples[::2]
    phase = offset_frames % MARK_FRAMES
    low &= 254
    low |= np.resize(_PERIOD, len(low) + phase)[phase:]
    return samples.tobytes()


def detect_pcm(pcm: bytes) -> bool:
    # Search all phases so a lossless crop need not start at a marker boundary.
    return _CODE in pcm[::2].translate(_LOW_BIT)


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
            detected = detected or detect_pcm(chunk.tobytes())
        elif name == b"LIST" and chunk[:4] == b"INFO":
            metadata = metadata or any(tag == b"ICMT" and value == _COMMENT for tag, value in _chunks(chunk[4:]))
    if not has_audio:
        raise ValueError("Expected nonempty PCM audio")
    return {"version": VERSION, "detected": detected, "metadata": provenance() if metadata else None}
