"""Compatibility HTTP endpoints and discovery for local audio clients."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import PurePath, PureWindowsPath
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from pydantic import Field, ValidationError
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from .contract import SpeechOptions, WireModel
from .hoard_link.agentkit import AppError
from .transcription import MAX_AUDIO_BYTES, MAX_SHORT_AUDIO_SECONDS, MIME_SUFFIX, TIMEOUT_S, SpeechTranscription
from .voice import ResidentVoice, VoiceError
from .voice_api import LANGUAGES, MAX_VOICE_TEXT_CHARS, MAX_VOICE_SPEED, MIN_VOICE_SPEED, WAIT_S, as_app_error
from .voice_engine import VoiceSettings

CAPABILITIES_PATH = "/.well-known/audio-capabilities.json"
TRANSCRIPTIONS_PATH = "/v1/audio/transcriptions"
SPEECH_PATH = "/v1/audio/speech"
TRANSCRIPTION_MODEL = "whisper-1"
SPEECH_MODEL = "tts-1"
TRANSCRIPTION_FORMATS = ("json", "text")
VOICE_FORMAT = "wav"
VOICE_LANGUAGES = ("es", "es-ES", "en", "en-GB", "en-US")
# Leave bounded room for form fields and multipart headers in addition to the audio.
MAX_MULTIPART_BYTES = MAX_AUDIO_BYTES + 64 * 1024
SUFFIX_MIME = {suffix: mime for mime, suffix in MIME_SUFFIX.items()}
SUFFIX_MIME[".mpga"] = "audio/mpeg"


class TranscriptionForm(WireModel):
    model: Literal["whisper-1"]
    language: str = Field(default="auto", pattern=r"^(?:auto|[a-zA-Z]{2})$")
    prompt: str = Field(default="", max_length=1000)
    response_format: Literal["json", "text"] = "json"


class SpeechBody(WireModel):
    model: str = Field(min_length=1, max_length=128)
    input: str = Field(min_length=1, max_length=MAX_VOICE_TEXT_CHARS)
    voice: str = Field(min_length=1, max_length=128)
    response_format: Literal["wav"] = VOICE_FORMAT
    speed: float = Field(default=1.0, ge=MIN_VOICE_SPEED, le=MAX_VOICE_SPEED, allow_inf_nan=False)
    language: str = Field(default="es-ES", min_length=2, max_length=5)


class AudioTooLarge(MultiPartException):
    pass


class AudioRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except (RequestValidationError, ValidationError) as exc:
                issue = exc.errors()[0]
                parts = issue["loc"]
                param = str(parts[-1]) if parts and (parts[0] != "body" or len(parts) > 1) else None
                error = AppError("invalid_arguments", issue["msg"], status=400, details={"param": param})
            except AppError as exc:
                error = exc
            return JSONResponse(
                {"error": {"message": error.message, "code": error.code, "param": error.details.get("param"),
                           "type": "invalid_request_error" if error.status < 500 else "server_error"}},
                status_code=error.status,
            )

        return handle


def _file_too_large() -> AppError:
    return AppError("audio_too_large", "Audio must be at most 12 MiB.", status=413, details={"param": "file"})


async def _limited_multipart(request: Request) -> AsyncIterator[bytes]:
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_MULTIPART_BYTES:
            # The parser closes any spooled files when this exception escapes its input stream.
            raise AudioTooLarge("Multipart body is too large.")
        yield chunk


async def _read_transcription(request: Request) -> tuple[TranscriptionForm, bytes, str]:
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "multipart/form-data":
        raise AppError("invalid_content_type", "Use multipart/form-data.", status=415)
    if (length := request.headers.get("content-length", "")).isdigit() and int(length) > MAX_MULTIPART_BYTES:
        raise _file_too_large()
    parser = MultiPartParser(request.headers, _limited_multipart(request), max_files=1, max_fields=4,
                             max_part_size=16 * 1024)
    form = None
    try:
        form = await parser.parse()
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise AppError("missing_file", "Provide an audio file.", status=400, details={"param": "file"})
        fields = {key: value for key, value in form.multi_items() if key != "file"}
        if len(form.multi_items()) != len(fields) + 1:
            raise AppError("duplicate_field", "Provide each multipart field once.", status=400)
        args = TranscriptionForm.model_validate(fields)
        content = await file.read(MAX_AUDIO_BYTES + 1)
        if len(content) > MAX_AUDIO_BYTES:
            raise _file_too_large()
        mime = (file.content_type or "").partition(";")[0].strip().lower()
        if mime not in MIME_SUFFIX:
            mime = SUFFIX_MIME.get(PurePath(file.filename or "").suffix.lower(), mime)
        return args, content, mime
    except AudioTooLarge as exc:
        raise _file_too_large() from exc
    except (MultiPartException, MultipartParseError) as exc:
        raise AppError("invalid_multipart", "Provide one file and valid multipart fields.", status=400) from exc
    finally:
        if form is not None:
            await form.close()
        else:
            # The parser only closes these on MultiPartException. Also handle malformed input and disconnects.
            for spool in parser._files_to_close_on_error:
                spool.close()


def _wav(voice: ResidentVoice, args: SpeechBody) -> FileResponse:
    if args.model not in {SPEECH_MODEL, voice.engine_id}:
        raise AppError("model_not_found", "Use tts-1 or the configured voice engine ID.", status=400,
                       details={"param": "model"})
    language = LANGUAGES.get(args.language.lower())
    if language is None:
        raise AppError("unsupported_language", "Use es, es-ES, en, en-GB or en-US.", status=400,
                       details={"param": "language"})
    if args.voice not in (voice.voices or ("default",)):
        raise AppError("voice_unknown", "Use a voice ID from the audio capabilities document.", status=400,
                       details={"param": "voice"})
    try:
        job = voice.submit(args.input, VoiceSettings(args.voice, language, args.speed))
        result = voice.view(job, wait_s=WAIT_S)
        if result["path"] is None and result["error"] is None:
            try:
                voice.cancel(job.id)
            except VoiceError as exc:
                if exc.code not in {"voice_not_pending", "voice_job_missing"}:
                    raise
                # The job can finish between the wait and the cancellation request.
                result = voice.view(job)
            if result["path"] is None and result["error"] is None:
                raise AppError("voice_timeout", "Timed out waiting for synthesis.", status=504)
        if result["error"] is not None:
            assert job.error is not None
            raise job.error
    except VoiceError as exc:
        raise as_app_error(exc) from exc
    return FileResponse(result["path"], media_type="audio/wav", headers={"Cache-Control": "no-store"})


def audio_routes(
    speech: SpeechTranscription, voice: ResidentVoice, capabilities: Callable[[], dict],
) -> APIRouter:
    router = APIRouter(route_class=AudioRoute)

    form_schema = TranscriptionForm.model_json_schema()
    form_schema["properties"]["file"] = {"type": "string", "format": "binary"}
    form_schema["required"].insert(0, "file")

    @router.post(TRANSCRIPTIONS_PATH, openapi_extra={"requestBody": {"required": True, "content": {
        "multipart/form-data": {"schema": form_schema},
    }}})
    async def transcribe(request: Request):
        args, content, mime = await _read_transcription(request)
        result = await run_in_threadpool(
            speech.upload_bytes, content, mime, SpeechOptions(language=args.language), initial_prompt=args.prompt,
        )
        if args.response_format == "text":
            return PlainTextResponse(result.text, headers={"Cache-Control": "no-store"})
        return JSONResponse({"text": result.text}, headers={"Cache-Control": "no-store"})

    @router.post(SPEECH_PATH, response_class=FileResponse, responses={
        200: {"content": {"audio/wav": {}}, "description": "Synthesized WAV audio"},
    })
    def speak(args: SpeechBody) -> FileResponse:
        return _wav(voice, args)

    @router.get(CAPABILITIES_PATH)
    def discover() -> JSONResponse:
        return JSONResponse(capabilities(), headers={"Cache-Control": "no-store"})

    return router


def audio_capabilities(name: str, speech: SpeechTranscription, voice: ResidentVoice) -> dict:
    engines = []
    if speech.resident is not None:
        status = speech.resident.health()
        # Configured model names can be local paths. Publish the model label only.
        model = PureWindowsPath(status["model"]).name if status["model"] else None
        engines.append({"id": status["engine"], "model": model, "state": status["state"]})
    if speech.processor is not None:
        status = speech.processor.health()
        engines.append({"id": status["engine"], "model": status["model"], "state": status["state"]})
    if speech.common is not None:
        engines.append({"id": "family", "state": "configured"})
    voice_health = voice.health()
    engine = voice_health["engine_id"]
    return {
        "version": "boltagon.audio-capabilities/v1",
        "name": name,
        "urls": {"capabilities": CAPABILITIES_PATH, "health": "/api/health",
                 "transcriptions": TRANSCRIPTIONS_PATH, "speech": SPEECH_PATH,
                 "native_transcriptions": "/api/speech/transcribe", "native_speech": "/api/voice/speak",
                 "native_voice_status": "/api/voice/status"},
        "transcriptions": {
            "request_type": "multipart/form-data", "models": [TRANSCRIPTION_MODEL], "engines": engines,
            "language": {"default": "auto", "examples": ["es", "en"], "hint_format": "ISO 639-1"},
            "input_media_types": sorted(MIME_SUFFIX), "input_extensions": sorted(SUFFIX_MIME),
            "response_formats": list(TRANSCRIPTION_FORMATS), "default_response_format": "json",
            "limits": {"audio_bytes": MAX_AUDIO_BYTES, "request_bytes": MAX_MULTIPART_BYTES,
                       "duration_s": MAX_SHORT_AUDIO_SECONDS, "prompt_chars": 1000, "timeout_s": TIMEOUT_S},
        },
        "speech": {
            "request_type": "application/json", "models": [SPEECH_MODEL, engine] if engine else [SPEECH_MODEL],
            "engine": {"id": engine, "state": voice_health["state"]},
            "voices": list(voice.voices or ("default",)) if engine else [],
            "languages": list(VOICE_LANGUAGES), "default_language": "es-ES",
            "response_formats": [VOICE_FORMAT], "default_response_format": VOICE_FORMAT,
            "audio": {"media_type": "audio/wav", "sample_rate_hz": voice.sample_rate if engine else None, "channels": 1},
            "limits": {"input_chars": MAX_VOICE_TEXT_CHARS, "speed_min": MIN_VOICE_SPEED,
                       "speed_max": MAX_VOICE_SPEED, "wait_s": WAIT_S, "queue": voice.queue_limit},
        },
    }
