"""Routes and agent tools of the voices: who speaks in a call while it lasts, in a recording, and whose voices are known."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from anyio import CapacityLimiter
from anyio.to_thread import run_sync
from fastapi import APIRouter, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from pydantic import Field, ValidationError

from ..contract import Term, WireModel
from ..hoard_link.agentkit import AppError, Tool, ann
from ..hoard_link.tokens import check_bearer
from ..transcription import MIME_SUFFIX
from .service import VERSION, Speakers, problem

ROOT = "/api/speech/speakers"
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_FRAME_BYTES = 512 * 1024
IDLE_S = 90
Name = Annotated[str, Field(min_length=1, max_length=80)]
Uri = Annotated[str, Field(pattern=r"^hoard://[a-z0-9-]+/.+", max_length=400)]


class Word(WireModel):
    word: str = Field(max_length=200)
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)


class Line(WireModel):
    id: int | str
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    text: str = Field(default="", max_length=20_000)
    words: list[Word] | None = None


class Lines(WireModel):
    lines: list[Line] = Field(max_length=20_000)
    language: str = Field(default="auto", max_length=35)
    vocabulary: list[Term] = Field(default_factory=list, max_length=128)


class Naming(WireModel):
    name: Name | None = Field(default=None, description="Who it is / Quién es")
    uri: Uri | None = Field(default=None, description="Their address in People, hoard://people/person/<id> / Su dirección en People")
    remember: bool = Field(default=True, description="Recognise this voice in later conversations / Reconocer esta voz en otras conversaciones")
    same_as: str | None = Field(default=None, max_length=20, description="Another voice of this conversation that is the same person / Otra voz de esta conversación que es la misma persona")
    not_person: bool = Field(default=False, description="The proposed name is wrong / El nombre propuesto no es")


class PersonChange(WireModel):
    name: Name | None = None
    uri: str | None = Field(default=None, max_length=400)


class RecordingArguments(WireModel):
    path: str = Field(min_length=1, max_length=4096, description="Absolute path of an audio or video file / Ruta absoluta de un audio o vídeo")
    language: str = Field(default="auto", max_length=35)
    lines: list[Line] | None = Field(default=None, max_length=20_000,
                                     description="Phrases already transcribed, to know who says each one / Frases ya transcritas, para saber quién dice cada una")
    wait_s: float = Field(default=50, ge=0, le=50)


class ConversationArguments(WireModel):
    id: str = Field(min_length=1, max_length=40)
    wait_s: float = Field(default=0, ge=0, le=50)


class NameArguments(Naming):
    id: str = Field(min_length=1, max_length=40, description="Conversation / Conversación")
    voice: str = Field(min_length=1, max_length=20, description="Voice of that conversation (v1, v2…) / Voz de esa conversación (v1, v2…)")


class ForgetArguments(WireModel):
    person: str = Field(min_length=1, max_length=40, description="Id from speakers_people, or «all» / Id de speakers_people, o «all»")


def _file_of(path: str) -> Path:
    file = Path(path)
    if not file.is_absolute() or not file.is_file():
        raise problem("invalid_audio", "Provide the absolute path of a readable audio or video file.",
                      "Indica la ruta absoluta de un audio o vídeo que se pueda leer.")
    return file


def speaker_entry_points(service: Speakers, folder: Path, token: str) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter()
    folder = Path(folder)
    if folder.is_dir():
        for left in folder.glob("speakers-*"):      # from a service that stopped half-way
            left.unlink(missing_ok=True)

    # ---------------------------------------------------------------- live --
    @router.websocket(ROOT + "/stream")
    async def stream(socket: WebSocket):
        """``start`` {title?, source?, id? to go on}, then 16-bit mono sound at 16 kHz, ``skip`` {seconds} for time without
        sound, and ``finish``. Each answer says what changed."""
        await socket.accept()
        waiting: asyncio.Queue = asyncio.Queue()
        worker = CapacityLimiter(1)
        reader = None

        async def read() -> None:
            # Read at once, whatever the network is doing: what piles up while the computer is busy is heard in one go.
            try:
                while True:
                    frame = await asyncio.wait_for(socket.receive(), timeout=IDLE_S)
                    waiting.put_nowait(frame)
                    if frame["type"] == "websocket.disconnect":
                        return
            except TimeoutError:
                waiting.put_nowait({"type": "websocket.disconnect"})

        try:
            opening = json.loads(await asyncio.wait_for(socket.receive_text(), timeout=IDLE_S))
            if opening.get("type") != "start" or opening.get("version", VERSION) != VERSION:
                raise problem("invalid_message", f"Start with {{type: start, version: {VERSION}}}.", "Empieza con un mensaje «start».")
            if opening.get("id"):                       # the line dropped: the conversation goes on where it was
                item = service.get(str(opening["id"]))
            else:
                item = await run_sync(lambda: service.start(title=str(opening.get("title") or "")[:200],
                                                            source=str(opening.get("source") or "")[:120]))
            await socket.send_json({"type": "ready", "version": VERSION, "id": item.id, "seconds": round(item.talk.seconds, 2)})
            reader = asyncio.create_task(read())
            while True:
                frame, sound = await waiting.get(), bytearray()
                while frame.get("bytes") is not None:
                    if len(frame["bytes"]) > MAX_FRAME_BYTES:
                        raise problem("invalid_audio", "Send at most 512 KiB at a time.", "Envía 512 KiB como mucho cada vez.")
                    sound += frame["bytes"]
                    frame = waiting.get_nowait() if not waiting.empty() else {}
                changed = await run_sync(service.feed, item, bytes(sound), limiter=worker) if sound else None
                if frame.get("type") == "websocket.disconnect":
                    return
                if frame.get("text"):
                    order = json.loads(frame["text"])
                    if order.get("type") == "skip":
                        changed = await run_sync(service.skip, item, min(3600.0, float(order.get("seconds") or 0)), limiter=worker) or changed
                    elif order.get("type") == "finish":
                        await run_sync(service.finish, item.id)
                        await socket.send_json({"type": "reviewing", "id": item.id})
                        return
                if changed is not None:
                    await socket.send_json({"type": "turns", **changed})
        except (WebSocketDisconnect, TimeoutError):
            pass
        except (AppError, ValueError) as exc:
            message = exc.message if isinstance(exc, AppError) else "Invalid message."
            code = exc.code if isinstance(exc, AppError) else "invalid_message"
            await socket.send_json({"type": "error", "code": code, "message": message, **(exc.details if isinstance(exc, AppError) else {})})
        finally:
            if reader is not None:
                reader.cancel()
            try:
                await socket.close()
            except RuntimeError:
                pass

    # ---------------------------------------------------------------- known people (before the conversations) --
    @router.get(ROOT + "/people")
    def people() -> dict:
        return {"people": service.people.listing()}

    @router.patch(ROOT + "/people/{person}")
    def change_person(person: str, args: PersonChange) -> dict:
        found = service.people.rename(person, args.name, args.uri)
        if found is None:
            raise problem("not_found", "That voice is not known.", "Esa voz no está guardada.", 404)
        return found

    @router.delete(ROOT + "/people/{person}")
    def forget_person(person: str) -> dict:
        return forget(person)

    @router.get(ROOT + "/status")
    def status() -> dict:
        return {"version": VERSION, **service.health()}

    # ---------------------------------------------------------------- recordings --
    @router.post(ROOT + "/file")
    async def recording(
        request: Request, language: str = Query("auto", min_length=2, max_length=35), wait_s: float = Query(0, ge=0, le=600),
        title: str = Query("", max_length=200),
    ) -> dict:
        """The recording as the body of the request, or ``{path, lines?, language?}`` in JSON with the token of the family."""
        mime = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if mime == "application/json":
            if not check_bearer(request.headers.get("authorization"), token):
                raise AppError("unauthorized", "A family token is required to read a local file.", status=401)
            try:
                args = RecordingArguments.model_validate(await request.json())
            except ValidationError as exc:
                raise problem("invalid_arguments", "Invalid request: " + "; ".join(e["msg"] for e in exc.errors()[:3]), "Petición no válida.") from exc
            lines = [line.model_dump() for line in args.lines] if args.lines is not None else None
            out = await run_in_threadpool(lambda: service.recording(_file_of(args.path), lines=lines, language=args.language, title=title))
        else:
            folder.mkdir(parents=True, exist_ok=True)
            path, size = folder / f"speakers-{uuid4().hex}{MIME_SUFFIX.get(mime, '.bin')}", 0
            try:
                with path.open("wb") as file:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise problem("audio_too_large", "A recording may take up to 2 GiB.", "Una grabación puede ocupar hasta 2 GiB.", 413)
                        file.write(chunk)
                if not size:
                    raise problem("invalid_audio", "Send the recording as the body of the request.", "Envía la grabación en el cuerpo de la petición.")
                out = await run_in_threadpool(lambda: service.recording(path, language=language, owned=True, title=title))
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return await run_in_threadpool(service.view, out["id"], wait_s) if wait_s else out

    # ---------------------------------------------------------------- a conversation --
    @router.get(ROOT + "/{identifier}")
    def look(identifier: str, wait_s: float = Query(0, ge=0, le=600), since_s: float = Query(0, ge=0)) -> dict:
        return service.view(identifier, wait_s, since_s)

    @router.delete(ROOT + "/{identifier}")
    def close(identifier: str) -> dict:
        return service.close(identifier)

    @router.post(ROOT + "/{identifier}/finish")
    def finish(identifier: str) -> dict:
        return service.finish(identifier)

    @router.post(ROOT + "/{identifier}/lines")
    def who_said(identifier: str, args: Lines) -> dict:
        """Who says each line, cut where people change in the middle of one."""
        item = service.get(identifier)
        return {"through_s": round(item.talk.result.through, 2), "final": item.talk.result.final,
                "lines": service.attribute(item, [line.model_dump() for line in args.lines], language=args.language, vocabulary=list(args.vocabulary))}

    @router.post(ROOT + "/{identifier}/own")
    async def own_voice(identifier: str, request: Request) -> dict:
        """Sound of the person at this computer (16-bit, 16 kHz, mono), so that their echo in the call is not a stranger."""
        item, sound = service.get(identifier), await request.body()
        await run_in_threadpool(item.talk.own_voice, sound[:16_000 * 2 * 30])
        return {"ok": True, "seconds": round(item.talk._mine_s, 1)}

    @router.post(ROOT + "/{identifier}/voices/{voice}")
    def name_voice(identifier: str, voice: str, args: Naming) -> dict:
        return name(identifier, voice, args)

    @router.get(ROOT + "/{identifier}/voices/{voice}/sample")
    def sample(identifier: str, voice: str) -> Response:
        """A few seconds where that voice is heard alone."""
        item = service.get(identifier)
        if voice not in item.talk.voices:
            raise problem("not_found", "That voice is not in this conversation.", "Esa voz no está en esta conversación.", 404)
        found = item.talk.best_sample(voice)
        if found is None:
            raise problem("not_found", "There is no clear sample of that voice.", "No hay una muestra clara de esa voz.", 404)
        return Response(item.talk.wav(*found), media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.get(ROOT + "/{identifier}/sound")
    def sound(identifier: str, start_s: float = Query(ge=0), end_s: float = Query(gt=0)) -> Response:
        """The sound between two moments, up to two minutes."""
        item = service.get(identifier)
        return Response(item.talk.wav(start_s, min(end_s, start_s + 120)), media_type="audio/wav", headers={"Cache-Control": "no-store"})

    # ---------------------------------------------------------------- shared by routes and tools --
    def name(identifier: str, voice: str, args: Naming) -> dict:
        item = service.get(identifier)
        if voice not in item.talk.voices or (args.same_as and args.same_as not in item.talk.voices):
            raise problem("not_found", "That voice is not in this conversation.", "Esa voz no está en esta conversación.", 404)
        if args.same_as:
            item.talk.join(voice, args.same_as)
        elif args.not_person:
            item.talk.refuse(voice)
        elif args.name:
            item.talk.name(voice, args.name, uri=args.uri, remember=args.remember, source=item.source or item.id)
        else:
            raise problem("invalid_arguments", "Give a name, another voice, or say that the proposed one is wrong.",
                          "Indica un nombre, otra voz o que el propuesto no es.")
        return service.view(identifier)

    def forget(person: str) -> dict:
        gone = service.people.forget(None if person == "all" else person)
        if not gone and person != "all":
            raise problem("not_found", "That voice is not known.", "Esa voz no está guardada.", 404)
        return {"ok": True, "forgotten": gone}

    def separate(_: object, args: RecordingArguments) -> dict:
        lines = [line.model_dump() for line in args.lines] if args.lines is not None else None
        out = service.recording(_file_of(args.path), lines=lines, language=args.language)
        return service.view(out["id"], args.wait_s)

    tools = (
        Tool("speakers_separate", "Who speaks when in a recording, and who says each phrase / Quién habla en cada momento de una grabación y "
             "quién dice cada frase. Separar voces, hablantes, diarización.",
             RecordingArguments, ann(read_only=True), separate, timeout_s=60, capped=False),
        Tool("speakers_get", "The voices of a conversation being separated, its turns and its lines / Las voces de una conversación, sus turnos y sus frases.",
             ConversationArguments, ann(read_only=True), lambda _, args: service.view(args.id, args.wait_s), timeout_s=60, capped=False),
        Tool("speakers_name", "Say who a voice is, that two voices are one person, or that a proposed name is wrong. It holds for the whole conversation / "
             "Decir de quién es una voz, que dos voces son la misma persona o que el nombre propuesto no es. Vale para toda la conversación.",
             NameArguments, ann(), lambda _, args: name(args.id, args.voice, args), capped=False),
        Tool("speakers_people", "People whose voice is known on this computer / Personas cuya voz está guardada en este ordenador.",
             WireModel, ann(read_only=True), lambda _, args: {"people": service.people.listing()}),
        Tool("speakers_forget", "Delete the voice of one person, or of all / Borrar la voz de una persona, o las de todas.",
             ForgetArguments, ann(destructive=True), lambda _, args: forget(args.person)),
    )
    return router, tools
