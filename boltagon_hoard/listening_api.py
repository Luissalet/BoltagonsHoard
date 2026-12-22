"""HTTP routes and agent tools of the listening library and of its list."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import Field, field_validator

from .hoard_link.agentkit import AppError, Tool, ann
from .hoard_link.media.ffmpeg import FFmpeg
from .listening import MAX_FILE, MAX_TEXT, PLAYS, ListeningLibrary
from .listening_list import ListeningList
from .transcripts import content_disposition, problem
from .transcripts_api import Model
from .voice_api import LANGUAGES

ReadingId = Annotated[str, Field(min_length=1, max_length=64)]
Speed = Annotated[float, Field(ge=0.5, le=2.0, allow_inf_nan=False)]


def known_language(value: str | None) -> str | None:
    if value is None or value == "auto":
        return None
    if value.lower() not in LANGUAGES:
        raise ValueError("Use es, es-ES, en, en-GB or en-US. / Usa es, es-ES, en, en-GB o en-US.")
    return LANGUAGES[value.lower()]


class Voiced(Model):
    voice: str | None = Field(None, max_length=40, description="Voice id from reading_voices. By default, the one of the last reading.")
    lang: str | None = Field(None, max_length=5, description="Read from the text when it is not given.")
    engine: Literal["cpu", "gpu"] | None = Field(None, description="cpu: local stock voices. gpu: the resident engine with the same voice.")

    @field_validator("lang")
    @classmethod
    def language(cls, value: str | None) -> str | None:
        return known_language(value)


class ListeningCreate(Voiced):
    text: str | None = Field(None, min_length=1, max_length=MAX_TEXT, description="Plain text or Markdown. Headings become chapters.")
    path: str | None = Field(None, min_length=1, max_length=4096, description="Absolute path of a document on this computer.")
    title: str = Field("", max_length=300)
    speed: Speed = 1.0
    source: dict[str, Any] | None = Field(None, description="Where it comes from: {uri, title?, revision?, url?}.")

    def model_post_init(self, _) -> None:
        if (self.text is None) == (self.path is None):
            raise ValueError("Send text or path")


class ListeningPatch(Voiced):
    title: str | None = Field(None, max_length=300)
    text: str | None = Field(None, min_length=1, max_length=MAX_TEXT)
    speed: Speed | None = None
    position_ms: int | None = Field(None, ge=0)
    finished: bool | None = None


class ListeningRef(Model):
    reading_id: ReadingId


class ListeningEdit(ListeningPatch, ListeningRef):
    action: Literal["edit", "retry", "cancel", "delete", "restore"] = "edit"


class ListeningList(Model):
    query: str = Field("", max_length=200)
    limit: int = Field(30, ge=1, le=200)
    offset: int = Field(0, ge=0)


class ListeningGet(ListeningRef):
    lines: bool = Field(False, description="Include every phrase with its time.")


class ListeningExport(ListeningRef):
    format: Literal["wav", "mp3", "m4a", "m4b", "opus", "srt", "md", "txt"] = "mp3"


class Ahead(Model):
    start: int = Field(ge=0)


class ListeningAdd(Voiced):
    uri: str | None = Field(None, max_length=2000, description="hoard:// address of a thing of any app: a saved page, a chapter, a document, a recording.")
    url: str | None = Field(None, max_length=4000, description="Web address; the page is also saved in Links.")
    text: str | None = Field(None, min_length=1, max_length=MAX_TEXT, description="Plain text or Markdown.")
    path: str | None = Field(None, min_length=1, max_length=4096, description="Absolute path of a document or a sound file on this computer.")
    speed: Speed = 1.0
    title: str = Field("", max_length=300)
    style: Literal["read", "talk"] = Field("read", description="read: the text itself. talk: two voices that explain and question it, for something long or dense; needs the text model.")
    when: Literal["free", "now"] | None = Field(None, description="free: while the machine is quiet. now: at once. By default, what the list is set to.")
    first: bool = Field(False, description="At the front of the list.")
    source: dict[str, Any] | None = Field(None, description="For a text or a file, where it comes from: {uri, title?, revision?}.")

    def model_post_init(self, _) -> None:
        if sum(value is not None for value in (self.uri, self.url, self.text, self.path)) != 1:
            raise ValueError("Send one of uri, url, text or path")


class ListeningAddMany(Model):
    things: list[ListeningAdd] = Field(min_length=1, max_length=40)


class ListeningFit(Model):
    minutes: float | None = Field(None, gt=0, le=1440, description="Choose what fits in this many minutes, in order.")
    rate: float = Field(1.0, ge=0.5, le=3, description="The speed it is played at.")


class ListeningArrange(Model):
    order: list[ReadingId] = Field(default_factory=list, max_length=500, description="Readings that go first, in this order.")
    remove: list[ReadingId] = Field(default_factory=list, max_length=500, description="Taken out of the list; they stay in the library.")
    ready_by: str | None = Field(None, max_length=32, description="When everything has to be ready, as 2026-12-22T10:30 in local time; empty to clear it.")
    when: Literal["free", "now"] | None = Field(None, description="How new things are prepared by default.")
    language: Literal["es", "en"] | None = None


class PlaceArgs(Model):
    at: float | None = Field(None, ge=0, description="Seconds from the start.")
    finished: bool | None = None
    device: str = Field("", max_length=80)


class MarkArgs(Model):
    at: float | None = Field(None, ge=0, description="Seconds from the start; the sentence that was sounding is kept.")
    line: int | None = Field(None, ge=0, description="Or the number of the phrase.")
    note: str = Field("", max_length=2000)

    def model_post_init(self, _) -> None:
        if (self.at is None) == (self.line is None):
            raise ValueError("Send at or line")


class ListeningMark(MarkArgs, ListeningRef):
    pass


def did_at(request: Request) -> float | None:
    """When a phone that was away did this (``X-Hoard-Did-At``)."""
    try:
        return datetime.fromisoformat(request.headers.get("x-hoard-did-at", "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def listening_entry_points(library: ListeningLibrary, upcoming: ListeningList) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/listening")

    def add_one(args: ListeningAdd) -> dict:
        return upcoming.add(**args.model_dump(exclude={"engine"}))

    def add_tool(_, args: ListeningAdd) -> dict:
        return add_one(args)

    def arrange(args: ListeningArrange) -> dict:
        sent = args.model_fields_set
        for reading_id in args.remove:
            upcoming.remove(reading_id)
        if args.order:
            upcoming.order(args.order)
        changes = {key: getattr(args, key) or None for key in ("ready_by",) if key in sent} | {key: getattr(args, key) for key in ("when", "language") if getattr(args, key)}
        return upcoming.change_settings(**changes) if changes else upcoming.view()

    def queue_tool(_, args: ListeningFit) -> dict:
        return upcoming.fit(args.minutes, rate=args.rate) if args.minutes else upcoming.view()

    def mark_tool(_, args: ListeningMark) -> dict:
        return library.mark(args.reading_id, at_ms=None if args.at is None else round(args.at * 1000), line=args.line, note=args.note)

    def create(args: ListeningCreate) -> dict:
        return library.create(**args.model_dump(exclude={"engine"}), engine=args.engine or "cpu")

    def edit(reading_id: str, args: ListeningPatch) -> dict:
        return library.edit(reading_id, **args.model_dump(include=set(ListeningPatch.model_fields)))

    def get_tool(_, args: ListeningGet) -> dict:
        view = library.view(args.reading_id)
        if not args.lines:
            view.pop("lines")
        if view["state"] == "done":
            view["path"] = str(library.audio(args.reading_id))
        return view

    def edit_tool(_, args: ListeningEdit) -> dict:
        view = edit(args.reading_id, args) if args.action == "edit" else getattr(library, args.action)(args.reading_id)
        return {key: value for key, value in view.items() if key != "lines"}

    def export_tool(_, args: ListeningExport) -> dict:
        content, name, mime = library.file(args.reading_id, args.format)
        return {"name": name, "mime": mime, **({"path": str(content)} if isinstance(content, Path) else {"text": content})}

    router.post("", status_code=201)(create)

    @router.get("")
    def listing(query: str = Query("", max_length=200), limit: int = Query(60, ge=1, le=200), offset: int = Query(0, ge=0)):
        return library.listing(query, limit, offset)

    @router.post("/upload", status_code=201)
    async def upload(request: Request, name: str = Query(min_length=1, max_length=255), voice: str | None = Query(None, max_length=40)):
        """Receive a document as the request body and read it."""
        with TemporaryDirectory(prefix="boltagon-listening-") as folder:
            target = Path(folder) / Path(name).name
            size = 0
            with target.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise problem("too_large", "The document is larger than 200 MB.", "El documento supera los 200 MB.", 413)
                    await run_in_threadpool(output.write, chunk)
            return await run_in_threadpool(library.create, path=str(target), name=target.name, voice=voice)

    # ---- the list ----
    @router.get("/queue")
    def queue():
        return upcoming.view()

    @router.get("/queue/fit")
    def fit(minutes: float = Query(gt=0, le=1440), rate: float = Query(1.0, ge=0.5, le=3)):
        return upcoming.fit(minutes, rate=rate)

    @router.post("/queue", status_code=201)
    def add(args: ListeningAddMany | ListeningAdd):
        if isinstance(args, ListeningAdd):
            return add_one(args)
        made, failed = [], []
        for thing in args.things:
            try:
                made.append(add_one(thing))
            except AppError as exc:
                failed.append({"uri": thing.uri, "title": thing.title, "code": exc.code, "message": exc.message, "message_es": (exc.details.get("details") or {}).get("message_es") or exc.message})
        if failed and not made:
            raise AppError(failed[0]["code"], failed[0]["message"], status=409, details={"failed": failed, "details": {"message_es": failed[0]["message_es"]}})
        return {"ok": True, "added": made, "failed": failed}

    router.post("/queue/arrange")(arrange)

    @router.delete("/queue/{reading_id}")
    def leave(reading_id: str):
        return upcoming.remove(reading_id)

    @router.post("/queue/{reading_id}")
    def back(reading_id: str, first: bool = False):
        upcoming.put(reading_id, first=first)
        return upcoming.view()

    @router.delete("/marks/{mark_id}")
    def drop_mark(mark_id: str):
        return library.drop_mark(mark_id)

    @router.post("/{reading_id}/place")
    def place(reading_id: str, args: PlaceArgs, request: Request):
        return library.place(reading_id, None if args.at is None else round(args.at * 1000), finished=args.finished, did_at=did_at(request), by=args.device)

    @router.post("/{reading_id}/marks", status_code=201)
    def mark(reading_id: str, args: MarkArgs, request: Request):
        return library.mark(reading_id, at_ms=None if args.at is None else round(args.at * 1000), line=args.line, note=args.note, did_at=did_at(request),
                            once=request.headers.get("x-hoard-once", ""))

    @router.get("/{reading_id}")
    def view(reading_id: str, text: bool = False):
        return library.view(reading_id, text=text)

    router.patch("/{reading_id}")(edit)

    @router.delete("/{reading_id}")
    def delete(reading_id: str):
        return library.delete(reading_id)

    @router.post("/{reading_id}/ahead")
    def ahead(reading_id: str, args: Ahead):
        return library.ahead(reading_id, args.start)

    @router.post("/{reading_id}/{action}")
    def act(reading_id: str, action: Literal["retry", "cancel", "restore"]):
        return getattr(library, action)(reading_id)

    @router.get("/{reading_id}/audio")
    def audio(reading_id: str, format: Literal["wav", "m4a"] = "wav"):
        """The sound of a reading. ``m4a`` takes a tenth of the space, for a phone."""
        if format == "m4a" and FFmpeg().available():
            content, _, mime = library.file(reading_id, "m4a")
            return FileResponse(content, media_type=mime, headers={"Cache-Control": "no-cache"})
        path = library.audio(reading_id)
        return FileResponse(path, media_type=PLAYS.get(path.suffix, "audio/wav"), headers={"Cache-Control": "no-cache"})

    @router.get("/{reading_id}/file")
    def file(reading_id: str, format: str = "mp3"):
        content, name, mime = library.file(reading_id, format)
        headers = {"Content-Disposition": content_disposition(name)}
        return FileResponse(content, media_type=mime, headers=headers) if isinstance(content, Path) else \
            Response(content, media_type=f"{mime}; charset=utf-8", headers=headers)

    return router, (
        Tool("listening_add", "Put something in the list to listen to: a thing of any app, a web page, a text, a document or a recording / "
             "Añadir algo a la lista para escuchar: una página guardada, un capítulo, un papel, una grabación.", ListeningAdd, ann(draft_safe=True), add_tool, timeout_s=90, capped=False),
        Tool("listening_queue", "What there is to listen to, in order, when it will be ready and, with minutes, what fits in a while / "
             "Qué hay para escuchar y qué cabe en 45 minutos.", ListeningFit, ann(read_only=True), queue_tool, capped=False),
        Tool("listening_arrange", "Reorder the list, take things out, or say by when everything has to be ready / Ordenar la lista o decir para cuándo.",
             ListeningArrange, ann(), lambda _, args: arrange(args), capped=False),
        Tool("listening_mark", "Keep the sentence that sounds at a moment, with its source / Guardar la frase que suena, con su sitio.", ListeningMark, ann(), mark_tool, capped=False),
        Tool("listening_create", "Read a text or a document aloud and keep it to listen, with chapters and place / "
             "Leer en voz alta un texto o un documento y guardarlo para escucharlo.", ListeningCreate, ann(draft_safe=True),
             lambda _, args: {k: v for k, v in create(args).items() if k != "lines"}, timeout_s=65, capped=False),
        Tool("listening_list", "List or search what is kept to listen / Buscar entre lo guardado para escuchar.",
             ListeningList, ann(read_only=True), lambda _, args: library.listing(args.query, args.limit, args.offset), fit_items=True),
        Tool("listening_get", "Follow a reading and get its audio, chapters and place / Seguir una lectura y obtener su audio.",
             ListeningGet, ann(read_only=True), get_tool, capped=False),
        Tool("listening_edit", "Change the title, text, voice, speed or place of a reading; retry, cancel, delete or restore it. Only the "
             "sentences that change are spoken again / Cambiar una lectura.", ListeningEdit, ann(), edit_tool, capped=False),
        Tool("listening_export", "Get a reading as MP3, M4B with chapters, Opus, WAV, subtitles or text / Obtener una lectura como fichero.",
             ListeningExport, ann(read_only=True), export_tool, timeout_s=180, capped=False),
    )
