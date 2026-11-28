"""The shared speech adapter for raw transcription and natural dictation."""

from __future__ import annotations

import base64
import binascii
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from time import perf_counter
from typing import Any

from .contract import Audio, SpeechOptions, SpeechResult, SpeechTrace
from .hoard_link.agentkit import AppError
from .hoard_link.paths import is_inside, unsafe_file
from .resident_stt import ResidentAttempt, ResidentSpeech, ResidentUnavailable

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


def _upload_suffix(mime_type: str) -> str:
    suffix = MIME_SUFFIX.get(mime_type.partition(";")[0].strip().lower())
    if suffix is None:
        raise _invalid_audio("Unsupported audio type. Use WAV, WebM, Ogg, MP3, M4A, AAC or FLAC.")
    return suffix


def _validate_upload(content: bytes) -> bytes:
    if not 0 < len(content) <= MAX_AUDIO_BYTES:
        raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
    return content


def _decode_upload(audio: Audio) -> tuple[bytes, str]:
    suffix = _upload_suffix(audio.mime_type)
    try:
        content = base64.b64decode(audio.data_base64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise _invalid_audio("Audio must be plain base64.") from exc
    return _validate_upload(content), suffix


def reject_private_audio(path: str | Path, private_audio_root: Path | None) -> None:
    if private_audio_root is not None and is_inside(path, private_audio_root):
        raise AppError(
            "profile_private_audio", "Local transcription cannot read private voice profile files.", status=403,
            details={"details": {"message_es": "La transcripción local no puede leer ficheros privados de perfiles de voz."}},
        )


def _readable_file(path: str, private_audio_root: Path | None) -> Path:
    file = Path(path)
    if not file.is_absolute() or file.suffix.lower() not in MIME_SUFFIX.values():
        raise _invalid_audio("Provide an absolute path to a supported audio file.")
    reject_private_audio(file, private_audio_root)
    if unsafe_file(file, lang="en"):
        raise _invalid_audio("The audio file must be a readable file outside protected directories.")
    try:
        if not file.is_file() or not 0 < file.stat().st_size <= MAX_AUDIO_BYTES:
            raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
    except OSError as exc:
        raise _invalid_audio("The audio file cannot be read.") from exc
    return file


def add_pronunciation_hints(prompt: str, terms: Iterable[str]) -> str:
    remaining = 1000 - len(prompt)
    for term in dict.fromkeys(terms):
        if not term or len(term) + (2 if prompt else 0) > remaining:
            continue
        if prompt:
            prompt += ", "
            remaining -= 2
        prompt += term
        remaining -= len(term)
    return prompt


def _hints(options: SpeechOptions, initial_prompt: str, words: dict[str, str]) -> tuple[str, str]:
    hints = [*words, *(term.strip() for term in options.vocabulary)]
    for key in ("contacts", "accounts"):
        records = options.context.get(key)
        if isinstance(records, list):
            hints.extend(
                record["name"].strip() for record in records
                if isinstance(record, dict) and isinstance(record.get("name"), str)
            )
    hints.extend(term.strip() for term in initial_prompt.split(","))
    hotwords = ", ".join(dict.fromkeys(term for term in hints if term))[:1000]
    prompt = add_pronunciation_hints(initial_prompt, words) if initial_prompt else hotwords
    return prompt, hotwords


def require_text(result: SpeechResult) -> str:
    if not result.text.strip():
        raise AppError("no_speech", "No speech detected. Try again or type your dictation.", status=422,
                       details={"trace": result.trace.model_dump()})
    if len(result.text) > 20_000:
        raise AppError("transcript_too_long", "The transcript is longer than 20,000 characters.", status=422)
    return result.text


class SpeechTranscription:
    def __init__(
        self, resident: ResidentSpeech | None, common: Transcriber | None,
        *, cancel_common: Callable[[str], Any] | None = None, private_audio_root: Path | None = None,
        pronunciations: Callable[[str | None], dict[str, str]] | None = None,
    ):
        self.resident = resident
        self.common = common
        self.cancel_common = cancel_common
        self.private_audio_root = private_audio_root
        self.pronunciations = pronunciations

    def audio_bytes(self, content: bytes, suffix: str, options: SpeechOptions, **settings) -> SpeechResult:
        return self._recognize(content, suffix, options, start=perf_counter(), **settings)

    def upload(self, audio: Audio, options: SpeechOptions, **settings) -> SpeechResult:
        start = perf_counter()
        content, suffix = _decode_upload(audio)
        return self._recognize(content, suffix, options, start=start, **settings)

    def upload_bytes(self, content: bytes, mime_type: str, options: SpeechOptions, **settings) -> SpeechResult:
        start = perf_counter()
        suffix = _upload_suffix(mime_type)
        return self._recognize(_validate_upload(content), suffix, options, start=start, **settings)

    def file(self, path: str, options: SpeechOptions, **settings) -> SpeechResult:
        start = perf_counter()
        file = _readable_file(path, self.private_audio_root)
        return self._recognize(file, file.suffix, options, start=start, **settings)

    def _common(self, path, arguments):
        assert self.common is not None
        result = self.common(str(path), **arguments)
        if self.cancel_common and result.get("job_id") and (
            result.get("still_running") or (result.get("kind") == "timeout" and not result.get("outcome_unknown"))
        ):
            self.cancel_common(result["job_id"])
        return result

    def _recognize(
        self, source, suffix, options, *, start, initial_prompt="", vad=True,
        fallback=True, timeout_s=TIMEOUT_S, streaming=False, stop=None, live_phases=None,
    ):
        language = options.language.partition("-")[0].partition("_")[0].lower()
        words = self.pronunciations(options.person_id) if options.person_id and self.pronunciations else {}
        prompt, hotwords = _hints(options, initial_prompt, words)
        cause = "resident_disabled"
        details = {}
        trace = SpeechTrace(route="unavailable", input_ms=(perf_counter() - start) * 1000)
        if self.resident is not None and self.resident.enabled:
            try:
                if isinstance(source, Path):
                    with source.open("rb") as stream:
                        content = stream.read(MAX_AUDIO_BYTES + 1)
                    if not 0 < len(content) <= MAX_AUDIO_BYTES:
                        raise _invalid_audio("Audio must contain between 1 byte and 12 MiB.")
                else:
                    content = source
            except OSError as exc:
                raise _invalid_audio("The audio file cannot be read.") from exc
            attempt = ResidentAttempt(live_phases=live_phases)
            resident_start = perf_counter()
            trace.input_ms = (resident_start - start) * 1000
            try:
                resident_options = {"beam_size": 1, "streaming": True} if streaming else {}
                if stop is not None:
                    resident_options["stop"] = stop
                text, spoken, duration = self.resident.recognize(
                    content, language=language, prompt=prompt, hotwords=hotwords, vad=vad, attempt=attempt,
                    timeout=min(RESIDENT_WAIT_S, timeout_s / 2 if fallback else timeout_s),
                    **resident_options,
                )
            except ResidentUnavailable as exc:
                cause = str(exc)
            else:
                trace.route = "resident"
                trace.model = attempt.model
                trace.gpu = self.resident.gpu
                trace.fallback_reason = attempt.fallback_reason
            end = perf_counter()
            elapsed_ms = (end - resident_start) * 1000
            trace.queue_ms = elapsed_ms if cause == "resident_queue_timeout" else attempt.queue_ms
            if trace.queue_ms is not None:
                trace.resident_ms = max(0.0, elapsed_ms - trace.queue_ms)
            if trace.route == "resident":
                return SpeechResult(text=text, language=spoken, duration_s=duration, trace=trace,
                                    ms=(end - start) * 1000, engine="faster-whisper",
                                    model=trace.model, gpu=trace.gpu)
        trace.fallback_reason = cause
        if fallback and self.common is not None:
            family_start = perf_counter()
            remaining = max(0.5, timeout_s - (family_start - start))
            arguments = dict(language=language, initial_prompt=prompt, word_timestamps=False,
                             timeout_s=remaining, local_fallback=False)
            if not vad:
                arguments["vad"] = False
            if isinstance(source, Path):
                result = self._common(source, arguments)
            else:
                with tempfile.TemporaryDirectory(prefix="boltagon-dictation-") as folder:
                    upload = Path(folder) / f"utterance{suffix}"
                    upload.write_bytes(source)
                    result = self._common(upload, arguments)
            end = perf_counter()
            trace.family_ms = (end - family_start) * 1000
            if result.get("ok"):
                trace.route = "family"
                return SpeechResult(text=result.get("text") or "", language=result.get("language") or language,
                                    duration_s=result.get("duration_s"), ms=(end - start) * 1000,
                                    engine="family", trace=trace)
            cause = result.get("cause", result.get("kind", "unknown"))
            details = {key: result[key] for key in (
                "kind", "provider", "outcome_unknown", "job_id", "request_id", "tool", "reconcile_action",
            ) if result.get(key) is not None}
        diagnostics = {"cause": cause, **details, "trace": trace.model_dump()}
        raise AppError("transcription_unavailable", "Transcription is unavailable. Type your dictation.",
                       status=503, details={**diagnostics, "details": diagnostics})
