"""Publish the family's voice contracts while engines move to this app."""

from __future__ import annotations

import wave
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from .contract import PersonId
from .hoard_link.agentkit import AppError, Tool, ann, call_tool
from .hoard_link.tokens import check_bearer
from .hub_client import HubClient
from .longform import FileJobs
from .rules.pronunciation import InvalidSpeechMarkup
from .rules.speech import apply_pronunciations, pause_spans
from .speech_api import invalid_markup
from .hoard_link.paths import unsafe_file
from .transcription import add_pronunciation_hints, reject_private_audio
from .voice import ResidentVoice
from .voice_api import LANGUAGES
from .voice_profiles import PROFILE_PREFIX, access_denied

FILE_PROVIDER = "funes"
TTS_PROVIDER = "prospero"
NONTERMINAL = ("queued", "running")
JOB_STATES = (*NONTERMINAL, "done", "error", "cancelled")


class TranscribeFileArgs(BaseModel):
    person_id: PersonId | None = None
    path: str = Field(min_length=1, max_length=1024, description="Absolute path of a shared audio or video file.")
    language: str = Field("auto", max_length=12)
    model: str | None = Field(None, max_length=60)
    engine: Literal["auto", "whisper", "whistle"] = "auto"
    word_timestamps: bool = True
    initial_prompt: str = Field("", max_length=1000)
    vad: bool = True
    wait_s: float = Field(0, ge=0, le=150, description="Seconds to wait. With 0, return the job immediately.")


class TranscribeCancelArgs(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)


class TranscribeStatusArgs(TranscribeCancelArgs):
    wait_s: float = Field(0, ge=0, le=150)


class VoiceTtsArgs(BaseModel):
    person_id: PersonId | None = None
    text: str
    voice: str | None = Field(None, description="Saved voice by id or name, or the engine's voice id.")
    lang: str | None = None
    engine: str | None = None
    speed: float | None = Field(None, allow_inf_nan=False, description="0.5 to 2.0; 1.0 is normal.")


class _CompatibilityRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def respond(request: Request):
            try:
                return await handler(request)
            except AppError as exc:
                body = {**exc.to_dict(), "error": exc.code, "message": exc.message}
                # The native synthesis and file routes publish different error envelopes.
                if not request.url.path.endswith("/voice_tts"):
                    body = {"detail": body}
                return JSONResponse(body, status_code=exc.status)

        return respond


class VoiceGateway:
    def __init__(self, hub_client: HubClient, token: str, *, resident: ResidentVoice, voice_speak: Tool,
                 private_audio_root: Path, pronunciations: Callable[[str | None], dict[str, str]],
                 files: FileJobs | None = None):
        self.hub_client = hub_client
        self.token = token
        self.resident = resident
        self.voice_speak = voice_speak
        self.private_audio_root = private_audio_root
        self.pronunciations = pronunciations
        self.files = files

    def _call(self, app: str, tool: str, arguments: dict, timeout_s: float) -> dict:
        if not self.hub_client.available:
            raise AppError("no_hub", "No Hub configured / Sin Hub", status=503, details={"kind": "no_hub"})
        result = self.hub_client.call_app(app, tool, arguments, token=self.token, timeout_s=timeout_s)
        if result.get("ok") is False and "status" not in result:
            raise AppError("inference_failed", str(result.get("error") or "The voice engine failed"), status=502,
                           details={"kind": "inference_failed", "provider": app})
        return result

    @staticmethod
    def _job(view: dict, job_id: str | None = None) -> dict:
        if (not isinstance(view.get("job_id"), str) or not view["job_id"]
                or view.get("status") not in JOB_STATES
                or (job_id is not None and view["job_id"] != job_id)):
            raise AppError("invalid_provider_response", "Invalid transcription job from the voice provider", status=502)
        if view["status"] == "error":
            return {**view, "kind": "inference_failed"}
        return view

    def _start(self, arguments: dict, *, timeout_s: float = 8) -> dict:
        return self._job(self._call(FILE_PROVIDER, "transcribe_file", {**arguments, "wait_s": 0}, timeout_s))

    def transcribe_file(self, args: TranscribeFileArgs) -> dict:
        reject_private_audio(args.path, self.private_audio_root)
        arguments = args.model_dump(exclude={"person_id"})
        arguments["initial_prompt"] = add_pronunciation_hints(args.initial_prompt, self.pronunciations(args.person_id))
        path = Path(args.path)
        # Work that names another engine or model, or finds no local recogniser, goes to the shared service.
        if (self.files is not None and args.engine != "whistle" and not args.model and self.files.transcriber.available
                and path.is_absolute() and not unsafe_file(path, lang="en") and path.is_file()):
            job = self.files.submit(path, language=args.language, initial_prompt=arguments["initial_prompt"],
                                    vad=args.vad, word_timestamps=args.word_timestamps)
            return self.files.view(job["job_id"], args.wait_s) if args.wait_s else job
        first = self._start(arguments)
        if args.wait_s == 0 or first["status"] not in NONTERMINAL:
            return first
        try:
            return self.transcribe_status(TranscribeStatusArgs(job_id=first["job_id"], wait_s=args.wait_s))
        except AppError as exc:
            # The work is already queued. Return its id even if the optional wait failed.
            return {**first, "wait_error": exc.to_dict()}

    def transcribe_status(self, args: TranscribeStatusArgs) -> dict:
        if self.files is not None and self.files.owns(args.job_id):
            return self.files.view(args.job_id, args.wait_s)
        result = self._call(FILE_PROVIDER, "transcribe_status", args.model_dump(), args.wait_s + 3)
        return self._job(result, args.job_id)

    def transcribe_cancel(self, args: TranscribeCancelArgs) -> dict:
        if self.files is not None and self.files.owns(args.job_id):
            return self.files.cancel(args.job_id)
        arguments = {**args.model_dump(), "reason": "Cancel the requested transcription job"}
        return self._job(self._call(FILE_PROVIDER, "transcribe_cancel", arguments, 8), args.job_id)

    def voice_tts(self, args: VoiceTtsArgs) -> dict:
        voice = (args.voice or "").strip()
        if voice.startswith(PROFILE_PREFIX):
            raise access_denied()
        if not self.hub_client.available:
            raise AppError("no_hub", "No Hub configured / Sin Hub", status=503, details={"kind": "no_hub"})
        language = (args.lang or "").strip()
        engine = (args.engine or "").strip()
        health = self.resident.health()
        configured = health["state"] != "disabled" and (health["error"] or {}).get("code") != "voice_config_invalid"
        supported_voices = self.resident.voices if self.resident.voices is not None else ("default",)
        compatible = (
            configured and (not language or language.lower() in LANGUAGES)
            and (not engine or engine == self.resident.engine_id)
            and (voice or "default") in supported_voices
        )
        if compatible:
            resident_args = args.model_dump(exclude={"voice", "lang", "engine"}, exclude_none=True)
            resident_args.update({key: value for key, value in (("voice", voice), ("lang", language), ("engine", engine))
                                  if value})
            result = call_tool((self.voice_speak,), None, "voice_speak", {**resident_args, "wait": True}, cap=False)
        else:
            # Select a provider before submitting. An accepted or failed local job never falls through.
            arguments = {**args.model_dump(exclude={"person_id"}), "reason": "Synthesize the requested text as a WAV file"}
            dictionary = self.pronunciations(args.person_id)
            if dictionary or "[[" in args.text:
                try:
                    normalized = apply_pronunciations(args.text, dictionary)
                except InvalidSpeechMarkup as exc:
                    raise invalid_markup(exc) from exc
                if next(pause_spans(normalized), None) is not None:
                    raise AppError("voice_pause_unsupported", "Explicit pauses require a resident voice.",
                                   status=422, details={"details": {"message_es": "Las pausas requieren una voz local."}})
                arguments["text"] = normalized
            result = self._call(TTS_PROVIDER, "voice_tts", arguments, 120)
        if result.get("state") in NONTERMINAL and result.get("job_id"):
            details = {"kind": "timeout", "job_id": result["job_id"], "status_url": result.get("status_url")}
            raise AppError("timeout", "Synthesis is still running / La síntesis sigue en curso", status=504,
                           details={**details, "details": details})
        if result.get("ok") is not True:
            raise AppError("inference_failed", "The voice engine did not complete synthesis", status=502)
        path = result.get("path")
        try:
            if not isinstance(path, str) or not Path(path).is_absolute() or Path(path).suffix.lower() != ".wav":
                raise ValueError("Expected an absolute WAV path")
            with wave.open(path, "rb") as wav:
                if not wav.readframes(1):
                    raise ValueError("WAV is empty")
        except (OSError, ValueError, wave.Error, EOFError) as exc:
            raise AppError("invalid_audio_output", "The voice provider did not return a readable WAV", status=502) from exc
        return result

    def routes(self) -> APIRouter:
        def authenticate(request: Request) -> None:
            if not check_bearer(request.headers.get("authorization"), self.token):
                raise AppError("unauthorized", "A family token is required", status=401)

        router = APIRouter(prefix="/api/agent", dependencies=[Depends(authenticate)], route_class=_CompatibilityRoute)
        for handler in (self.transcribe_file, self.transcribe_status, self.transcribe_cancel, self.voice_tts):
            router.add_api_route(f"/{handler.__name__}", handler, methods=["POST"])
        return router

    def tools(self) -> tuple[Tool, ...]:
        return (
            Tool("transcribe_file", "Queue transcription of a file / Encolar la transcripción de un archivo.",
                 TranscribeFileArgs, ann(read_only=True), lambda _, args: self.transcribe_file(args), timeout_s=170, capped=False),
            Tool("transcribe_status", "Read a transcription job / Consultar un trabajo de transcripción.",
                 TranscribeStatusArgs, ann(read_only=True), lambda _, args: self.transcribe_status(args), timeout_s=160, capped=False),
            Tool("transcribe_cancel", "Cancel a transcription job / Cancelar un trabajo de transcripción.",
                 TranscribeCancelArgs, ann(idempotent=True), lambda _, args: self.transcribe_cancel(args), timeout_s=15, capped=False),
            Tool("voice_tts", "Synthesize text and return a WAV path / Sintetizar texto y devolver la ruta WAV.",
                 VoiceTtsArgs, ann(draft_safe=True), lambda _, args: self.voice_tts(args), timeout_s=130, capped=False),
        )
