"""The shared speech adapter for raw transcription and natural dictation."""

from __future__ import annotations

import base64
import binascii
import tempfile
from collections.abc import Callable
from pathlib import Path
from time import perf_counter
from typing import Any

from .contract import Audio, SpeechOptions, SpeechResult
from .hoard_link.agentkit import AppError
from .hoard_link.paths import is_inside, unsafe_file
from .resident_stt import ResidentSpeech, ResidentUnavailable

MAX_AUDIO_BYTES = 12 * 1024 * 1024
TIMEOUT_S = 45.0
RESIDENT_WAIT_S = 6.0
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


def _decode_upload(audio: Audio) -> tuple[bytes, str]:
    suffix = MIME_SUFFIX.get(audio.mime_type.partition(";")[0].strip().lower())
    if suffix is None:
        raise _invalid_audio("Unsupported audio type. Use WAV, WebM, Ogg, MP3, M4A, AAC or FLAC.")
    try:
        content = base64.b64decode(audio.data_base64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise _invalid_audio("Audio must be plain base64.") from exc
    if not 0 < len(content) <= MAX_AUDIO_BYTES:
        raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
    return content, suffix


def _readable_file(path: str, private_audio_root: Path | None) -> Path:
    file = Path(path)
    if not file.is_absolute() or file.suffix.lower() not in MIME_SUFFIX.values():
        raise _invalid_audio("Provide an absolute path to a supported audio file.")
    if private_audio_root is not None and is_inside(file, private_audio_root):
        raise AppError(
            "profile_private_audio", "Local transcription cannot read private voice profile files.", status=403,
            details={"details": {"message_es": "La transcripción local no puede leer ficheros privados de perfiles de voz."}},
        )
    if unsafe_file(file, lang="en"):
        raise _invalid_audio("The audio file must be a readable file outside protected directories.")
    try:
        if not file.is_file() or not 0 < file.stat().st_size <= MAX_AUDIO_BYTES:
            raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
    except OSError as exc:
        raise _invalid_audio("The audio file cannot be read.") from exc
    return file


def _hints(options: SpeechOptions, initial_prompt: str) -> tuple[str, str]:
    hints = [term.strip() for term in options.vocabulary]
    for key in ("contacts", "accounts"):
        records = options.context.get(key)
        if isinstance(records, list):
            hints.extend(
                record["name"].strip() for record in records
                if isinstance(record, dict) and isinstance(record.get("name"), str)
            )
    hints.extend(term.strip() for term in initial_prompt.split(","))
    hotwords = ", ".join(dict.fromkeys(term for term in hints if term))[:1000]
    return initial_prompt or hotwords, hotwords


def require_text(result: SpeechResult) -> str:
    if not result.text.strip():
        raise AppError("no_speech", "No speech detected. Try again or type your dictation.", status=422)
    if len(result.text) > 20_000:
        raise AppError("transcript_too_long", "The transcript is longer than 20,000 characters.", status=422)
    return result.text


class SpeechTranscription:
    def __init__(
        self, resident: ResidentSpeech | None, common: Transcriber | None,
        *, cancel_common: Callable[[str], Any] | None = None, private_audio_root: Path | None = None,
    ):
        self.resident = resident
        self.common = common
        self.cancel_common = cancel_common
        self.private_audio_root = private_audio_root

    def upload(self, audio: Audio, options: SpeechOptions, **settings) -> SpeechResult:
        content, suffix = _decode_upload(audio)
        return self._recognize(content, suffix, options, **settings)

    def file(self, path: str, options: SpeechOptions, **settings) -> SpeechResult:
        file = _readable_file(path, self.private_audio_root)
        return self._recognize(file, file.suffix, options, **settings)

    def _common(self, path, arguments):
        assert self.common is not None
        result = self.common(str(path), **arguments)
        if self.cancel_common and result.get("job_id") and (result.get("kind") == "timeout" or result.get("still_running")):
            self.cancel_common(result["job_id"])
        return result

    def _recognize(self, source, suffix, options, *, initial_prompt="", vad=True, fallback=True, timeout_s=TIMEOUT_S):
        start = perf_counter()
        language = options.language.partition("-")[0].partition("_")[0].lower()
        prompt, hotwords = _hints(options, initial_prompt)
        cause = "resident_disabled"
        if self.resident is not None and self.resident.enabled:
            try:
                if isinstance(source, Path):
                    with source.open("rb") as stream:
                        content = stream.read(MAX_AUDIO_BYTES + 1)
                    if not 0 < len(content) <= MAX_AUDIO_BYTES:
                        raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
                else:
                    content = source
                text, spoken, duration = self.resident.recognize(
                    content, language=language, prompt=prompt, hotwords=hotwords, vad=vad,
                    timeout=min(RESIDENT_WAIT_S, timeout_s / 2 if fallback else timeout_s),
                )
                return SpeechResult(text=text, language=spoken, duration_s=duration,
                                    ms=(perf_counter() - start) * 1000, engine="faster-whisper")
            except OSError as exc:
                raise _invalid_audio("The audio file cannot be read.") from exc
            except ResidentUnavailable as exc:
                cause = str(exc)
        if fallback and self.common is not None:
            remaining = max(0.5, timeout_s - (perf_counter() - start))
            arguments = dict(language=language, initial_prompt=prompt, word_timestamps=False,
                             timeout_s=remaining, local_fallback=False)
            if not vad:
                arguments["vad"] = False
            if isinstance(source, Path):
                result = self._common(source, arguments)
            else:
                with tempfile.TemporaryDirectory(prefix="cyrano-dictation-") as folder:
                    upload = Path(folder) / f"utterance{suffix}"
                    upload.write_bytes(source)
                    result = self._common(upload, arguments)
            if result.get("ok"):
                return SpeechResult(text=result.get("text") or "", language=result.get("language") or language,
                                    duration_s=result.get("duration_s"), ms=(perf_counter() - start) * 1000,
                                    engine="family")
            cause = result.get("kind", "unknown")
        raise AppError("transcription_unavailable", "Transcription is unavailable. Type your dictation.",
                       status=503, details={"cause": cause})
