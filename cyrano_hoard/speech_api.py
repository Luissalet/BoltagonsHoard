"""Wire contract for the read-only speech normalization tool."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import Field, field_validator

from .contract import PersonId, WireModel
from .hoard_link.agentkit import AppError
from .rules.pronunciation import InvalidSpeechMarkup
from .rules.speech import VERSION, Language, _canonical_language, normalize_for_speech


class SpeechNormalizeArguments(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    text: str = Field(max_length=20_000, description="Text to speak / Texto que se va a leer")
    language: str = Field(default="es-ES", description="es-ES, en, en-US or en-GB / es-ES, en, en-US o en-GB")

    person_id: PersonId | None = None

    _validate_language = field_validator("language")(_canonical_language)


class SpeechNormalizeResult(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    language: Language
    text: str
    changed: bool


def invalid_markup(exc: InvalidSpeechMarkup) -> AppError:
    return AppError("invalid_speech_markup", str(exc), status=422, details={"details": {
        "message_es": "Revisa la pronunciación en línea y la duración de las pausas.",
    }})


def speech_normalize(
    args: SpeechNormalizeArguments, dictionary: Mapping[str, str] | None = None,
) -> SpeechNormalizeResult:
    try:
        normalized = normalize_for_speech(args.text, language=args.language, dictionary=dictionary)
    except InvalidSpeechMarkup as exc:
        raise invalid_markup(exc) from exc
    return SpeechNormalizeResult(language=args.language, text=normalized, changed=normalized != args.text)
