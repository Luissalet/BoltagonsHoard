"""Wire contract for the read-only speech normalization tool."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import Field, field_validator

from .contract import PersonId, WireModel
from .hoard_link.agentkit import AppError
from .rules.pronunciation import InvalidSpeechMarkup
from .listening_text import script
from .rules.speech import VERSION, Language, _canonical_language, normalize_for_speech, prepare_for_reading
from .rules.wording import plain


class SpeechNormalizeArguments(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    text: str = Field(max_length=20_000, description="Text to speak / Texto que se va a leer")
    language: str = Field(default="es-ES", description="es-ES, en, en-US or en-GB / es-ES, en, en-US o en-GB")

    style: Literal["exact", "listen"] = Field(
        default="exact", description="exact: the same text with its figures in words. listen: a page or document as it should be read aloud, "
                                     "without menus, notes or captions and with what was left out in skipped / listen: para escuchar")

    person_id: PersonId | None = None

    _validate_language = field_validator("language")(_canonical_language)


class SpeechNormalizeResult(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    language: Language
    text: str
    changed: bool


class ListenTextResult(SpeechNormalizeResult):
    skipped: list[dict]


def invalid_markup(exc: InvalidSpeechMarkup) -> AppError:
    return AppError("invalid_speech_markup", str(exc), status=422, details={"details": {
        "message_es": "Revisa la pronunciación en línea y la duración de las pausas.",
    }})


def speech_normalize(
    args: SpeechNormalizeArguments, dictionary: Mapping[str, str] | None = None,
) -> SpeechNormalizeResult:
    try:
        if args.style == "listen":
            made = script(args.text, lang=args.language)
            said = [plain(prepare_for_reading(line.spoken, language=args.language, dictionary=dictionary)) for line in made.phrases]
            breaks = ["\n\n" if line.paragraph != before.paragraph else " " for before, line in zip(made.phrases, made.phrases[1:])]
            text = "".join(part for pair in zip(said, [*breaks, ""]) for part in pair)
            return ListenTextResult(language=args.language, text=text, changed=text != args.text, skipped=[item.wire() for item in made.skipped])
        normalized = normalize_for_speech(args.text, language=args.language, dictionary=dictionary)
    except InvalidSpeechMarkup as exc:
        raise invalid_markup(exc) from exc
    return SpeechNormalizeResult(language=args.language, text=normalized, changed=normalized != args.text)
