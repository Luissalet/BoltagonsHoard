"""Conservative cleanup and draft commands for Spanish speech."""

from __future__ import annotations

import re
import unicodedata

from .identifiers import SPOKEN_DATE
from .quantities import AMOUNT, CURRENCY_UNIT, EURO_UNIT, NUMBER_WORDS, cents_value, fold


_QUOTED = re.compile(r'(«[^»]*»|“[^”]*”|"[^"\n]*"|\x60[^\x60\n]*\x60)')
_UPPERCASE_WORD = re.compile(rf"{_QUOTED.pattern}|(?P<word>(?<![\w'’-])[^\W\d_]{{2,}}(?![\w'’-]))")
_ACRONYMS = frozenset("AEAT BCE BIC CIF DNI ES EUR IBAN ID IRPF ISO IVA NIE NIF PIN SEPA SMS SWIFT TPV UE USD".split())
_FILLER = r"(?<!\w)(?:e+h+|e+m+|u+m+|m{2,}|h+m+)(?!\w)(?:\s*[,;:]\s*|\s+)?"
_REPAIR_START = r"(?:\s*[,.;:…]+\s*|\s+)"
_REPAIR_END = r"[\s,;:.…]+"
_NEGATED_REPAIR = r"no[\s,;:.]+(?:mejor(?:\s+dicho)?|espera)"
_REPAIR_MARKER = (
    rf"(?:{_NEGATED_REPAIR}|(?:o\s+)?mejor(?:\s+dicho)?"
    r"|quiero\s+decir|perdon(?:ame|a)?|corrijo|digo|bueno[\s,]+no)"
)
_REPAIR = rf"{_REPAIR_START}(?:{_REPAIR_MARKER}|no(?=\s*[,;:])){_REPAIR_END}"
_AMOUNT_MARKER = (
    r"(?:que\s+no|no|(?:o\s+)?mejor(?:\s+dicho)?|(?:quiero|queria)\s+decir"
    r"|perdon(?:ame|a)?|corrijo|digo|espera)"
)
_AMOUNT_MARKERS = rf"(?:bueno{_REPAIR_END})?{_AMOUNT_MARKER}(?:{_REPAIR_END}(?:bueno{_REPAIR_END})?{_AMOUNT_MARKER})*"
_AMOUNT_REPAIR = re.compile(
    rf"(?P<before>{AMOUNT}){_REPAIR_START}{_AMOUNT_MARKERS}{_REPAIR_END}(?P<after>{AMOUNT})"
)
_AMOUNT_RETRACTION = r"(?:rectifico|retiro\s+lo\s+dicho|me\s+he\s+liado)"
_AMOUNT_REPAIR_PREFIX = re.compile(
    rf"^(?:{_AMOUNT_MARKERS}(?:{_REPAIR_END}{_AMOUNT_RETRACTION})?|{_AMOUNT_RETRACTION}){_REPAIR_END}"
)
_AMOUNT_CORRECTION = re.compile(rf"\b(?:{_AMOUNT_MARKER}|{_AMOUNT_RETRACTION})\b")
_REPAIR_PREFIX = re.compile(rf"^(?:{_NEGATED_REPAIR}|mejor\s+dicho){_REPAIR_END}(?=\w)")
_OTHER_CURRENCY = re.compile(r"\s*(?:(?:dolares?|libras?|pesos?|francos?|yenes?)\b|[$£¥])")
_NAME = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
_DESTINATION = r"(?:a|para|al)"
_DESTINATION_REPAIR = re.compile(
    rf"(?<!\w){_DESTINATION}\s+(?P<before>{_NAME}(?:\s+{_NAME}){{0,5}}?)"
    rf"(?:\s+no\s*,?\s+|{_REPAIR})(?P<after>{_DESTINATION}\s+\w)"
)
_SOURCE = r"(?:desde(?:\s+(?:la\s+)?cuenta)?|con cargo a)"
_SOURCE_REPAIR = re.compile(
    rf"(?<!\w){_SOURCE}\s+(?P<before>{_NAME}(?:\s+{_NAME}){{0,5}}?)"
    rf"(?:\s+no\s*,?\s+|{_REPAIR})(?P<after>{_SOURCE}\s+\w)"
)
_LABELED_AMOUNT_REPAIR = re.compile(
    rf"\b(?:cambia|corrige|ajusta)\s+(?P<label>(?:(?:el|la)\s+)?(?:importe|cantidad))"
    rf"\s+de\s+(?P<before>{AMOUNT})\s+a\s+(?P<after>{AMOUNT})"
)
_DAY = r"(?:lunes|martes|miercoles|jueves|viernes|sabado|domingo|hoy|mañana|pasado mañana)"
_DATE = rf"(?:el\s+)?(?:{SPOKEN_DATE}|{_DAY})"
_DATE_REPAIR = re.compile(rf"\b{_DATE}{_REPAIR}(?P<after>{_DATE})\b")
_SPOKEN_FORMAT = re.compile(r"\b(?:punto y aparte|punto y seguido|nueva linea|punto final)\b")
_FORMAT = {"punto y aparte": ".\n\n", "punto y seguido": ". ", "nueva linea": "\n", "punto final": "."}
_CANCEL = re.compile(r"^(?:no[, ]+)?(?:cancel(?:a|ar|alo|ala)(?:\s+(?:esto|todo|la\s+transferencia|la\s+operacion))?|olvidalo|dejalo)[.!?]?$")
_NEGATIVE_REQUEST = re.compile(
    r"\b(?:no\s+(?:quiero\s+)?|nunca\s+)(?:(?:me|te|se|nos|os|le|les|lo|la|los|las)\s+){0,2}"
    r"(?:hacer(?:\s+una)?\s+transferencia|transfier\w*|transfer\w*|envi(?:ar|es|eis)"
    r"|hagas(?:\s+(?:(?:la|una)\s+)?transferencia)?|mandes)\b"
)
_REPEATED_NO = re.compile(r"^(?:no[\s,;:.…]+)+(?=no\b)")
_CONCEPT = re.compile(r"\bconcepto\b")
_REPAIR_ONLY = re.compile(rf"(?:{_AMOUNT_MARKERS}|{_AMOUNT_RETRACTION})")
_STRUCTURED_REPAIR_START = re.compile(
    rf"^(?:{_REPAIR_MARKER}|{_AMOUNT_RETRACTION}|no)\s*[,;:]\s*"
)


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
    # Carry over the spoken unit only when the replacement omits its own.
    if not re.search(CURRENCY_UNIT, after):
        if _OTHER_CURRENCY.match(fold(source[match.end():])):
            return source[match.start():match.end()]
        unit = re.search(EURO_UNIT, before) or re.search(CURRENCY_UNIT, before)
        if unit:
            start = match.start("before")
            repaired += " " + source[start + unit.start():start + unit.end()]
    if "label" in match.groupdict():
        return _group(source, match, "label") + " " + repaired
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
    part = _replace(part, _LABELED_AMOUNT_REPAIR, _amount_repair)
    while True:
        repaired = _replace(part, _DESTINATION_REPAIR, _destination_repair)
        repaired = _replace(repaired, _SOURCE_REPAIR, _destination_repair)
        repaired = _replace(repaired, _AMOUNT_REPAIR, _amount_repair)
        repaired = _replace(repaired, _DATE_REPAIR, lambda m, t: _group(t, m, "after"))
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


def _normalize_uppercase(match: re.Match) -> str:
    word = match["word"]
    if not word or not word.isupper() or word in _ACRONYMS:
        return match[0]
    before = match.string[:match.start()].rstrip(" \t\r¡¿")
    return word.capitalize() if not before or before.endswith((".", "!", "?", "…", "\n")) else word.lower()


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    parts = _QUOTED.split(text)
    cleaned = "".join(part if index % 2 else _clean_part(part) for index, part in enumerate(parts)).strip(" \r\n,;")
    return _UPPERCASE_WORD.sub(_normalize_uppercase, cleaned)


def mask_quotes(text: str, *, fill: str = " ") -> str:
    return _QUOTED.sub(lambda match: fill * len(match[0]), text)


def unquote(text: str) -> str:
    return text[1:-1] if _QUOTED.fullmatch(text) else text


def cancelled(text: str) -> bool:
    return bool(_CANCEL.fullmatch(fold(text).strip("¡¿ ")))


def negated_request(text: str) -> bool:
    head = _CONCEPT.split(fold(mask_quotes(text)), maxsplit=1)[0]
    return bool(_NEGATIVE_REQUEST.search(head))


def negated_directive(text: str) -> bool:
    """Match a negated command before its recipient, optionally with an amount."""
    phrase = _REPEATED_NO.sub("", fold(mask_quotes(text, fill="|")))
    command = _NEGATIVE_REQUEST.match(phrase)
    if command is None:
        return False
    remainder = phrase[command.end():].strip(" ,;:")
    return not remainder or cents_value(remainder) is not None


def strip_repair_prefix(text: str) -> str:
    marker = _REPAIR_PREFIX.match(fold(text))
    return text[marker.end():] if marker else text


def amount_repair_tail(text: str) -> str | None:
    phrase = text.lstrip(" \t¡¿")
    marker = _AMOUNT_REPAIR_PREFIX.match(fold(phrase))
    return phrase[marker.end():] if marker else None


def strip_amount_repair_prefix(text: str) -> str:
    replacement = amount_repair_tail(text)
    if replacement and cents_value(replacement.rstrip(" \t.,;:!?…")) is not None:
        return replacement
    return text


def repair_only(text: str) -> bool:
    phrase = fold(mask_quotes(text, fill="|")).strip(" \t¡¿.!?…")
    return phrase != "no" and bool(_REPAIR_ONLY.fullmatch(phrase))


def strip_concept_repair_prefix(text: str) -> str:
    marker = _STRUCTURED_REPAIR_START.match(fold(text))
    return text[marker.end():] if marker and text[marker.end():] else text


def structured_repair(text: str) -> bool:
    phrase = fold(mask_quotes(text, fill="|")).strip(" \t¡¿")
    return (
        bool(_STRUCTURED_REPAIR_START.match(phrase) or _REPAIR_PREFIX.match(phrase))
        or repair_only(text)
        or any(pattern.search(phrase) for pattern in (
            _DESTINATION_REPAIR, _SOURCE_REPAIR, _LABELED_AMOUNT_REPAIR, _AMOUNT_REPAIR, _DATE_REPAIR,
        ))
    )


def has_amount_correction(text: str) -> bool:
    heard = fold(mask_quotes(text)).strip(" \t¡¿.!?")
    # A standalone refusal is consumed by the dialogue. Correction phrases
    # in an amount reply can invalidate the previous spoken value.
    return heard != "no" and bool(_AMOUNT_CORRECTION.search(heard))


_REWRITE = re.compile(r"^(?:reescribe|acorta|resume|ponlo mas formal)\b")
_EDIT = re.compile(
    r"^(?:(?:cambia|sustituye|reemplaza)\s+\S.+\s+por\s+\S"
    r"|(?:borra|elimina|quita)\s+\S|(?:añade|agrega)\s+\S.+\s+al final)"
)


def is_rewrite_command(text: str, draft: object) -> bool:
    return isinstance(draft, str) and bool(draft.strip()) and bool(_REWRITE.match(fold(text)))


def is_edit_command(text: str, draft: object) -> bool:
    return is_rewrite_command(text, draft) or (
        isinstance(draft, str) and bool(draft.strip()) and bool(_EDIT.match(fold(text)))
    )
