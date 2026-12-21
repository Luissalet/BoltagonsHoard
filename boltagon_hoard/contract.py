"""Validate the versioned wire contract and the output of the rules engine."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator
from referencing import Registry
from referencing.exceptions import Unresolvable

from . import VERSION
from .hoard_link.agentkit import AppError
from .hoard_link.idcheck import iban_ok

Version = Literal["cyrano.dictation/v0"]
Text = Annotated[str, Field(min_length=1, max_length=20_000)]
Term = Annotated[str, Field(min_length=1, max_length=128)]
FORMATS = FormatChecker()


@FORMATS.checks("iban")
def check_iban(value: Any) -> bool:
    return not isinstance(value, str) or iban_ok(value)


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Audio(WireModel):
    mime_type: str = Field(min_length=1, max_length=128)
    data_base64: str = Field(min_length=4, max_length=16_777_216)


PersonId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$",
                                description="Person identifier / Identificador de la persona")]


class SpeechOptions(WireModel):
    person_id: PersonId | None = None
    language: str = Field(default="es-ES", min_length=2, max_length=35)
    vocabulary: list[Term] = Field(default_factory=list, max_length=128)
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("vocabulary")
    @classmethod
    def check_vocabulary(cls, vocabulary: list[str]) -> list[str]:
        if any(not term.strip() for term in vocabulary):
            raise ValueError("vocabulary terms must contain non-whitespace characters")
        return vocabulary

class SpeechRequest(SpeechOptions):
    audio: Audio | None = None
    path: str | None = Field(default=None, min_length=1, max_length=4096)
    initial_prompt: str = Field(default="", max_length=1000)
    word_timestamps: bool = Field(default=False, description="Include estimated word intervals in seconds and confidence.")
    vad: bool = True
    fallback: bool = True
    timeout_s: float = Field(default=45.0, ge=0.5, le=45, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_source(self):
        if (self.audio is None) == (self.path is None):
            raise ValueError("provide exactly one of audio or path")
        return self


class SpeechTrace(WireModel):
    route: Literal["resident", "processor", "family", "unavailable"]
    fallback_reason: str | None = None
    model: str | None = None
    gpu: int | None = None
    input_ms: float = Field(ge=0)
    queue_ms: float | None = Field(default=None, ge=0)
    resident_ms: float | None = Field(default=None, ge=0)
    processor_ms: float | None = Field(default=None, ge=0)
    family_ms: float | None = Field(default=None, ge=0)


class SpeechResult(WireModel):
    text: str
    language: str
    duration_s: float | None = Field(ge=0, allow_inf_nan=False)
    ms: float = Field(ge=0, allow_inf_nan=False)
    engine: Literal["faster-whisper", "parakeet", "family"]
    model: str | None = None
    gpu: int | None = None
    trace: SpeechTrace


class SpeechWord(WireModel):
    word: str
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)
    probability: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


class TimedSpeechResult(SpeechResult):
    words: list[SpeechWord]


class DictationOptions(SpeechOptions):
    field_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}, alias="schema",
    )

    @field_validator("field_schema")
    @classmethod
    def check_field_schema(cls, schema: dict[str, Any]) -> dict[str, Any]:
        if schema.get("type") != "object":
            raise ValueError("schema.type must be object")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValueError(f"invalid field schema: {exc.message}") from exc
        return schema


class UploadTurn(WireModel):
    version: Version
    text: Text | None = None
    audio: Audio | None = None
    is_final: bool = True
    context: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_input(self):
        provided = self.model_fields_set.intersection({"text", "audio"})
        if len(provided) != 1 or (self.text is None and self.audio is None):
            raise ValueError("provide exactly one of text or audio")
        if self.text is not None and not self.text.strip():
            raise ValueError("text must contain non-whitespace characters")
        return self


class DictationRequest(DictationOptions, UploadTurn):
    pass


class TextArguments(DictationOptions):
    version: Version = VERSION
    text: Text
    is_final: bool = True

    @field_validator("text")
    @classmethod
    def check_text(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("text must contain non-whitespace characters")
        return text


class AudioArguments(DictationOptions):
    version: Version = VERSION
    path: str = Field(min_length=1, max_length=4096)
    is_final: bool = True


class Edit(WireModel):
    op: Literal["replace"]
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str


class RulesResult(WireModel):
    text: str
    fields: dict[str, Any] = Field(default_factory=dict)
    operations: list[Edit] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    warnings: list[str] = Field(default_factory=list)
    ambiguities: dict[str, list[Any]] = Field(default_factory=dict)
    retracted_fields: list[str] = Field(default_factory=list)
    evidence: dict[str, str] = Field(default_factory=dict)
    field_confidence: dict[str, Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]] = Field(default_factory=dict)


class Timings(WireModel):
    transcription: float | None
    rules: float
    rewrite: float = 0
    validation: float
    total: float


class FieldValue(WireModel):
    value: Any
    quote: str | None
    validation: Literal["valid"] = "valid"
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


class Ambiguity(WireModel):
    field: str
    candidates: list[Any]


class DictationResult(WireModel):
    _retracted_fields: set[str] = PrivateAttr(default_factory=set)

    version: Version = VERSION
    raw_transcript: str
    text_clean: str
    edits: list[Edit]
    fields: dict[str, FieldValue]
    missing: list[str]
    ambiguous: list[Ambiguity]
    changed: list[str]
    is_final: bool
    timings_ms: Timings
    transcription_trace: SpeechTrace | None = None
    warnings: list[str] = Field(default_factory=list)


class SessionOpen(DictationOptions):
    version: Version = VERSION


class SessionRef(WireModel):
    session_id: str = Field(min_length=1, max_length=80)


class SessionFix(WireModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    clear: list[str] = Field(default_factory=list)
    revision: int | None = Field(default=None, ge=0)


class SessionUndo(WireModel):
    undo_token: str = Field(min_length=1, max_length=80)


class SessionTurn(UploadTurn):
    revision: int | None = Field(default=None, ge=0)


class SessionAgentTurn(SessionRef):
    text: Text | None = None
    path: str | None = Field(default=None, min_length=1, max_length=4096)
    context: dict[str, Any] = Field(default_factory=dict)
    revision: int | None = Field(default=None, ge=0)
    is_final: bool = True

    @model_validator(mode="after")
    def check_input(self):
        if (self.text is None) == (self.path is None):
            raise ValueError("provide exactly one of text or path")
        if self.text is not None and not self.text.strip():
            raise ValueError("text must contain non-whitespace characters")
        return self


class SessionAgentFix(SessionRef, SessionFix):
    pass


class SessionAgentUndo(SessionRef, SessionUndo):
    pass


class SessionView(WireModel):
    session_id: str
    state: Literal["active", "cancelled", "removed"]
    revision: int
    expires_in_s: int
    result: DictationResult | None
    undo_token: str | None = None


def checked_fields(values: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    validator = Draft202012Validator(
        schema, format_checker=FORMATS, registry=Registry(),
    )
    properties = schema.get("properties", {})
    fields = {}
    for name, value in values.items():
        if name not in properties:
            continue
        try:
            valid = validator.evolve(schema=properties[name]).is_valid(value)
        except Unresolvable as exc:
            raise AppError(
                "invalid_schema", "The field schema references an unavailable definition.",
                status=422,
            ) from exc
        if valid:
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError):
                continue
            fields[name] = value
    return fields


def checked_operations(operations: list[Edit], draft: object) -> list[Edit]:
    if not isinstance(draft, str):
        return []
    ordered = sorted(operations, key=lambda edit: (edit.start, edit.end))
    previous_end = -1
    for edit in ordered:
        if edit.start < previous_end or not edit.start <= edit.end <= len(draft):
            return []
        previous_end = edit.end
    return ordered
