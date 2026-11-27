"""Versioned HTTP and family agent tools for the resident voice worker."""

from __future__ import annotations

import asyncio
import json
from base64 import b64encode
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import Field, field_validator

from . import APP_ID
from .contract import WireModel
from .hoard_link.agentkit import AppError, Tool, ann
from .voice import VERSION, Clip, PcmBlock, ResidentVoice, VoiceError, VoiceJob
from .voice_engine import VoiceSettings

JobID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
WAIT_S = 55.0
MAX_VOICE_TEXT_CHARS = 20_000
MIN_VOICE_SPEED = 0.5
MAX_VOICE_SPEED = 2.0
LANGUAGES = {"es": "es-ES", "es-es": "es-ES", "en": "en", "en-us": "en-US", "en-gb": "en-GB"}


class VoiceArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    text: str = Field(min_length=1, max_length=MAX_VOICE_TEXT_CHARS)
    voice: str = Field(default="default", min_length=1, max_length=128)
    lang: str = Field(default="es-ES", min_length=2, max_length=5)
    speed: float = Field(default=1.0, ge=MIN_VOICE_SPEED, le=MAX_VOICE_SPEED, allow_inf_nan=False)
    engine: str | None = Field(default=None, min_length=1, max_length=128)
    wait: bool = Field(default=False, description="Wait up to 55 seconds for the WAV. / Esperar hasta 55 segundos por el WAV.")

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


class VoiceStatusArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    job_id: JobID | None = None


class VoiceCancelArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    undo_token: JobID


class VoicePowerArguments(WireModel):
    version: Literal["cyrano.voice/v0"] = VERSION
    paused: bool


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
    while True:
        item = voice.stream_item(job, index)
        if item is None:
            await asyncio.sleep(0.01)
            continue
        kind, value = item
        if kind == "end":
            assert isinstance(value, dict)
            yield line({"type": "end", **job_links(value)})
            return
        if kind == "start":
            assert isinstance(value, float) and job.buffer_target_s is not None
            yield line({
                "type": "start", "version": VERSION, "job_id": job.id, "encoding": "pcm_s16le",
                "sample_rate": voice.sample_rate, "channels": 1, "buffer_ms": value * 1000,
                "buffer_frames": round(value * voice.sample_rate),
                "buffer_target_ms": job.buffer_target_s * 1000, "buffer_rtf": job.buffer_rtf,
            })
        else:
            assert isinstance(value, (Clip, PcmBlock))
            block_frames = max(1, voice.sample_rate // 2)
            for offset in range(0, value.frames, block_frames):
                frames = min(block_frames, value.frames - offset)
                pcm = await run_in_threadpool(value.pcm, offset, frames)
                if job.stop.is_set():
                    break
                yield line({"type": "audio", "offset_frames": frame_offset, "frames": frames,
                            "data_base64": b64encode(pcm).decode("ascii")})
                frame_offset += frames
        index += 1


def voice_entry_points(voice: ResidentVoice) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/voice")

    @router.post("/speak")
    def speak(args: VoiceArguments) -> dict:
        try:
            job = voice.submit(args.text, VoiceSettings(args.voice, args.lang, args.speed), args.engine)
        except VoiceError as exc:
            raise as_app_error(exc) from exc
        view = voice.view(job, wait_s=WAIT_S if args.wait else 0)
        if args.wait and view["error"]:
            assert job.error is not None
            raise as_app_error(job.error)
        return job_links(view)

    def get(job_id: str) -> VoiceJob:
        try:
            return voice.get(job_id)
        except VoiceError as exc:
            raise as_app_error(exc) from exc

    @router.get("/status")
    def status(job_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None) -> dict:
        health = voice.health()
        if job_id is not None:
            health["job"] = job_links(voice.view(get(job_id)))
        return health

    @router.post("/power")
    def power(args: VoicePowerArguments) -> dict:
        try:
            return voice.power(paused=args.paused)
        except VoiceError as exc:
            raise as_app_error(exc) from exc

    @router.delete("/jobs/{job_id}")
    def cancel(job_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> dict:
        try:
            return job_links(voice.cancel(job_id))
        except VoiceError as exc:
            raise as_app_error(exc) from exc

    @router.get("/jobs/{job_id}/stream")
    async def stream(job_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> StreamingResponse:
        return StreamingResponse(
            voice_events(voice, get(job_id)), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"},
        )

    @router.get("/jobs/{job_id}/audio")
    def audio(job_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]) -> FileResponse:
        job = get(job_id)
        view = voice.view(job)
        if view["error"]:
            assert job.error is not None
            raise as_app_error(job.error)
        if view["path"] is None:
            raise as_app_error(VoiceError("voice_audio_pending", 409))
        return FileResponse(view["path"], media_type="audio/wav")

    return router, (
        Tool("voice_speak", "Queue text-to-speech audio / Encolar texto para generar audio.",
             VoiceArguments, ann(draft_safe=True), lambda _, args: speak(args), timeout_s=65, capped=False),
        Tool("voice_status", "Read voice health or job status / Consultar el motor o una solicitud de voz.",
             VoiceStatusArguments, ann(read_only=True), lambda _, args: status(args.job_id), capped=False),
        Tool("voice_cancel", "Cancel a voice job with its undo token / Cancelar una locución con su token.",
             VoiceCancelArguments, ann(idempotent=True), lambda _, args: cancel(args.undo_token), capped=False),
        Tool("voice_power", "Pause voice and release its process, or resume voice / Pausar y liberar el proceso de voz o reanudarlo.",
             VoicePowerArguments, ann(idempotent=True), lambda _, args: power(args), timeout_s=20, capped=False),
    )
