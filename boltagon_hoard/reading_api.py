"""HTTP and agent tools for reading aloud with a cast."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import Field, field_validator

from .contract import PersonId, WireModel
from .hoard_link.agentkit import AppError, Tool, ann
from .pronunciations import PronunciationDictionaries
from .reading import DELIVERIES, VERSION, Line, PendingClip, ReadingError, ReadingStudio
from .reading_voices import catalogue, suggest, suggest_narrator
from .voice_api import LANGUAGES

Engine = Literal["cpu", "gpu"]
SessionId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_:.-]{1,128}$")]
ClipId = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
JobId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Delivery = Literal[tuple(DELIVERIES)]


class ReadingLine(WireModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str = Field(min_length=1, max_length=40, description="Voice id from reading_voices.")
    lang: str = Field("es-ES", min_length=2, max_length=5)
    speed: float = Field(1.0, ge=0.5, le=2.0, allow_inf_nan=False, description="Pace of this voice, not the player's speed.")
    delivery: Delivery = "neutral"
    key: str = Field("", max_length=200, description="The caller's own id for the phrase, returned as is.")
    speaker: str = Field("", max_length=200)
    pause_ms: int = Field(0, ge=0, le=10_000, description="Silence after the phrase in an export.")
    mark: str = Field("", max_length=200, description="Starts a chapter with this title in an export.")

    @field_validator("speed", mode="before")
    @classmethod
    def number(cls, value):
        return float(value) if isinstance(value, int) and not isinstance(value, bool) else value

    @field_validator("lang")
    @classmethod
    def locale(cls, value: str) -> str:
        if value.lower() not in LANGUAGES:
            raise ValueError("Use es, es-ES, en, en-GB or en-US. / Usa es, es-ES, en, en-GB o en-US.")
        return LANGUAGES[value.lower()]


class VoicesArgs(WireModel):
    pass


class CastCharacter(WireModel):
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    gender: str | None = Field(None, max_length=200, description="As written in the card: «mujer», «male»…")
    age: str | None = Field(None, max_length=200, description="As written in the card: «34», «sesenta y dos», «anciana»…")
    about: str | None = Field(None, max_length=8000, description="Personality and description from the card.")
    lines: int = Field(0, ge=0, le=1_000_000, description="How many phrases they say; the ones who speak most choose first.")
    voice: str | None = Field(None, max_length=40, description="A voice already chosen, which is kept.")


class SuggestArgs(WireModel):
    characters: list[CastCharacter] = Field(max_length=200)
    narrator: str | None = Field(None, max_length=40, description="The narrator's voice, when it is already chosen.")


class PrepareArgs(WireModel):
    lines: list[ReadingLine] = Field(min_length=1, max_length=400)
    engine: Engine = Field("cpu", description="cpu: local stock voices. gpu: the resident engine with the same cast.")
    session: SessionId | None = Field(None, description="A new call of the same session replaces what was still waiting.")
    urgent: int = Field(1, ge=0, le=400, description="How many of the first phrases go before everybody else's.")
    person_id: PersonId | None = None
    dictionary: dict[str, str] = Field(default_factory=dict, max_length=500, description="Written form to spoken form, for invented names.")
    wait_ms: int = Field(0, ge=0, le=60_000, description="Wait for the first phrase.")


class StatusArgs(WireModel):
    clips: list[ClipId] = Field(default_factory=list, max_length=400)


class ForgetArgs(WireModel):
    session: SessionId


class ExportArgs(WireModel):
    title: str = Field(min_length=1, max_length=200)
    lines: list[ReadingLine] = Field(min_length=1, max_length=20_000)
    format: Literal["wav", "mp3", "m4b", "opus"] = "wav"
    engine: Engine = "cpu"
    person_id: PersonId | None = None
    dictionary: dict[str, str] = Field(default_factory=dict, max_length=500)


class ExportId(WireModel):
    export_id: JobId


def as_app_error(error: ReadingError) -> AppError:
    return AppError(error.code, error.en, status=error.status, details={"details": {
        "version": VERSION, "message_es": error.es, **({"cause": error.cause} if error.cause else {})}})


def reading_entry_points(studio: ReadingStudio, dictionaries: PronunciationDictionaries) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/reading")

    def guarded(call, *args, **kwargs):
        try:
            return call(*args, **kwargs)
        except ReadingError as exc:
            raise as_app_error(exc) from exc

    def words(person_id: str | None, own: dict[str, str]) -> dict[str, str] | None:
        return {**(dictionaries.words(person_id) or {}), **own} or None

    def voices(_: VoicesArgs | None = None) -> dict:
        return studio.voices()

    def cast(args: SuggestArgs) -> dict:
        known = catalogue()
        unknown = [v for v in [args.narrator, *(c.voice for c in args.characters)] if v is not None and v not in known]
        if unknown:
            raise as_app_error(ReadingError("reading_voice_unknown", cause=unknown[0]))
        people = [c.model_dump() for c in args.characters]
        narrator = args.narrator or suggest_narrator(people)
        rows = suggest(people, narrator=narrator)
        if args.narrator is None:
            narrator = suggest_narrator(rows)
            if any(row["voice"] == narrator and not row["kept"] for row in rows):
                rows = suggest(people, narrator=narrator)
        return {"version": VERSION, "narrator": narrator, "cast": rows}

    def lines(rows: list[ReadingLine]) -> list[Line]:
        return [Line(**row.model_dump()) for row in rows]

    def prepare(args: PrepareArgs) -> dict:
        return guarded(studio.prepare, lines(args.lines), engine=args.engine, session=args.session or "", urgent=args.urgent,
                       dictionary=words(args.person_id, args.dictionary), wait_ms=args.wait_ms)

    def export(args: ExportArgs) -> dict:
        return guarded(studio.export, lines(args.lines), title=args.title, format=args.format, engine=args.engine,
                       dictionary=words(args.person_id, args.dictionary))

    router.get("/voices")(lambda: voices())
    router.post("/cast")(cast)
    router.post("/prepare")(prepare)

    @router.post("/status")
    def status(args: StatusArgs) -> dict:
        return studio.status(args.clips)

    @router.post("/forget")
    def forget(args: ForgetArgs) -> dict:
        return studio.forget(args.session)

    @router.get("/clips/{key}")
    def clip(key: ClipId, wait_ms: Annotated[int, Query(ge=0, le=60_000)] = 0) -> Response:
        try:
            return FileResponse(guarded(studio.audio, key, wait_ms=wait_ms), media_type="audio/wav",
                                headers={"Cache-Control": "private, max-age=86400"})
        except PendingClip:
            return JSONResponse({"version": VERSION, "clip": key, "state": "working"}, status_code=202, headers={"Retry-After": "1"})

    router.post("/exports", status_code=202)(export)

    @router.get("/exports/{export_id}")
    def export_status(export_id: JobId) -> dict:
        return guarded(studio.export_view, export_id)

    @router.delete("/exports/{export_id}")
    def export_cancel(export_id: JobId) -> dict:
        return guarded(studio.cancel_export, export_id)

    @router.get("/exports/{export_id}/files/{kind}")
    def export_file(export_id: JobId, kind: Literal["audio", "srt", "labels", "marks"]) -> FileResponse:
        path = guarded(studio.export_file, export_id, kind)
        return FileResponse(path, filename=path.name)

    return router, (
        Tool("reading_voices", "List the voices for reading with a cast, with sex, age, character and engines / Listar las voces de lectura.",
             VoicesArgs, ann(read_only=True), lambda _, args: voices(), capped=False),
        Tool("reading_cast_suggest", "Suggest a different voice per character from their card / Proponer una voz distinta por personaje según su ficha.",
             SuggestArgs, ann(read_only=True), lambda _, args: cast(args), capped=False),
        Tool("reading_prepare", "Speak phrases ahead in their voices, kept by text and voice / Preparar frases con su voz; se guardan por texto y voz.",
             PrepareArgs, ann(idempotent=True, draft_safe=True), lambda _, args: prepare(args), timeout_s=65, capped=False),
        Tool("reading_status", "Read the state of prepared phrases and engines / Consultar las frases preparadas y los motores.",
             StatusArgs, ann(read_only=True), lambda _, args: studio.status(args.clips), capped=False),
        Tool("reading_forget", "Drop the phrases a session still had waiting / Quitar lo que una sesión aún tenía en espera.",
             ForgetArgs, ann(idempotent=True), lambda _, args: studio.forget(args.session), capped=False),
        Tool("reading_export", "Join a chapter read by its cast, with marks and subtitles / Unir un capítulo leído con reparto, con marcas y subtítulos.",
             ExportArgs, ann(draft_safe=True), lambda _, args: export(args), timeout_s=65, capped=False),
        Tool("reading_export_status", "Follow a chapter export and get its files / Seguir una exportación y obtener sus archivos.",
             ExportId, ann(read_only=True), lambda _, args: guarded(studio.export_view, args.export_id), capped=False),
        Tool("reading_export_cancel", "Cancel a chapter export / Cancelar la exportación de un capítulo.",
             ExportId, ann(idempotent=True), lambda _, args: guarded(studio.cancel_export, args.export_id), capped=False),
    )
