"""Per-person speech dictionaries with revision-checked edits."""

from __future__ import annotations

import hashlib
from pathlib import Path
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter
from pydantic import Field, ValidationError, field_validator

from .contract import PersonId, WireModel
from .hoard_link.agentkit import AppError, Tool, ann
from .hoard_link.atomic import write_json_atomic
from .rules.pronunciation import spoken_term, written_term


Revision = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class PronunciationEntry(WireModel):
    written: str
    spoken: str

    _written = field_validator("written")(written_term)
    _spoken = field_validator("spoken")(spoken_term)


class DictionaryPerson(WireModel):
    person_id: PersonId


class DictionaryReplace(DictionaryPerson):
    expected_revision: Revision | None
    entries: list[PronunciationEntry] = Field(max_length=64)

    @field_validator("entries")
    @classmethod
    def validate_entries(cls, entries: list[PronunciationEntry]) -> list[PronunciationEntry]:
        if len({entry.written.casefold() for entry in entries}) != len(entries):
            raise ValueError("Each written term may appear once / Cada término puede aparecer una sola vez")
        return entries


class DictionaryUndo(DictionaryPerson):
    undo_token: Revision


class DictionaryRecord(WireModel):
    revision: Revision | None = None
    entries: list[PronunciationEntry] = Field(default_factory=list)
    previous: list[PronunciationEntry] | None = None


def _error(code: str, en: str, es: str, status: int) -> AppError:
    return AppError(code, en, status=status, details={"details": {"message_es": es}})


class PronunciationDictionaries:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = Lock()

    def _path(self, person_id: str) -> Path:
        identifier = hashlib.sha256(person_id.encode()).hexdigest()
        return self.folder / f"{identifier}.json"

    def _read(self, person_id: str) -> DictionaryRecord:
        try:
            return DictionaryRecord.model_validate_json(self._path(person_id).read_bytes())
        except FileNotFoundError:
            return DictionaryRecord()
        except (OSError, ValidationError) as exc:
            raise _error("pronunciation_storage", "The dictionary could not be read.",
                         "No se ha podido leer el diccionario.", 503) from exc

    def _save(self, person_id: str, record: DictionaryRecord) -> None:
        try:
            write_json_atomic(self._path(person_id), record.model_dump())
        except OSError as exc:
            raise _error("pronunciation_storage", "The dictionary could not be saved.",
                         "No se ha podido guardar el diccionario.", 503) from exc

    @staticmethod
    def _view(person_id: str, record: DictionaryRecord) -> dict:
        return {"person_id": person_id, "revision": record.revision,
                "entries": [entry.model_dump() for entry in record.entries]}

    def words(self, person_id: str | None) -> dict[str, str]:
        if person_id is None:
            return {}
        return {entry.written: entry.spoken for entry in self._read(person_id).entries}

    def read(self, args: DictionaryPerson) -> dict:
        return self._view(args.person_id, self._read(args.person_id))

    def replace(self, args: DictionaryReplace) -> dict:
        with self.lock:
            current = self._read(args.person_id)
            if args.expected_revision != current.revision:
                raise _error("pronunciation_changed", "Read the current dictionary before saving.",
                             "Lee el diccionario actual antes de guardar.", 409)
            if args.entries == current.entries:
                return {**self._view(args.person_id, current), "changed": False}
            record = DictionaryRecord(revision=uuid4().hex, entries=args.entries, previous=current.entries)
            self._save(args.person_id, record)
            return {**self._view(args.person_id, record), "changed": True, "undo": {
                "tool": "pronunciation_undo", "arguments": {"person_id": args.person_id, "undo_token": record.revision},
            }}

    def undo(self, args: DictionaryUndo) -> dict:
        with self.lock:
            current = self._read(args.person_id)
            if current.revision != args.undo_token or current.previous is None:
                raise _error("pronunciation_changed", "This change can no longer be undone.",
                             "Este cambio ya no se puede deshacer.", 409)
            record = DictionaryRecord(revision=uuid4().hex, entries=current.previous)
            self._save(args.person_id, record)
            return self._view(args.person_id, record)

    def entry_points(self) -> tuple[APIRouter, tuple[Tool, ...]]:
        router = APIRouter(prefix="/api/speech/pronunciations")
        router.post("/read")(self.read)
        router.post("/replace")(self.replace)
        router.post("/undo")(self.undo)
        tools = (
            Tool("pronunciation_read", "Read a person's pronunciations / Leer su diccionario de pronunciación.",
                 DictionaryPerson, ann(read_only=True), lambda _, args: self.read(args), capped=False),
            Tool("pronunciation_replace", "Save a person's pronunciations / Guardar su diccionario de pronunciación.",
                 DictionaryReplace, ann(draft_safe=True), lambda _, args: self.replace(args), capped=False),
            Tool("pronunciation_undo", "Undo a dictionary change / Deshacer un cambio en el diccionario.",
                 DictionaryUndo, ann(), lambda _, args: self.undo(args), capped=False),
        )
        return router, tools
