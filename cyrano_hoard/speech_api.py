"""Wire contract for the read-only speech normalization tool."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from .contract import WireModel
from .rules.speech import VERSION, Language, _canonical_language, normalize_for_speech


class SpeechNormalizeArguments(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    text: str = Field(max_length=20_000, description="Text to speak / Texto que se va a leer")
    language: str = Field(default="es-ES", description="es-ES, en, en-US or en-GB / es-ES, en, en-US o en-GB")

    _validate_language = field_validator("language")(_canonical_language)


class SpeechNormalizeResult(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    language: Language
    text: str
    changed: bool


def speech_normalize(args: SpeechNormalizeArguments) -> SpeechNormalizeResult:
    normalized = normalize_for_speech(args.text, language=args.language)
    return SpeechNormalizeResult(language=args.language, text=normalized, changed=normalized != args.text)
