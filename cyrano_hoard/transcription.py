"""Send local audio to the shared transcription owner."""

from __future__ import annotations

import base64
import binascii
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .contract import Audio, DictationOptions
from .hoard_link import fam_media
from .hoard_link.agentkit import AppError
from .hoard_link.paths import unsafe_file

MAX_AUDIO_BYTES = 12 * 1024 * 1024
TIMEOUT_S = 45
MIME_SUFFIX = {
    "audio/aac": ".aac",
    "audio/flac": ".flac",
    "audio/m4a": ".m4a",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-m4a": ".m4a",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}
Transcriber = Callable[..., dict[str, Any]]


def _invalid_audio(message: str) -> AppError:
    return AppError("invalid_audio", message, status=422)


def transcribe_upload(audio: Audio, options: DictationOptions, transcriber: Transcriber) -> str:
    suffix = MIME_SUFFIX.get(audio.mime_type.partition(";")[0].strip().lower())
    if suffix is None:
        raise _invalid_audio("Unsupported audio type. Use WAV, WebM, Ogg, MP3, M4A, AAC or FLAC.")
    try:
        content = base64.b64decode(audio.data_base64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise _invalid_audio("Audio must be plain base64.") from exc
    if not 0 < len(content) <= MAX_AUDIO_BYTES:
        raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
    with tempfile.TemporaryDirectory(prefix="cyrano-dictation-") as folder:
        path = Path(folder) / f"utterance{suffix}"
        path.write_bytes(content)
        return _transcribe(path, options, transcriber)


def transcribe_file(path: str, options: DictationOptions, transcriber: Transcriber) -> str:
    file = Path(path)
    allowed_suffixes = set(MIME_SUFFIX.values())
    if not file.is_absolute() or file.suffix.lower() not in allowed_suffixes:
        raise _invalid_audio("Provide an absolute path to a supported audio file.")
    if unsafe_file(file, lang="en"):
        raise _invalid_audio("The audio file must be a readable file outside protected directories.")
    try:
        if not file.is_file() or not 0 < file.stat().st_size <= MAX_AUDIO_BYTES:
            raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
    except OSError as exc:
        raise _invalid_audio("The audio file cannot be read.") from exc
    return _transcribe(file, options, transcriber)


def _transcribe(path: Path, options: DictationOptions, transcriber: Transcriber) -> str:
    hints = [term.strip() for term in options.vocabulary]
    for key in ("contacts", "accounts"):
        records = options.context.get(key)
        if isinstance(records, list):
            hints.extend(
                record["name"].strip() for record in records
                if isinstance(record, dict) and isinstance(record.get("name"), str)
            )
    prompt = ", ".join(dict.fromkeys(term for term in hints if term))[:1000]
    language = options.language.partition("-")[0].partition("_")[0].lower()
    result = transcriber(
        str(path), language=language, initial_prompt=prompt,
        word_timestamps=False, timeout_s=TIMEOUT_S, local_fallback=False,
    )
    if not result.get("ok"):
        if result.get("kind") == "timeout" and result.get("job_id") and transcriber is fam_media.transcribe:
            fam_media.transcribe_cancel(result["job_id"])
        raise AppError(
            "transcription_unavailable", "Transcription is unavailable. Type your dictation.",
            status=503, details={"cause": result.get("kind", "unknown")},
        )
    text = result.get("text")
    if not isinstance(text, str) or not text.strip():
        raise AppError("no_speech", "No speech detected. Try again or type your dictation.", status=422)
    if len(text) > 20_000:
        raise AppError("transcript_too_long", "The transcript is longer than 20,000 characters.", status=422)
    return text
