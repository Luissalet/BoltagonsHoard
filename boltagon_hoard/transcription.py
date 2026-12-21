"""The shared speech adapter for raw transcription and natural dictation."""

from __future__ import annotations

import base64
import binascii
import io
import tempfile
import wave
from collections.abc import Callable, Iterable
from pathlib import Path
from time import monotonic, perf_counter
from typing import Any

from .contract import Audio, SpeechOptions, SpeechResult, SpeechTrace, SpeechWord, TimedSpeechResult
from .hoard_link.agentkit import AppError
from .hoard_link.paths import is_inside, unsafe_file
from .processor_stt import ENGINE as PROCESSOR_ENGINE, MODEL as PROCESSOR_MODEL
from .processor_stt import ProcessorSpeech, ProcessorUnavailable, language_of
from .resident_stt import ResidentAttempt, ResidentSpeech, ResidentUnavailable

MAX_AUDIO_BYTES = 12 * 1024 * 1024
MAX_SHORT_AUDIO_SECONDS = 30
TIMEOUT_S = 45.0
RESIDENT_WAIT_S = 6.0
# With the processor at hand, nobody waits for a GPU model that is still loading.
COLD_RESIDENT_WAIT_S = 0.5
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


def _audio_duration(source: bytes | Path, suffix: str) -> float | None:
    if suffix.lower() == ".wav":
        try:
            with wave.open(str(source) if isinstance(source, Path) else io.BytesIO(source)) as audio:
                return audio.getnframes() / audio.getframerate()
        except (wave.Error, EOFError, OSError):
            # Non-PCM WAV may still be readable by the media decoder.
            pass
    try:
        import av
    except ImportError:
        return None

    try:
        with av.open(str(source) if isinstance(source, Path) else io.BytesIO(source)) as media:
            if not media.streams.audio:
                return None
            stream = media.streams.audio[0]
            if stream.duration is not None and stream.time_base:
                return float(stream.duration * stream.time_base)
            # Live recorders can omit duration metadata in a saved WebM.
            # Read timestamps without decoding or waiting for the resident.
            first = None
            duration = None
            for packet in media.demux(stream):
                stamp = packet.pts if packet.pts is not None else packet.dts
                if stamp is None or not packet.time_base:
                    continue
                start = stamp * packet.time_base
                if first is None:
                    first = start
                end = start + (packet.duration or 0) * packet.time_base
                duration = max(duration or 0.0, float(end - first))
                if duration > MAX_SHORT_AUDIO_SECONDS:
                    break
            return duration
    except (av.error.FFmpegError, OSError, ValueError):
        # Preserve the recognizer's existing handling of malformed audio.
        return None


def _check_short_audio(source: bytes | Path, suffix: str) -> None:
    duration = _audio_duration(source, suffix)
    if duration is not None and duration > MAX_SHORT_AUDIO_SECONDS:
        limit = MAX_SHORT_AUDIO_SECONDS
        raise AppError(
            "audio_too_long",
            f"Short transcription accepts up to {limit} seconds. "
            "Use transcribe_file (POST /api/agent/transcribe_file) and poll transcribe_status.",
            status=413,
            details={
                "param": "file", "max_duration_s": limit,
                "details": {
                    "message_es": f"La transcripción rápida admite hasta {limit} segundos. "
                    "Usa transcribe_file (POST /api/agent/transcribe_file) y consulta transcribe_status.",
                },
            },
        )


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


def _names(options: SpeechOptions, initial_prompt: str, words: dict[str, str]) -> list[str]:
    hints = [*words, *(term.strip() for term in options.vocabulary)]
    for key in ("contacts", "accounts"):
        records = options.context.get(key)
        if isinstance(records, list):
            hints.extend(
                record["name"].strip() for record in records
                if isinstance(record, dict) and isinstance(record.get("name"), str)
            )
    return hints


def _hints(options: SpeechOptions, initial_prompt: str, words: dict[str, str]) -> tuple[str, str]:
    hints = [*_names(options, initial_prompt, words), *(term.strip() for term in initial_prompt.split(","))]
    hotwords = ", ".join(dict.fromkeys(term for term in hints if term))[:1000]
    prompt = add_pronunciation_hints(initial_prompt, words) if initial_prompt else hotwords
    return prompt, hotwords


def _speech_result(words, **values) -> SpeechResult:
    if words is None:
        return SpeechResult(**values)
    aligned = []
    duration = values["duration_s"]
    for item in words:
        if not isinstance(item, dict) or not isinstance(item.get("word"), str):
            continue
        try:
            word = SpeechWord(word=item["word"].strip(), start=item.get("start", item.get("start_s")),
                              end=item.get("end", item.get("end_s")), probability=item.get("probability", item.get("p")))
        except ValueError:
            # Missing or malformed provider metadata must not lose the transcript.
            continue
        if duration is not None:
            word.end = min(word.end, duration)
        if word.word and word.end - word.start >= 1e-6:
            aligned.append(word)
    return TimedSpeechResult(words=aligned, **values)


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
        processor: ProcessorSpeech | None = None,
    ):
        self.resident = resident
        self.processor = processor
        self.common = common
        self.cancel_common = cancel_common
        self.private_audio_root = private_audio_root
        self.pronunciations = pronunciations
        # Long recordings give way while a person is dictating.
        self.last_live_at = float("-inf")

    def _resident_ready(self) -> bool:
        return self.resident is not None and self.resident.enabled and self.resident.health()["state"] in ("ready", "degraded")

    def prepare(self) -> None:
        """Somebody is about to speak: have a model in memory by the time they finish."""
        if not self._resident_ready() and self.processor is not None and self.processor.available:
            try:
                self.processor.warm()
            except ProcessorUnavailable:
                pass    # the turn itself reports it

    def _on_processor(self, source, options, names, start, trace, *, words, stop) -> SpeechResult:
        assert self.processor is not None
        try:
            content = source.read_bytes() if isinstance(source, Path) else source
        except OSError as exc:
            raise _invalid_audio("The audio file cannot be read.") from exc
        started = perf_counter()
        try:
            text, aligned, duration = self.processor.recognize(content, names=names, words=words, stop=stop)
        except AppError as exc:
            if exc.code == "decoder_unavailable":
                raise ProcessorUnavailable("processor_decoder_unavailable") from exc
            raise
        end = perf_counter()
        trace.route, trace.model = "processor", PROCESSOR_MODEL
        trace.processor_ms = (end - started) * 1000
        language = options.language.partition("-")[0].partition("_")[0].lower()
        return _speech_result(aligned, text=text, language=language_of(text, language), duration_s=duration, trace=trace,
                              ms=(end - start) * 1000, engine=PROCESSOR_ENGINE, model=PROCESSOR_MODEL, gpu=None)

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
        fallback=True, timeout_s=TIMEOUT_S, streaming=False, stop=None, live_phases=None, word_timestamps=False,
        batch=False, resident_wait_s=RESIDENT_WAIT_S,
    ):
        if not batch:
            self.last_live_at = monotonic()
        if not streaming:
            _check_short_audio(source, suffix)
        language = options.language.partition("-")[0].partition("_")[0].lower()
        words = self.pronunciations(options.person_id) if options.person_id and self.pronunciations else {}
        prompt, hotwords = _hints(options, initial_prompt, words)
        processor = self.processor if self.processor is not None and self.processor.available else None
        if processor is not None and not self._resident_ready():
            resident_wait_s = min(resident_wait_s, COLD_RESIDENT_WAIT_S)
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
            attempt = ResidentAttempt(live_phases=live_phases, words=[] if word_timestamps else None)
            resident_start = perf_counter()
            trace.input_ms = (resident_start - start) * 1000
            try:
                resident_options = {"beam_size": 1, "streaming": True} if streaming else {}
                if stop is not None:
                    resident_options["stop"] = stop
                text, spoken, duration = self.resident.recognize(
                    content, language=language, prompt=prompt, hotwords=hotwords, vad=vad, attempt=attempt,
                    timeout=min(resident_wait_s, timeout_s / 2 if fallback else timeout_s),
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
                return _speech_result(attempt.words, text=text, language=spoken, duration_s=duration, trace=trace,
                                    ms=(end - start) * 1000, engine="faster-whisper",
                                    model=trace.model, gpu=trace.gpu)
        trace.fallback_reason = cause
        if processor is not None:
            try:
                return self._on_processor(source, options, _names(options, initial_prompt, words), start, trace,
                                          words=word_timestamps, stop=stop)
            except ProcessorUnavailable as exc:
                if stop is not None and stop.is_set():
                    raise AppError("transcription_unavailable", "A newer request replaced this one.", status=503) from exc
                trace.fallback_reason = f"{cause}, {exc}"
        if fallback and self.common is not None:
            family_start = perf_counter()
            remaining = max(0.5, timeout_s - (family_start - start))
            arguments = dict(language=language, initial_prompt=prompt, word_timestamps=word_timestamps,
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
                aligned = None
                if word_timestamps:
                    aligned = [w for s in result.get("segments") or [] if isinstance(s, dict)
                               for w in s.get("words") or []]
                return _speech_result(aligned, text=result.get("text") or "", language=result.get("language") or language,
                                    duration_s=result.get("duration_s"), ms=(end - start) * 1000,
                                    engine="family", trace=trace)
            cause = result.get("cause", result.get("kind", "unknown"))
            details = {key: result[key] for key in (
                "kind", "provider", "outcome_unknown", "job_id", "request_id", "tool", "reconcile_action",
            ) if result.get(key) is not None}
        diagnostics = {"cause": cause, **details, "trace": trace.model_dump()}
        raise AppError("transcription_unavailable", "Transcription is unavailable. Type your dictation.",
                       status=503, details={**diagnostics, "details": diagnostics})
