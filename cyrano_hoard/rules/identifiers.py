"""Dates and IBAN heard in Spanish."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
import re

from ..hoard_link.idcheck import iban_ok
from .quantities import NUMBER, NUMBER_WORDS, fold, number_value, word_integer


_MONTHS = dict(zip(
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
    range(1, 13),
))
_MONTHS["setiembre"] = 9
_WEEKDAYS = dict(zip("lunes martes miercoles jueves viernes sabado domingo".split(), range(7)))
_RELATIVE = {"hoy": 0, "mañana": 1, "pasado mañana": 2, "ayer": -1}
_MONTH = "|".join(_MONTHS)
SPOKEN_DATE = rf"(?:primero|{NUMBER})\s+de\s+(?:{_MONTH})(?:\s+(?:de|del)\s+{NUMBER})?"
_SPOKEN_DATE = re.compile(
    rf"(?P<day>primero|{NUMBER})\s+de\s+(?P<month>{_MONTH})"
    rf"(?:\s+(?:de|del)\s+(?P<year>{NUMBER}))?"
)
_NUMERIC_DATE = re.compile(r"(?<![\w/])(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{4})(?![\w/])")
_RELATIVE_DATE = re.compile(r"\b(?:" + "|".join((*_RELATIVE, *(f"(?:el )?proximo {day}" for day in _WEEKDAYS))) + r")\b")


def date_value(text: str, reference: date | None) -> str | None:
    value = re.sub(r"^el\s+", "", fold(text).strip())
    if _NUMERIC_DATE.fullmatch(value):
        if len(value) == 10 and value[4] == "-":
            year, month, day = map(int, value.split("-"))
        else:
            day, month, year = map(int, re.split(r"[/.-]", value))
    elif value in _RELATIVE or value.startswith("proximo ") and value[8:] in _WEEKDAYS:
        if reference is None:
            return None
        days = _RELATIVE[value] if value in _RELATIVE else (_WEEKDAYS[value[8:]] - reference.weekday()) % 7 or 7
        try:
            return (reference + timedelta(days=days)).isoformat()
        except OverflowError:
            return None
    else:
        parsed = _SPOKEN_DATE.fullmatch(value)
        if not parsed:
            return None
        spelled_day, spelled_month, spelled_year = parsed.group("day", "month", "year")
        day = 1 if spelled_day == "primero" else number_value(spelled_day)
        month = _MONTHS[spelled_month]
        year = number_value(spelled_year) if spelled_year else reference.year if reference else None
        if day is None or year is None or day != int(day) or year != int(year):
            return None
    try:
        return date(int(year), month, int(day)).isoformat()
    except ValueError:
        return None


def date_mentions(text: str, reference: date | None) -> list[tuple[str, str]]:
    folded = fold(text)
    return [
        (value, text[match.start():match.end()]) for pattern in (_NUMERIC_DATE, _SPOKEN_DATE, _RELATIVE_DATE)
        for match in pattern.finditer(folded)
        if (value := date_value(match.group(), reference)) is not None
    ]


_COUNTRIES = {
    "españa": "ES", "alemania": "DE", "francia": "FR", "italia": "IT",
    "portugal": "PT", "belgica": "BE", "irlanda": "IE", "paises bajos": "NL",
    "reino unido": "GB", "andorra": "AD", "suiza": "CH",
}
_LETTERS = {
    "a": "A", "be": "B", "ce": "C", "de": "D", "e": "E", "efe": "F", "ge": "G",
    "hache": "H", "i": "I", "jota": "J", "ka": "K", "ele": "L", "eme": "M",
    "ene": "N", "o": "O", "pe": "P", "cu": "Q", "erre": "R", "ese": "S",
    "te": "T", "u": "U", "uve": "V", "equis": "X", "ye": "Y", "zeta": "Z",
}
_LETTERS.update({chr(code).lower(): chr(code) for code in range(ord("A"), ord("Z") + 1)})
_IBAN_CUE = re.compile(
    r"^(?:(?:a|al)\s+)?"
    r"(?:(?:(?:la|esta|esa|una)\s+)?cuenta(?:\s+(?:con\s+(?:el\s+)?)?iban)?|(?:(?:el|un)\s+)?iban)"
    r"\b[\s:,-]*"
)
_WRITTEN_IBAN_GROUPS = re.compile(r"[a-z]{2} ?[0-9]{2}(?: [a-z0-9]{4}){2,7}(?: [a-z0-9]{1,4})?")


def iban_body(text: str) -> str:
    """Return the original phrase after an optional leading account label."""
    text = text.strip()
    cue = _IBAN_CUE.match(fold(text))
    return text[cue.end():] if cue else text


def _iban_letters(prefix: str) -> tuple[str, str] | None:
    for name, code in _COUNTRIES.items():
        if prefix.startswith(name + " "):
            return code, prefix[len(name) + 1:]
    first, second, rest = (prefix.split(maxsplit=2) + ["", ""])[:3]
    spoken = (_LETTERS[first] + _LETTERS[second], rest) if first in _LETTERS and second in _LETTERS else None
    # «ge be ocho dos» is GB; a literal country code is still accepted before
    # written or spoken check digits, as in «DE ocho nueve» or «GE29».
    if spoken and _has_iban_number(rest):
        return spoken
    if match := re.match(r"([a-z]{2})(?=[\s,;0-9])", prefix):
        return match[1].upper(), prefix[match.end():]
    return spoken


def _has_iban_number(remainder: str) -> bool:
    number = (remainder.lstrip(" ,;-").split(maxsplit=1) or [""])[0].rstrip(",;")
    return bool(number) and (number[0].isdigit() or number in NUMBER_WORDS)


def starts_iban(text: str) -> bool:
    """Recognize a country prefix followed by a spoken or typed number."""
    parts = _iban_letters(fold(text))
    return parts is not None and _has_iban_number(parts[1])


def _spoken_groups(words: list[str]) -> str | None:
    output = []
    index = 0
    while index < len(words):
        word = words[index]
        if re.fullmatch(r"[a-z0-9]*[0-9][a-z0-9]*", word):
            output.append(word.upper())
            index += 1
            continue
        if word in _LETTERS:
            output.append(_LETTERS[word])
            index += 1
            continue
        # Greedy longest Spanish group. Separate zero tokens keep leading zeroes.
        for end in range(min(index + 12, len(words)), index, -1):
            value = word_integer(words[index:end])
            if value is not None and value < 10000:
                output.append(str(value))
                index = end
                break
        else:
            return None
    return "".join(output)


def _spanish_blocks(words: list[str]) -> tuple[str, ...]:
    """Read the unpunctuated ES check pair then five four-digit groups."""
    widths = (2, 4, 4, 4, 4, 4)

    @lru_cache(maxsize=None)
    def parse(start: int, block: int) -> tuple[str, ...]:
        if block == len(widths):
            return ("",) if start == len(words) else ()
        candidates = set()
        for end in range(start + 1, min(start + 12, len(words)) + 1):
            value = _spoken_groups(words[start:end])
            if value and len(value) == widths[block] and value.isdigit():
                candidates.update(value + rest for rest in parse(end, block + 1))
                if len(candidates) > 32:
                    break
        return tuple(sorted(candidates)[:33])

    return parse(0, 0)


def valid_iban(candidate: str) -> bool:
    return (
        iban_ok(candidate)
        and 2 <= int(candidate[2:4]) <= 98
        and (not candidate.startswith("ES") or candidate[2:].isdigit())
    )


def iban_candidate(text: str) -> str | None:
    normalized = fold(iban_body(text))
    normalized = re.sub(r"[\s.\-]+", " ", normalized).strip()
    if _WRITTEN_IBAN_GROUPS.fullmatch(normalized):
        written = normalized.replace(" ", "").upper()
        if valid_iban(written):
            return written
    if not (parts := _iban_letters(normalized)):
        return None
    prefix, remainder = parts
    # Join two-word names of letters before interpreting ordinary word groups.
    remainder = re.sub(r"\buve doble\b", "w", remainder)
    remainder = re.sub(r"\bi griega\b", "y", remainder)
    groups = re.split(r"[,;]", remainder)
    values = [_spoken_groups(group.split()) for group in groups if group.strip()]
    if not values or None in values:
        return None
    value = "".join(values)
    if prefix == "ES" and len(groups) == 1 and (len(value) != 22 or "mil" in remainder.split()):
        # A hundreds phrase can greedily consume the beginning of the next
        # group when the recognizer omits commas.
        alternatives = _spanish_blocks(remainder.split())
        if len(alternatives) > 32:
            return None
        valid = [option for option in alternatives if valid_iban(prefix + option)]
        if len(valid) > 1:
            return None
        if valid:
            value = valid[0]
    return prefix + value if value and re.match(r"[0-9]{2}", value) else None
