"""HTTP routes and agent tools of the listening library."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import Field, field_validator

from .hoard_link.agentkit import Tool, ann
from .listening import MAX_FILE, MAX_TEXT, ListeningLibrary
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
    format: Literal["wav", "mp3", "m4b", "opus", "srt", "md", "txt"] = "mp3"


class Ahead(Model):
    start: int = Field(ge=0)


def listening_entry_points(library: ListeningLibrary) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/listening")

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
    def audio(reading_id: str):
        return FileResponse(library.audio(reading_id), media_type="audio/wav", headers={"Cache-Control": "no-cache"})

    @router.get("/{reading_id}/file")
    def file(reading_id: str, format: str = "mp3"):
        content, name, mime = library.file(reading_id, format)
        headers = {"Content-Disposition": content_disposition(name)}
        return FileResponse(content, media_type=mime, headers=headers) if isinstance(content, Path) else \
            Response(content, media_type=f"{mime}; charset=utf-8", headers=headers)

    return router, (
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
