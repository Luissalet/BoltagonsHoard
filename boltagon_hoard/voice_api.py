"""Versioned HTTP and family agent tools for the resident voice worker."""

from __future__ import annotations

import asyncio
import json
from base64 import b64decode, b64encode
from collections.abc import AsyncIterator
from pathlib import Path as FilePath
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import Field, StringConstraints, ValidationError, field_validator, model_validator

from . import APP_ID
from .contract import PersonId, WireModel
from .hoard_link.agentkit import AppError, Tool, ann
from .pronunciations import PronunciationDictionaries
from .transcription import SpeechTranscription
from .voice import VERSION, Clip, PcmBlock, ResidentVoice, VoiceError, VoiceJob
from .voice_engine import VoiceSettings
from .voice_profiles import (
    GUIDED_SCRIPT_VERSION, PROFILE_PREFIX, PROFILE_VERSION, GuidedTake, ProfileAccess, ProfileCreate,
    ProfileDelete, ProfileGrant, ProfileList, ProfileRequest, VoiceProfiles, access_denied, validate_take,
)
from .voice_provenance import VERSION as PROVENANCE_VERSION, WATERMARK, detect_wav, provenance

JobID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
ConversationId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,128}$")]
VoiceDirection = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240,
                                                  pattern=r"^[^()\r\n]+$")]
WAIT_S = 55.0
MAX_VOICE_TEXT_CHARS = 20_000
MIN_VOICE_SPEED = 0.5
MAX_VOICE_SPEED = 2.0
PROFILE_TOOLS = frozenset(f"voice_profile_{action}" for action in ("create", "list", "delete", "test", "check_take"))
LANGUAGES = {"es": "es-ES", "es-es": "es-ES", "en": "en", "en-us": "en-US", "en-gb": "en-GB"}


class VoiceArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    text: str = Field(min_length=1, max_length=MAX_VOICE_TEXT_CHARS)
    voice: str = Field(default="default", min_length=1, max_length=128)
    lang: str = Field(default="es-ES", min_length=2, max_length=5)
    speed: float = Field(default=1.0, ge=MIN_VOICE_SPEED, le=MAX_VOICE_SPEED, allow_inf_nan=False)
    engine: str | None = Field(default=None, min_length=1, max_length=128)
    lip_sync: bool = Field(False, description="Include estimated mouth shapes at absolute PCM frame offsets.")
    wait: bool = Field(default=False, description="Wait up to 55 seconds for the WAV. / Esperar hasta 55 segundos por el WAV.")
    conversation_id: ConversationId | None = None
    person_id: PersonId | None = None
    profile: ProfileGrant | None = None
    require_watermark: bool = Field(False, description="Require marked profile audio / Exigir audio de perfil marcado.")
    style: VoiceDirection | None = None
    demo_description: VoiceDirection | None = None

    @model_validator(mode="after")
    def profile_selection(self):
        if self.demo_description is not None and (
            self.profile is not None or self.person_id is not None or self.conversation_id is not None
            or self.style is not None or self.voice != "default" or len(self.text) > 300
        ):
            raise ValueError("Use a demonstration without a profile or conversation. / Usa una demostración sin perfil ni conversación.")
        if self.profile is not None:
            expected = PROFILE_PREFIX + self.profile.profile_id
            if self.conversation_id is None or self.voice not in ("default", expected):
                raise ValueError("Provide a conversation ID and one voice. / Indica una conversación y una sola voz.")
        return self

    @field_validator("lang")
    @classmethod
    def canonical_locale(cls, value: str) -> str:
        if value.lower() not in LANGUAGES:
            raise ValueError("Use es, es-ES, en, en-GB or en-US. / Usa es, es-ES, en, en-GB o en-US.")
        return LANGUAGES[value.lower()]

    @field_validator("voice")
    @classmethod
    def canonical_voice(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Provide a voice identifier. / Indica un identificador de voz.")
        return value.strip()


class ProfileTest(ProfileRequest):
    profile: ProfileGrant
    person_id: PersonId | None = None
    conversation_id: ConversationId
    text: str = Field(min_length=1, max_length=2_000)
    lang: str = "es-ES"
    wait: bool = False


class VoiceStatusArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    job_id: JobID | None = None
    profile: ProfileAccess | None = None


class VoiceCancelArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    undo_token: JobID
    profile: ProfileAccess | None = None


class VoicePowerArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    paused: bool


class VoiceDetectionArguments(WireModel):
    version: Literal["cyrano.voice-provenance/v1"] = PROVENANCE_VERSION
    data_base64: str = Field(min_length=4, max_length=16_777_216,
                             description="Mono PCM16 WAV in base64 / WAV PCM16 mono en base64.")


def as_app_error(error: VoiceError) -> AppError:
    wire = error.wire()
    details = {"version": VERSION, "message_es": wire["message_es"]}
    if "cause" in wire:
        details["cause"] = wire["cause"]
    return AppError(error.code, str(error), status=error.status, details={"details": details})


def job_links(view: dict) -> dict:
    job_id = view["job_id"]
    url = f"/api/voice/jobs/{job_id}"
    return {**view, "via": APP_ID, "status_url": f"/api/voice/status?job_id={job_id}",
            "stream_url": url + "/stream", "audio_url": url + "/audio"}


async def voice_events(voice: ResidentVoice, job: VoiceJob) -> AsyncIterator[bytes]:
    def line(event: dict) -> bytes:
        return (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

    index = -1
    frame_offset = 0
    cue = 0
    while True:
        item = voice.stream_item(job, index)
        if item is None:
            await asyncio.sleep(0.01)
            continue
        kind, value = item
        if kind == "end":
            assert isinstance(value, dict)
            value.pop("visemes", None)  # Already sent alongside the corresponding PCM.
            yield line({"type": "end", **job_links(value)})
            return
        if kind == "start":
            assert isinstance(value, float) and job.buffer_target_s is not None
            yield line({
                "type": "start", "version": VERSION, "job_id": job.id, "encoding": "pcm_s16le",
                **({"provenance": provenance()} if job.profile_app is not None else {}),
                "sample_rate": voice.sample_rate, "channels": 1, "buffer_ms": value * 1000,
                **({"lip_sync": True} if job.lip_sync else {}),
                "buffer_frames": round(value * voice.sample_rate),
                "buffer_target_ms": job.buffer_target_s * 1000, "buffer_rtf": job.buffer_rtf,
            })
        else:
            assert isinstance(value, (Clip, PcmBlock))
            block_frames = max(1, voice.sample_rate // 2)
            for offset in range(0, value.frames, block_frames):
                frames = min(block_frames, value.frames - offset)
                if job.profile_app is None:
                    pcm = await run_in_threadpool(value.pcm, offset, frames)
                else:
                    pcm = await run_in_threadpool(voice.read_profile_pcm, job, value, offset, frames)
                if not pcm or job.stop.is_set():
                    break
                event = {"type": "audio", "offset_frames": frame_offset, "frames": frames,
                         "data_base64": b64encode(pcm).decode("ascii")}
                if job.lip_sync:
                    first = cue
                    while cue < len(job.visemes) and job.visemes[cue]["frame"] < frame_offset + frames:
                        cue += 1
                    event["visemes"] = job.visemes[first:cue]
                    if job.lip_sync_error:
                        event["lip_sync_error"] = job.lip_sync_error
                yield line(event)
                frame_offset += frames
        index += 1


def voice_entry_points(
    voice: ResidentVoice, profiles: VoiceProfiles, speech: SpeechTranscription, dictionaries: PronunciationDictionaries,
) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/voice")

    @router.post("/speak")
    def speak(args: VoiceArguments) -> dict:
        dictionary = dictionaries.words(args.person_id)
        try:
            if args.profile is None:
                if args.require_watermark:
                    raise VoiceError("voice_profile_required", 422)
                if args.voice.startswith(PROFILE_PREFIX):
                    raise access_denied()
                job = voice.submit(args.text, VoiceSettings(args.voice, args.lang, args.speed, style=args.style,
                                                             demo_description=args.demo_description), args.engine,
                                   conversation_id=args.conversation_id, dictionary=dictionary,
                                   retry_duration_limit=args.wait, lip_sync=args.lip_sync)
            else:
                grant = args.profile
                with profiles.lock:
                    reference = profiles.reference(grant.profile_id, grant)
                    settings = VoiceSettings(PROFILE_PREFIX + grant.profile_id, args.lang, args.speed, reference, style=args.style)
                    job = voice.submit(args.text, settings, args.engine, conversation_id=args.conversation_id,
                                       profile_app=grant.app_id, dictionary=dictionary, retry_duration_limit=args.wait,
                                       lip_sync=args.lip_sync)
        except VoiceError as exc:
            raise as_app_error(exc) from exc
        view = voice.view(job, wait_s=WAIT_S if args.wait else 0)
        if args.wait and view["error"]:
            raise as_app_error(job.error or VoiceError("voice_cancelled", 409))
        return job_links(view)

    def get(job_id: str, access: ProfileAccess | None) -> VoiceJob:
        try:
            job = voice.get(job_id)
            if job.profile_app is not None:
                if access is None or job.profile_app != access.app_id:
                    raise access_denied()
                with profiles.lock:
                    profiles.reference(job.settings.voice.removeprefix(PROFILE_PREFIX), access)
            return job
        except VoiceError as exc:
            raise as_app_error(exc) from exc

    def header_access(request: Request) -> ProfileAccess | None:
        app_id, key = request.headers.get("x-voice-app"), request.headers.get("x-voice-key")
        if app_id is None and key is None:
            return None
        try:
            return ProfileAccess(app_id=app_id, key=key)
        except ValidationError:
            raise access_denied() from None

    def status(job_id: str | None, access: ProfileAccess | None) -> dict:
        health = voice.health()
        if job_id is not None:
            health["job"] = job_links(voice.view(get(job_id, access)))
        return health

    @router.get("/status")
    def status_route(request: Request, job_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None) -> dict:
        return status(job_id, header_access(request))

    @router.post("/power")
    def power(args: VoicePowerArguments) -> dict:
        try:
            return voice.power(paused=args.paused)
        except VoiceError as exc:
            raise as_app_error(exc) from exc

    @router.post("/provenance/detect")
    def detect(args: VoiceDetectionArguments) -> dict:
        try:
            return detect_wav(b64decode(args.data_base64, validate=True))
        except ValueError as exc:
            raise AppError("invalid_audio", "Provide a valid mono PCM16 WAV in base64.", status=422,
                           details={"details": {"version": PROVENANCE_VERSION,
                                                "message_es": "Envía un WAV PCM16 mono válido en base64."}}) from exc

    def cancel(job_id: str, access: ProfileAccess | None) -> dict:
        get(job_id, access)
        try:
            return job_links(voice.cancel(job_id))
        except VoiceError as exc:
            raise as_app_error(exc) from exc

    @router.delete("/jobs/{job_id}")
    def cancel_route(request: Request, job_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> dict:
        return cancel(job_id, header_access(request))

    @router.get("/jobs/{job_id}/stream")
    async def stream(request: Request, job_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> StreamingResponse:
        job = await run_in_threadpool(get, job_id, header_access(request))
        if job.profile_app is not None and job.state == "succeeded":
            try:
                await run_in_threadpool(voice.read_profile_wav, job)
            except VoiceError as exc:
                raise as_app_error(exc) from exc
        return StreamingResponse(
            voice_events(voice, job), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"},
        )

    @router.get("/jobs/{job_id}/audio")
    def audio(request: Request, job_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> Response:
        job = get(job_id, header_access(request))
        if job.profile_app is not None:
            try:
                return Response(voice.read_profile_wav(job), media_type="audio/wav", headers={
                    "Cache-Control": "no-store", "X-Voice-Generated": "true", "X-Voice-Watermark": WATERMARK,
                })
            except VoiceError as exc:
                raise as_app_error(exc) from exc
        view = voice.view(job)
        if view["error"]:
            assert job.error is not None
            raise as_app_error(job.error)
        if view["path"] is None:
            raise as_app_error(VoiceError("voice_audio_pending", 409))
        return FileResponse(view["path"], media_type="audio/wav")

    def test_profile(args: ProfileTest) -> dict:
        try:
            request = VoiceArguments(text=args.text, lang=args.lang, profile=args.profile,
                                     conversation_id=args.conversation_id, wait=args.wait, person_id=args.person_id)
        except ValidationError as exc:
            raise AppError("invalid_arguments", "Unsupported voice language.", status=422, details={"details": {
                "version": PROFILE_VERSION, "message_es": "Idioma de voz no admitido.",
            }}) from exc
        try:
            return {"version": PROFILE_VERSION, "job": speak(request)}
        except AppError as exc:
            exc.details.get("details", {})["version"] = PROFILE_VERSION
            raise

    def create_profile(args: ProfileCreate) -> dict:
        return profiles.create(args, speech)

    def delete_profile(args: ProfileDelete) -> dict:
        return profiles.delete(args, voice.purge_profile)

    class PrivateJSON(JSONResponse):
        def __init__(self, content, status_code: int = 200, **kwargs):
            kwargs["headers"] = {**(kwargs.get("headers") or {}), "Cache-Control": "no-store"}
            super().__init__(content, status_code=status_code, **kwargs)

    profile_router = APIRouter(prefix="/profiles", default_response_class=PrivateJSON)
    profile_router.post("/create", status_code=201)(create_profile)
    profile_router.post("/list")(profiles.list)
    profile_router.post("/delete")(delete_profile)
    profile_router.post("/test")(test_profile)

    @profile_router.get("/guide")
    def guide() -> dict:
        script = FilePath(__file__).with_name("data") / "voice-reading.json"
        return {"version": PROFILE_VERSION, "script_version": GUIDED_SCRIPT_VERSION, "passes": json.loads(
            script.read_text(encoding="utf-8"),
        )}

    @profile_router.post("/takes/check")
    def check_take(args: GuidedTake) -> dict:
        return validate_take(speech, args)

    router.include_router(profile_router)
    return router, (
        Tool("voice_detect_provenance", "Detect the mark in a WAV / Detectar la marca en un WAV.",
             VoiceDetectionArguments, ann(read_only=True), lambda _, args: detect(args)),
        Tool("voice_profile_check_take", "Check and optionally preview a take / Comprobar y previsualizar una toma.",
             GuidedTake, ann(read_only=True), lambda _, args: check_take(args), timeout_s=65, capped=False),
        Tool("voice_profile_create", "Save voice clips and consent / Guardar muestras y consentimiento de voz.",
             ProfileCreate, ann(draft_safe=True), lambda _, args: create_profile(args), timeout_s=65, capped=False),
        Tool("voice_profile_list", "List profiles matching grants / Listar perfiles con permiso.",
             ProfileList, ann(read_only=True), lambda _, args: profiles.list(args), capped=False),
        Tool("voice_profile_delete", "Erase a profile using its undo token / Borrar un perfil con su token de deshacer.",
             ProfileDelete, ann(destructive=True), lambda _, args: delete_profile(args), capped=False),
        Tool("voice_profile_test", "Test a granted voice profile / Probar un perfil de voz autorizado.",
             ProfileTest, ann(draft_safe=True), lambda _, args: test_profile(args), timeout_s=65, capped=False),
        Tool("voice_speak", "Queue text-to-speech audio / Encolar texto para generar audio.",
             VoiceArguments, ann(draft_safe=True), lambda _, args: speak(args), timeout_s=65, capped=False),
        Tool("voice_status", "Read voice health or job status / Consultar el motor o una solicitud de voz.",
             VoiceStatusArguments, ann(read_only=True), lambda _, args: status(args.job_id, args.profile), capped=False),
        Tool("voice_cancel", "Cancel a voice job with its undo token / Cancelar una locución con su token.",
             VoiceCancelArguments, ann(idempotent=True), lambda _, args: cancel(args.undo_token, args.profile), capped=False),
        Tool("voice_power", "Pause voice and release its process, or resume voice / Pausar y liberar el proceso de voz o reanudarlo.",
             VoicePowerArguments, ann(idempotent=True), lambda _, args: power(args), timeout_s=20, capped=False),
    )
