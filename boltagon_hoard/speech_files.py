"""A recording of any length in, its text by phrases out. Nothing is kept: the transcript library is for that."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool

from .hoard_link.agentkit import AppError
from .longform import FileJobs
from .transcription import MIME_SUFFIX

MAX_FILE_BYTES = 1024 * 1024 * 1024
MAX_WAIT_S = 600


def _names(vocabulary: str) -> tuple[str, ...]:
    return tuple(term[:128] for term in (part.strip() for part in vocabulary.split(",")) if term)[:128]


def speech_file_routes(files: FileJobs, folder: Path) -> APIRouter:
    router = APIRouter()
    folder = Path(folder)
    if folder.is_dir():
        for left in folder.glob("note-*"):      # from a service that stopped half-way
            left.unlink(missing_ok=True)

    @router.post("/api/speech/file")
    async def transcribe(
        request: Request, language: str = Query("es-ES", min_length=2, max_length=35), wait_s: float = Query(0, ge=0, le=MAX_WAIT_S),
        vocabulary: str = Query("", max_length=8000), words: bool = False,
    ) -> dict:
        mime = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"note-{uuid4().hex}{MIME_SUFFIX.get(mime, '.bin')}"
        size = 0
        try:
            with path.open("wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        raise AppError("audio_too_large", "A recording may take up to 1 GiB.", status=413,
                                       details={"details": {"message_es": "Una grabación puede ocupar hasta 1 GiB."}})
                    out.write(chunk)
            if not size:
                raise AppError("invalid_audio", "Send the recording as the body of the request.", status=422,
                               details={"details": {"message_es": "Envía la grabación en el cuerpo de la petición."}})
            job = files.submit(path, language=language, initial_prompt="", vad=True, word_timestamps=words,
                               vocabulary=_names(vocabulary), owned=True)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return await run_in_threadpool(files.view, job["job_id"], wait_s) if wait_s else job

    @router.get("/api/speech/file/{job_id}")
    def look(job_id: str, wait_s: float = Query(0, ge=0, le=MAX_WAIT_S)) -> dict:
        return files.view(job_id, wait_s)

    @router.delete("/api/speech/file/{job_id}")
    def cancel(job_id: str) -> dict:
        return files.cancel(job_id)

    return router
