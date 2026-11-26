"""Classify Spanish draft commands and propose edits without mutating state."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal
import unicodedata

from ..contract import Edit
from .clean import mask_quotes, unquote


_FLAGS = re.IGNORECASE
_LAST_SENTENCE = r"la\s+[úu]ltima\s+(?:frase|oraci[óo]n)"
_WHOLE_DRAFT = r"(?:todo(?:\s+el\s+borrador)?|el\s+borrador)"
_UPPERCASE = r"en\s+may[úu]sculas"
_REPLACE = re.compile(r"(?:cambia|sustituye|reemplaza)\s+(.+)", _FLAGS)
_SEPARATOR = re.compile(r"(?<=\s)por(?=\s)", _FLAGS)
_UPPERCASE_BEFORE = re.compile(rf"(?:pon|escribe|pasa)\s+{_UPPERCASE}\s+(.+)", _FLAGS)
_UPPERCASE_AFTER = re.compile(rf"(?:pon|escribe|pasa)\s+(.+?)\s+{_UPPERCASE}", _FLAGS)
_UPPERCASE_ALL = re.compile(rf"(?:ponlo|escr[íi]belo|p[áa]salo)\s+{_UPPERCASE}", _FLAGS)
_DELETE = re.compile(rf"(?:borra|elimina|quita|suprime)\s+{_LAST_SENTENCE}", _FLAGS)
_UNDO = re.compile(r"(?:deshaz(?:lo)?|deshacer)(?:\s+(?:el\s+[úu]ltimo\s+cambio|la\s+[úu]ltima\s+edici[óo]n|lo\s+[úu]ltimo))?", _FLAGS)
_REPEAT = re.compile(r"repite\s+(?:lo\s+anterior|lo\s+[úu]ltimo|la\s+[úu]ltima\s+intervenci[óo]n)", _FLAGS)
_LITERAL_LABEL = re.compile(r"^(?:la\s+(?:palabra|frase)|el\s+texto)\s+", _FLAGS)
_POLITE_START = re.compile(r"^por\s+favor[,\s]+", _FLAGS)
_POLITE_END = re.compile(r"[,\s]+por\s+favor$", _FLAGS)
_CLAUSE = re.compile(r"\b(?:y|o|ni|porque|aunque|mientras|pero|si)\s", _FLAGS)
_CHAIN = re.compile(
    r"\b(?:y|luego|despu[ée]s|tambi[ée]n)\s+(?:borra|elimina|quita|suprime|cambia|sustituye|"
    r"reemplaza|pon|escribe|pasa|deshaz|deshacer|repite|reescribe|retira|a[ñn]ade|agrega|acorta|resume)\b",
    _FLAGS,
)
_SENTENCE_BREAK = re.compile(r"""[.!?…]+[»”")\]]*(?=\s|$)|\r?\n[ \t]*\r?\n""")
_ABBREVIATION = re.compile(r"(?<!\w)(?:Sr|Sra|Srta|Dr|Dra|D|Dña|Ud|Uds|p|ej|núm|n.º)\.$", _FLAGS)
_MASK = "\0"


@dataclass(frozen=True)
class Command:
    kind: Literal["delete_sentence", "uppercase_draft", "uppercase_sentence",
                  "uppercase_literal", "replace", "undo", "repeat"]
    target: str = ""
    replacement: str = ""


def _literal(operand: str, *, target: bool = False) -> str | None:
    operand = operand.strip()
    if target:
        operand = _LITERAL_LABEL.sub("", operand, count=1)
    value = unquote(operand)
    if value != operand:
        return value if value.strip() else None
    # Use quotes for delimiters, sentence boundaries and conjunctions that
    # could otherwise turn a mixed intervention into an edit.
    if (
        not value or re.search(r'[«»“”"\x60;!?…]|\.(?=\s)|,(?=\s)', value)
        or _CLAUSE.search(value) or _CHAIN.search(value)
    ):
        return None
    return value


def _classify(text: str) -> Command | None:
    phrase = text.strip()
    if phrase.startswith("¿") or phrase.endswith("?"):
        return None
    phrase = _POLITE_START.sub("", phrase.lstrip("¡").rstrip(".!…").rstrip())
    phrase = _POLITE_END.sub("", phrase).rstrip(".!…").rstrip()
    if _DELETE.fullmatch(phrase):
        return Command("delete_sentence")
    if _UNDO.fullmatch(phrase):
        return Command("undo")
    if _REPEAT.fullmatch(phrase):
        return Command("repeat")
    if _UPPERCASE_ALL.fullmatch(phrase):
        return Command("uppercase_draft")
    if match := _REPLACE.fullmatch(phrase):
        operands = match[1]
        separators = list(_SEPARATOR.finditer(mask_quotes(operands, fill=_MASK)))
        if len(separators) == 1:
            split = separators[0]
            target = _literal(operands[:split.start()], target=True)
            replacement = _literal(operands[split.end():])
            if target is not None and replacement is not None:
                return Command("replace", target, replacement)
        return None
    match = _UPPERCASE_BEFORE.fullmatch(phrase) or _UPPERCASE_AFTER.fullmatch(phrase)
    if match:
        operand = match[1]
        if re.fullmatch(_WHOLE_DRAFT, operand, _FLAGS):
            return Command("uppercase_draft")
        if re.fullmatch(_LAST_SENTENCE, operand, _FLAGS):
            return Command("uppercase_sentence")
        if target := _literal(operand, target=True):
            return Command("uppercase_literal", target)
    return None


def _last_sentence(draft: str) -> tuple[int, int, int]:
    """Return the separator start, first character and end of the last sentence."""
    end = len(draft.rstrip())
    masked = mask_quotes(draft, fill=_MASK)
    separator = 0
    for boundary in _SENTENCE_BREAK.finditer(draft, 0, end):
        position = boundary.end()
        if position == end:
            break
        if boundary[0].startswith(("…", "...")) and draft[position:end].lstrip()[:1].islower():
            continue
        if masked[boundary.start()] == _MASK:
            if masked[position] == _MASK or draft[position:end].lstrip()[:1].islower():
                continue
        if boundary[0] == "." and _ABBREVIATION.search(draft, max(0, position - 8), position):
            continue
        separator = boundary.start() if boundary[0].isspace() else position
        while separator and draft[separator - 1].isspace():
            separator -= 1
    start = end - len(draft[separator:end].lstrip())
    return separator, start, end


def _target_spans(draft: str, target: str):
    pattern = re.escape(target)
    if target[0].isalnum() or target[0] == "_":
        pattern = rf"(?<!\w){pattern}"
    if target[-1].isalnum() or target[-1] == "_":
        pattern = rf"{pattern}(?!\w)"
    folded = target.casefold()
    for match in re.finditer(rf"(?=({pattern}))", draft, _FLAGS):
        if match[1].casefold() != folded:
            continue
        start, end = match.span(1)
        if end < len(draft) and unicodedata.category(draft[end]).startswith("M"):
            continue
        if start and unicodedata.category(draft[start - 1]).startswith("M") and target[0].isalnum():
            continue
        yield start, end


def _change(draft: str, start: int, end: int, replacement: str) -> tuple[Edit | None, str | None]:
    if draft[start:end] == replacement:
        return None, "edit_no_change"
    return Edit(op="replace", start=start, end=end, text=replacement), None


def _direct_edit(command: Command, draft: str) -> tuple[Edit | None, str | None]:
    if command.kind == "uppercase_draft":
        return _change(draft, 0, len(draft), draft.upper())
    if command.kind in {"delete_sentence", "uppercase_sentence"}:
        separator, start, end = _last_sentence(draft)
        if start == end:
            return None, "edit_target_missing"
        if command.kind == "delete_sentence":
            return _change(draft, separator, len(draft), "")
        return _change(draft, start, end, draft[start:end].upper())

    spans = _target_spans(draft, command.target)
    span = next(spans, None)
    if span is None:
        return None, "edit_target_missing"
    if next(spans, None) is not None:
        return None, "edit_target_ambiguous"
    start, end = span
    replacement = command.replacement if command.kind == "replace" else draft[start:end].upper()
    return _change(draft, start, end, replacement)


def _history_edit(kind: str, draft: str, history: object) -> tuple[Edit | None, str | None]:
    if history is None:
        return None, "edit_history_missing"
    if not isinstance(history, dict):
        return None, "edit_history_invalid"
    before, after = history.get("before"), history.get("after")
    if not isinstance(before, str) or not isinstance(after, str) or before == after:
        return None, "edit_history_invalid"
    if draft != after:
        return None, "edit_history_stale"
    if kind == "undo":
        start = next((i for i, (a, b) in enumerate(zip(after, before)) if a != b), min(len(before), len(after)))
        suffix = next(
            (i for i, (a, b) in enumerate(zip(reversed(after[start:]), reversed(before[start:]))) if a != b),
            min(len(after), len(before)) - start,
        )
        return _change(draft, start, len(after) - suffix, before[start:len(before) - suffix])
    previous = history.get("command")
    if previous is None and after.startswith(before):
        return _change(draft, len(draft), len(draft), after[len(before):])
    if not isinstance(previous, str) or not (command := _classify(previous)) or command.kind in {"undo", "repeat"}:
        return None, "edit_history_invalid"
    edit, _ = _direct_edit(command, before)
    if edit is None or before[:edit.start] + edit.text + before[edit.end:] != after:
        return None, "edit_history_invalid"
    return _direct_edit(command, draft)


def propose(text: str, context: dict) -> tuple[Edit | None, str | None] | None:
    """Return None for dictation or an edit and diagnostic for a recognized order."""
    mode = context.get("edit_mode", "auto")
    draft = context.get("draft")
    if mode not in ("auto", "command", "dictation"):
        return None, "edit_mode_invalid"
    if mode == "dictation" or (mode == "auto" and not isinstance(draft, str)):
        return None
    command = _classify(text)
    if command is None:
        return None
    if not isinstance(draft, str):
        return None, "edit_draft_missing"
    if command.kind in {"undo", "repeat"}:
        return _history_edit(command.kind, draft, context.get("edit_history"))
    return _direct_edit(command, draft)
