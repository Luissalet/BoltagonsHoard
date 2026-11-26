"""Validate the versioned wire contract and result of the rules engine."""

from __future__ import annotations

from typing import Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, model_validator
from referencing import Registry

from . import VERSION

Version = Literal["cyrano.dictation/v0"]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Audio(WireModel):
    mime_type: str = Field(min_length=1, max_length=128)
    data_base64: str = Field(min_length=4, max_length=16_777_216)


class DictationRequest(WireModel):
    version: Version
    text: str | None = Field(default=None, min_length=1, max_length=20_000)
    audio: Audio | None = None
    language: str = Field(default="es-ES", min_length=2, max_length=35)
    vocabulary: list[str] = Field(default_factory=list, max_length=128)
    field_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}, alias="schema",
    )
    context: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_input(self):
        provided = self.model_fields_set.intersection({"text", "audio"})
        if len(provided) != 1 or (self.text is None and self.audio is None):
            raise ValueError("provide exactly one of text or audio")
        if self.text is not None and not self.text.strip():
            raise ValueError("text must contain non-whitespace characters")
        if any(not term.strip() or len(term) > 128 for term in self.vocabulary):
            raise ValueError("vocabulary terms must contain 1 to 128 characters")
        if self.field_schema.get("type") != "object":
            raise ValueError("schema.type must be object")
        try:
            Draft202012Validator.check_schema(self.field_schema)
        except SchemaError as exc:
            raise ValueError(f"invalid field schema: {exc.message}") from exc
        return self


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


class Timings(WireModel):
    transcription: float | None
    rules: float
    total: float


class DictationResult(RulesResult):
    version: Version = VERSION
    missing: list[str]
    timings_ms: Timings


def checked_fields(values: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    validator = Draft202012Validator(schema, registry=Registry())
    return {
        name: value for name, value in values.items()
        if name in schema.get("properties", {})
        and validator.evolve(schema=schema["properties"][name]).is_valid(value)
    }
