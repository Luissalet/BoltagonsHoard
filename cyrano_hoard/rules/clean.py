"""Conservative cleanup and draft commands for Spanish speech."""

from __future__ import annotations

import re
import unicodedata

from .quantities import AMOUNT, NUMBER_WORDS, cents_value, fold


_QUOTED = re.compile(r'(«[^»]*»|“[^”]*”|"[^"\n]*"|\x60[^\x60\n]*\x60)')
_FILLER = r"(?<!\w)(?:e+h+|e+m+|u+m+|m{2,}|h+m+)(?!\w)(?:\s*[,;:]\s*|\s+)?"
_REPAIR = r"(?:\s*[,.;:]\s*|\s+)(?:perdon(?:ame)?|digo|mejor dicho|no\s*,?\s+mejor|no(?=\s*[,;:]))[\s,;:.]+"
_AMOUNT_REPAIR = re.compile(rf"(?P<before>{AMOUNT}){_REPAIR}(?P<after>{AMOUNT})")
_NAME = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
_DESTINATION = r"(?:a|para|al)"
_DESTINATION_REPAIR = re.compile(
    rf"(?<!\w){_DESTINATION}\s+(?P<before>{_NAME}(?:\s+{_NAME}){{0,5}}?)"
    rf"(?:\s+no\s*,?\s+|{_REPAIR})(?P<after>{_DESTINATION}\s+\w)"
)
_DAY = r"(?:el\s+)?(?:lunes|martes|miercoles|jueves|viernes|sabado|domingo|hoy|mañana|pasado mañana)"
_DAY_REPAIR = re.compile(rf"\b{_DAY}{_REPAIR}(?P<after>{_DAY})\b")
_SPOKEN_FORMAT = re.compile(r"\b(?:punto y aparte|punto y seguido|nueva linea|punto final)\b")
_FORMAT = {"punto y aparte": ".\n\n", "punto y seguido": ". ", "nueva linea": "\n", "punto final": "."}
_CANCEL = re.compile(r"^(?:no[, ]+)?(?:cancel(?:a|ar|alo|ala)(?:\s+(?:esto|todo|la\s+transferencia|la\s+operacion))?|olvidalo|dejalo)[.!?]?$")
_NEGATIVE_REQUEST = re.compile(r"^(?:no\s+(?:quiero\s+)?(?:hacer|transfier\w*|transfer\w*|envier?\w*|enviar|hagas|mandes)|nunca\s+)\b")


def _replace(text: str, pattern: re.Pattern, replacement) -> str:
    """Match accent-free Spanish without replacing the original spelling."""
    pieces = []
    end = 0
    for match in pattern.finditer(fold(text)):
        pieces.append(text[end:match.start()])
        pieces.append(replacement(match, text))
        end = match.end()
    pieces.append(text[end:])
    return "".join(pieces)


def _group(source: str, match: re.Match, group: str) -> str:
    return source[match.start(group):match.end(group)]


def _amount_repair(match: re.Match, source: str) -> str:
    before, after = (match[group].strip() for group in ("before", "after"))
    if cents_value(before) is None or cents_value(after) is None:
        return source[match.start():match.end()]
    repaired = _group(source, match, "after")
    # The currency carries over when only the number is repaired.
    if re.search(r"(?:\beuros?\b|€)", before) and not re.search(r"(?:\beuros?\b|€|centimos?)", after):
        return repaired + " euros"
    return repaired


def _destination_repair(match: re.Match, source: str) -> str:
    before = match["before"].split()
    if any(word in NUMBER_WORDS or word in {"desde", "concepto", "euros", "iban"} for word in before):
        return source[match.start():match.end()]
    return _group(source, match, "after")


def _clean_part(part: str) -> str:
    part = re.sub(_FILLER, "", part, flags=re.I)
    part = re.sub(r"(?<!\w)(?:o\s+sea|digamos)\s*,\s*(?=\w)", "", part, flags=re.I)
    part = re.sub(r"\A\s*(?:bueno|pues)\s*,\s*(?=quiero\b|haz\b|env[ií]a\b|transfiere\b|vamos\b)",
                  "", part, flags=re.I)
    while True:
        repaired = _replace(part, _DESTINATION_REPAIR, _destination_repair)
        repaired = _replace(repaired, _AMOUNT_REPAIR, _amount_repair)
        repaired = _replace(repaired, _DAY_REPAIR, lambda m, t: _group(t, m, "after"))
        if repaired == part:
            break
        part = repaired
    # "La expresión 'punto final'" is ordinary prose. Literal quote spans
    # are also handled by the caller.
    if not re.search(r"\b(?:palabra|expresion|frase|comando|dice|significa)\b", fold(part)):
        part = _replace(part, _SPOKEN_FORMAT, lambda m, _: _FORMAT[m[0]])
    part = re.sub(r"[ \t]+", " ", part)
    part = re.sub(r"[ \t]+([,;:.!?])", r"\1", part)
    part = re.sub(r"[ \t]*\n[ \t]*", "\n", part)
    return part


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    parts = _QUOTED.split(text)
    return "".join(part if index % 2 else _clean_part(part) for index, part in enumerate(parts)).strip(" \r\n,;")


def mask_quotes(text: str) -> str:
    return _QUOTED.sub(lambda match: " " * len(match[0]), text)


def unquote(text: str) -> str:
    return text[1:-1] if _QUOTED.fullmatch(text) else text


def cancelled(text: str) -> bool:
    return bool(_CANCEL.fullmatch(fold(text).strip("¡¿ ")))


def negated_request(text: str) -> bool:
    return bool(_NEGATIVE_REQUEST.match(fold(text).lstrip("¡¿ ")))


def strip_repair_prefix(text: str) -> str:
    marker = re.match(r"^(?:no\s*,?\s+mejor|mejor dicho)[\s,;:]+(?=\w)", fold(text))
    return text[marker.end():] if marker else text


_EDIT = re.compile(
    r"^(?:(?:cambia|sustituye|reemplaza)\s+\S.+\s+por\s+\S"
    r"|(?:borra|elimina|quita)\s+\S|(?:añade|agrega)\s+\S.+\s+al final"
    r"|(?:reescribe|acorta|resume|ponlo mas formal)\b)"
)


def is_edit_command(text: str, draft: object) -> bool:
    return isinstance(draft, str) and bool(draft.strip()) and bool(_EDIT.match(fold(text)))
