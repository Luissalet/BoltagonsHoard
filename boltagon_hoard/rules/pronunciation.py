"""Inline controls and literal dictionary entries for speech preparation."""

from __future__ import annotations

import re
from unicodedata import normalize


WORD = r"[^\W_]+(?:[.'’-][^\W_]+)*"
WRITTEN = re.compile(rf"{WORD}(?: {WORD})*")
SPOKEN_WORD = r"[^\W\d_]+(?:['’-][^\W\d_]+)*"
SPOKEN = re.compile(rf"{SPOKEN_WORD}(?: {SPOKEN_WORD})*")
MARKER = r"\[\[(?P<control>[^\[\]\r\n]+)\]\]"
PAUSE = re.compile(r"pause:([0-9]{1,4})ms")
MAX_PAUSE_MS = 5000
MAX_TOTAL_PAUSE_MS = 120_000
MAX_TERM = 80


class InvalidSpeechMarkup(ValueError):
    pass


def written_term(value: str) -> str:
    normalized = " ".join(normalize("NFC", value).split())
    if len(normalized) > MAX_TERM or not WRITTEN.fullmatch(normalized) or not any(c.isalpha() for c in normalized):
        raise ValueError("Use a name or acronym / Usa un nombre o una sigla")
    return normalized


def spoken_term(value: str) -> str:
    normalized = " ".join(normalize("NFC", value).split())
    if len(normalized) > MAX_TERM or not SPOKEN.fullmatch(normalized):
        raise ValueError("Use letters and spaces for the pronunciation / Usa letras y espacios para la pronunciación")
    return normalized


def parse_control(control: str) -> int | str | None:
    if control.startswith("pause:"):
        match = PAUSE.fullmatch(control)
        if match is None or not 1 <= int(match[1]) <= MAX_PAUSE_MS:
            raise InvalidSpeechMarkup("Use [[pause:350ms]] with a duration from 1 to 5000 ms")
        return int(match[1])
    if "|" in control:
        written, spoken = control.split("|", 1)
        try:
            written_term(written)
            return spoken_term(spoken)
        except ValueError as exc:
            raise InvalidSpeechMarkup("Use [[written|spoken]] with a name and its pronunciation") from exc
    return None
