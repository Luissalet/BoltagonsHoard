"""HTTP routes and agent tools of the transcript library."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contract import PersonId, Term
from .hoard_link.agentkit import Tool, ann
from .hoard_link.atomic import write_text_atomic
from .hoard_link.fam_proposals import rehearsing
from .sound import shape
from .transcripts import MAX_MEDIA_BYTES, TranscriptLibrary, content_disposition, problem

Language = Field(default=None, min_length=2, max_length=35)
TranscriptId = Field(min_length=1, max_length=64)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SegmentInput(Model):
    key: str | None = Field(None, max_length=64)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=1)
    text: str = Field(max_length=20_000)
    speaker: str | None = Field(None, max_length=80)
    language: str | None = Field(None, max_length=35)
    words: list[dict[str, Any]] | None = None


class TranscriptCreate(Model):
    title: str = Field("", max_length=200)
    path: str | None = Field(None, min_length=1, max_length=4096, description="Absolute path of a recording on this computer.")
    segments: list[SegmentInput] | None = Field(None, description="Phrases already transcribed, with times in milliseconds.")
    document: str = Field("", max_length=400_000, description="Final text, when there is no recording to transcribe.")
    language: str = Field("auto", min_length=2, max_length=35)
    vocabulary: list[Term] = Field(default_factory=list, max_length=128)
    person_id: PersonId | None = None
    initial_prompt: str = Field("", max_length=1000)
    start_ms: int = Field(0, ge=0)
    end_ms: int | None = Field(None, ge=1)
    source: Literal["upload", "dictation", "agent"] = "upload"

    @model_validator(mode="after")
    def check_interval(self):
        if self.end_ms is not None and self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be after start_ms")
        return self


class TranscriptPatch(Model):
    title: str | None = Field(None, max_length=200)
    document: str | None = Field(None, max_length=400_000)
    revision: int | None = Field(None, ge=1)


class SegmentsPut(Model):
    segments: list[SegmentInput]
    revision: int | None = Field(None, ge=1)


class SegmentPatch(Model):
    text: str | None = Field(None, max_length=20_000)
    speaker: str | None = Field(None, max_length=80)
    language: str | None = Field(None, max_length=35)
    start_ms: int | None = Field(None, ge=0)
    end_ms: int | None = Field(None, ge=1)
    revision: int | None = Field(None, ge=1)


class SegmentAction(Model):
    word: int | None = Field(None, ge=1, description="For split: index of the first word of the second phrase.")
    language: str | None = Field(None, max_length=35)
    revision: int | None = Field(None, ge=1)


class ReplaceText(Model):
    find: str = Field(min_length=1, max_length=200)
    replacement: str = Field(max_length=200)
    speaker: bool = Field(False, description="Rename a speaker in place of correcting the text.")
    revision: int | None = Field(None, ge=1)


class SendRequest(Model):
    target: Literal["minutes", "atlas"]
    project_id: str | None = Field(None, min_length=1, max_length=200)
    start: bool = Field(True, description="Open the destination app from the Hub when it is closed.")


class OpenRequest(Model):
    uri: str = Field(pattern=r"^hoard://", max_length=2000)


class RetryRequest(Model):
    language: str | None = Field(None, min_length=2, max_length=35)


class Preferences(Model):
    language: str = Field("es-ES", min_length=2, max_length=35)
    vocabulary: list[Term] = Field(default_factory=list, max_length=128)
    auto_copy: bool = True
    commands: bool = True
    keep: bool = True
    pause_ms: int = Field(900, ge=300, le=5000)


class TranscriptRef(Model):
    transcript_id: str = TranscriptId


class TranscriptList(Model):
    query: str = Field("", max_length=200)
    limit: int = Field(30, ge=1, le=200)
    offset: int = Field(0, ge=0)


class TranscriptGet(TranscriptRef):
    words: bool = Field(False, description="Include the interval of every word.")


class TranscriptEdit(TranscriptRef):
    action: Literal["edit", "merge", "split", "remove", "replace", "rename", "recognise", "undo", "retry", "cancel", "delete", "restore"]
    key: str | None = Field(None, max_length=64, description="Phrase key for edit, merge, split, remove and recognise.")
    text: str | None = Field(None, max_length=20_000)
    speaker: str | None = Field(None, max_length=80)
    language: str | None = Field(None, max_length=35)
    start_ms: int | None = Field(None, ge=0)
    end_ms: int | None = Field(None, ge=1)
    word: int | None = Field(None, ge=1)
    find: str | None = Field(None, max_length=200)
    replacement: str | None = Field(None, max_length=200)
    title: str | None = Field(None, max_length=200)
    document: str | None = Field(None, max_length=400_000)
    revision: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def check_action(self):
        if self.action in ("edit", "merge", "split", "remove", "recognise") and not self.key:
            raise ValueError("key is required for this action")
        if self.action == "split" and self.word is None:
            raise ValueError("word is required to split a phrase")
        if self.action == "replace" and (not self.find or self.replacement is None):
            raise ValueError("find and replacement are required")
        return self


class TranscriptExport(TranscriptRef):
    format: Literal["srt", "vtt", "txt", "md", "json"] = "srt"
    speakers: bool = True


class TranscriptSend(TranscriptRef, SendRequest):
    pass


class Ref(Model):
    uri: str = Field(min_length=1, max_length=2000)
    revision: str = Field(max_length=300)
    locator: str | None = Field(None, max_length=500)


class Asset(Model):
    file: Ref
    mime: str = Field(min_length=1, max_length=128)
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    size_bytes: int = Field(ge=1)


class TimedPayload(Model):
    audio: Asset
    language: str = Field("auto", min_length=2, max_length=35)
    start_ms: int = Field(0, ge=0)
    end_ms: int = Field(ge=1)
    title: str | None = Field(None, max_length=200)


class TimedTranscript(Model):
    v: Literal[1]
    request_id: str = Field(min_length=1, max_length=200)
    flow_id: str = Field(min_length=1, max_length=200)
    origin: Ref
    scope: dict[str, str]
    project: Ref
    payload: TimedPayload


class DeliveryGet(Model):
    request_id: str = Field(min_length=1, max_length=200)


class PreferenceStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = Lock()

    def read(self) -> Preferences:
        try:
            return Preferences.model_validate(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return Preferences()

    def write(self, value: Preferences) -> Preferences:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(self.path, json.dumps(value.model_dump(), ensure_ascii=False, indent=1))
        return value


def _phrases(segments: list[SegmentInput] | None) -> list[dict] | None:
    return None if segments is None else [item.model_dump(exclude_none=True) for item in segments]


def edit_tool(library: TranscriptLibrary, args: TranscriptEdit) -> dict:
    if rehearsing() and args.action in ("recognise", "retry", "cancel", "delete", "restore"):
        raise problem("not_a_correction", f"{args.action} cannot be proposed. Repeat it with _mode: \"apply\".",
                      f"{args.action} no se puede proponer. Repítelo con _mode: \"apply\".", 409)
    i, key, revision = args.transcript_id, args.key, args.revision
    if args.action == "edit":
        return library.edit(i, key, text=args.text, speaker=args.speaker, language=args.language, start_ms=args.start_ms,
                            end_ms=args.end_ms, revision=revision)
    if args.action == "merge":
        return library.merge(i, key, revision)
    if args.action == "split":
        return library.split(i, key, args.word, revision)
    if args.action == "remove":
        return library.remove_segment(i, key, revision)
    if args.action == "replace":
        return library.replace_text(i, args.find, args.replacement, revision=revision)
    if args.action == "rename":
        return library.rename(i, title=args.title, document=args.document, revision=revision)
    if args.action == "recognise":
        return library.listen_again(i, key, args.language)
    if args.action == "retry":
        return library.retry(i, args.language)
    return getattr(library, args.action)(i)


def transcript_entry_points(library: TranscriptLibrary, preferences: PreferenceStore) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api")

    def create(args: TranscriptCreate, source: str | None = None) -> dict:
        values = args.model_dump(exclude={"segments", "source", "vocabulary"})
        return library.create(**values, segments=_phrases(args.segments), source=source or args.source,
                              vocabulary=args.vocabulary or preferences.read().vocabulary)

    @router.get("/dictation/preferences")
    def read_preferences() -> Preferences:
        return preferences.read()

    @router.put("/dictation/preferences")
    def write_preferences(args: Preferences) -> Preferences:
        return preferences.write(args)

    @router.get("/transcripts")
    def listing(query: str = Query("", max_length=200), limit: int = Query(60, ge=1, le=200), offset: int = Query(0, ge=0)):
        return library.listing(query, limit, offset)

    @router.post("/transcripts", status_code=201)
    def create_route(args: TranscriptCreate):
        return create(args)

    @router.post("/transcripts/upload", status_code=201)
    async def upload(
        request: Request, name: str = Query(min_length=1, max_length=255), title: str = Query("", max_length=200),
        language: str = Query("auto", min_length=2, max_length=35), vocabulary: str = Query("", max_length=4000),
    ):
        """Receive the bytes of a recording as the request body and queue its transcription."""
        transcript_id, target = await run_in_threadpool(library.incoming, Path(name).name)
        digest, size = hashlib.sha256(), 0
        partial = target.with_suffix(target.suffix + ".part")
        try:
            with partial.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_MEDIA_BYTES:
                        raise problem("too_large", "The recording is larger than 4 GiB.", "La grabación supera los 4 GiB.", 413)
                    digest.update(chunk)
                    await run_in_threadpool(output.write, chunk)
            if not size:
                raise problem("invalid_audio", "The recording is empty.", "La grabación está vacía.")
            partial.replace(target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        terms = [term.strip()[:128] for term in vocabulary.split(",") if term.strip()][:128]
        return await run_in_threadpool(
            library.create, transcript_id=transcript_id, file=target, name=Path(name).name, title=title, language=language,
            vocabulary=terms or preferences.read().vocabulary, sha256=digest.hexdigest())

    @router.post("/transcripts/{transcript_id}/recording", status_code=201)
    async def add_recording(transcript_id: str, request: Request, name: str = Query(min_length=1, max_length=255)):
        """Keep the sound of a dictation next to its phrases."""
        _, target = await run_in_threadpool(library.incoming, Path(name).name)
        digest, size = hashlib.sha256(), 0
        try:
            with target.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    digest.update(chunk)
                    await run_in_threadpool(output.write, chunk)
            return await run_in_threadpool(library.attach, transcript_id, target, Path(name).name, digest.hexdigest())
        except BaseException:
            target.unlink(missing_ok=True)
            raise

    @router.get("/transcripts/projects")
    def projects():
        return {"items": library.reachable_projects()}

    @router.post("/transcripts/open")
    def open_destination(args: OpenRequest):
        return library.open_uri(args.uri) if library.open_uri else {"ok": False, "reason": "no_hub"}

    @router.get("/transcripts/{transcript_id}")
    def view(transcript_id: str, words: bool = False):
        return library.view(transcript_id, words=words)

    @router.patch("/transcripts/{transcript_id}")
    def rename(transcript_id: str, args: TranscriptPatch):
        return library.rename(transcript_id, title=args.title, document=args.document, revision=args.revision)

    @router.delete("/transcripts/{transcript_id}")
    def delete(transcript_id: str):
        return library.delete(transcript_id)

    @router.put("/transcripts/{transcript_id}/segments")
    def put_segments(transcript_id: str, args: SegmentsPut):
        return library.replace_segments(transcript_id, _phrases(args.segments), args.revision)

    @router.patch("/transcripts/{transcript_id}/segments/{key}")
    def patch_segment(transcript_id: str, key: str, args: SegmentPatch):
        return library.edit(transcript_id, key, **args.model_dump())

    @router.delete("/transcripts/{transcript_id}/segments/{key}")
    def remove_segment(transcript_id: str, key: str, revision: int | None = None):
        return library.remove_segment(transcript_id, key, revision)

    @router.post("/transcripts/{transcript_id}/segments/{key}/{action}")
    def segment_action(transcript_id: str, key: str, action: Literal["merge", "split", "recognise"], args: SegmentAction):
        if action == "merge":
            return library.merge(transcript_id, key, args.revision)
        if action == "recognise":
            return library.listen_again(transcript_id, key, args.language)
        if args.word is None:
            raise problem("invalid_split", "Choose a word inside the phrase.", "Elige una palabra dentro de la frase.")
        return library.split(transcript_id, key, args.word, args.revision)

    @router.post("/transcripts/{transcript_id}/replace")
    def replace(transcript_id: str, args: ReplaceText):
        return library.replace_text(transcript_id, args.find, args.replacement, speaker=args.speaker, revision=args.revision)

    @router.post("/transcripts/{transcript_id}/undo")
    def undo(transcript_id: str):
        return library.undo(transcript_id)

    @router.post("/transcripts/{transcript_id}/retry")
    def retry(transcript_id: str, args: RetryRequest):
        return library.retry(transcript_id, args.language)

    @router.post("/transcripts/{transcript_id}/cancel")
    def cancel(transcript_id: str):
        return library.cancel(transcript_id)

    @router.post("/transcripts/{transcript_id}/restore")
    def restore(transcript_id: str):
        return library.restore(transcript_id)

    @router.post("/transcripts/{transcript_id}/send")
    def send(transcript_id: str, args: SendRequest):
        return library.send(transcript_id, args.target, args.project_id, args.start)

    @router.get("/transcripts/{transcript_id}/media")
    def media(transcript_id: str):
        path, info = library.media_file(transcript_id)
        return FileResponse(path, media_type=info["mime"], headers={"Cache-Control": "no-cache"})

    @router.get("/transcripts/{transcript_id}/shape")
    def sound_shape(transcript_id: str):
        path, _ = library.media_file(transcript_id)
        try:
            return shape(path, library.folder / "sound", transcript_id)
        except Exception as exc:  # noqa: BLE001 - the page draws the phrases without it
            raise problem("shape_unavailable", "The sound could not be drawn.", "No se ha podido dibujar el sonido.", 503,
                          cause=type(exc).__name__) from exc

    @router.get("/transcripts/{transcript_id}/export")
    def export(transcript_id: str, format: str = "srt", speakers: bool = True):
        text, name, mime = library.export(transcript_id, format, speakers=speakers)
        return Response(text, media_type=f"{mime}; charset=utf-8", headers={"Content-Disposition": content_disposition(name)})

    def export_tool(_, args: TranscriptExport) -> dict:
        text, name, mime = library.export(args.transcript_id, args.format, speakers=args.speakers)
        return {"name": name, "mime": mime, "text": text}

    tools = (
        Tool("transcript_create", "Keep a local recording, phrases or a text in the library and transcribe it with phrase times / "
             "Guardar una grabación local y transcribirla por frases.", TranscriptCreate, ann(draft_safe=True),
             lambda _, args: create(args, "agent")),
        Tool("transcript_list", "List or search kept transcripts and dictations / Buscar transcripciones y dictados.",
             TranscriptList, ann(read_only=True), lambda _, args: library.listing(args.query, args.limit, args.offset), fit_items=True),
        Tool("transcript_get", "Read a transcript with its phrases, times, speakers and deliveries / Leer una transcripción.",
             TranscriptGet, ann(read_only=True), lambda _, args: library.view(args.transcript_id, words=args.words), capped=False),
        Tool("transcript_edit", "Correct, join, split, remove or recognise a phrase again; replace a name everywhere; rename, undo, "
             "retry, cancel, delete or restore / Corregir una transcripción conservando sus tiempos.",
             TranscriptEdit, ann(), lambda _, args: edit_tool(library, args), timeout_s=90, capped=False),
        Tool("transcript_export", "Export as subtitles (srt, vtt), text, Markdown or JSON phrases / Exportar subtítulos o texto.",
             TranscriptExport, ann(read_only=True), export_tool, capped=False),
        Tool("transcript_send", "Send the phrases to Talos as meeting minutes, or the recording and its phrases to an Atlas project / "
             "Enviar a actas o a un proyecto.", TranscriptSend, ann(),
             lambda _, args: library.send(args.transcript_id, args.target, args.project_id, args.start), timeout_s=150, capped=False),
        Tool("timed_transcript", "Family handoff v1: transcribe an interval of an Atlas recording and file its timed phrases as JSON. "
             "Poll family_delivery_get while pending / Entregar segmentos temporizados de una grabación.",
             TimedTranscript, ann(idempotent=True),
             lambda _, args: library.timed_transcript(args.model_dump(exclude_none=True)), timeout_s=120, capped=False),
        Tool("family_delivery_get", "Recover the receipt of an earlier family request by its ID / Recuperar el recibo de una entrega.",
             DeliveryGet, ann(read_only=True), lambda _, args: library.delivery(args.request_id), timeout_s=120, capped=False),
    )
    return router, tools
