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
_AUTO_NUMBER = re.compile(r"[+-]?\d+(?:[.,:/／⁄∕]\d+)*(?:\s*(?:€|EUR|euros?))?", _FLAGS)
_AUTO_WEEKDAY = re.compile(
    r"(?:el\s+)?(?:(?:pr[óo]ximo|pasado)\s+)?"
    r"(?:lunes|martes|mi[ée]rcoles|jueves|viernes|s[áa]bado|domingo)",
    _FLAGS,
)
_AUTO_COLOR = re.compile(r"azul|verde|rojo|roja|amarillo|amarilla|blanco|blanca|negro|negra|gris|rosa", _FLAGS)
_AUTO_PRONOUN = re.compile(r"tú|usted|vos|vosotros|vosotras|ustedes", _FLAGS)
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
_NON_LITERAL_PUNCTUATION = re.compile(
    r'[«»“”"\x60;¡!¿?…–—\\|＼｜]|(?<!\d)[.,:/／⁄∕]|[.,:/／⁄∕](?!\d)'
)
_SENTENCE_BREAK = re.compile(r"""(?P<marks>[.!?…]+)[»”")\]\x60]*|\r?\n[ \t]*\r?\n""")
_NEXT_NONSPACE = re.compile(r"\S")
_SENTENCE_LEAD = re.compile(r"[^\W\d_]+\s+[^\W_]", re.UNICODE)
_IDENTIFIER_NOUN = (
    r"(?:atributos?|campos?|claves?|identificador(?:es)?|m[eé]todos?|propiedad(?:es)?|variables?|"
    r"attributes?|fields?|identifiers?|keys?|methods?|propert(?:y|ies))"
)
_IDENTIFIER_CONTEXT = re.compile(rf"\b(?:JSON|XML|API|{_IDENTIFIER_NOUN})\b", _FLAGS)
_IDENTIFIER_ROLE = re.compile(
    rf"\w+\s+(?:como|as)\s+(?:(?:el|la|an?|the)\s+)?{_IDENTIFIER_NOUN}\b", _FLAGS,
)
_DOTTED_INITIALS = re.compile(r"(?<!\w)(?:[A-ZÁÉÍÓÚÑÜ]{1,2}\.){2,}")
_ABBREVIATION = re.compile(r"(?<!\w)(?:Sr|Sra|Srta|Dr|Dra|D|Dña|Ud|Uds|p|ej|núm|n.º|p[áa]gs?|pp)\.$", _FLAGS)
_MASK = "\0"
_JOINER = "\u200d"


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
        not value or _NON_LITERAL_PUNCTUATION.search(value)
        or _CLAUSE.search(value) or _CHAIN.search(value)
    ):
        return None
    return value


def _automatic_replacement(target: str, replacement: str) -> bool:
    if replacement != unquote(replacement):
        return True
    # A noun label can be part of dictation. An unquoted replacement must
    # match a complete compact value, even when the target has a label.
    target_operand = _LITERAL_LABEL.sub("", target, count=1)
    marked_target = target_operand != unquote(target_operand)
    return any(
        grammar.fullmatch(replacement) and (marked_target or grammar.fullmatch(target_operand))
        for grammar in (_AUTO_NUMBER, _AUTO_WEEKDAY, _AUTO_COLOR, _AUTO_PRONOUN)
    )


def _classify(text: str, *, automatic: bool = False) -> Command | None:
    phrase = unicodedata.normalize("NFC", text).strip()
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
            left, right = operands[:split.start()].strip(), operands[split.end():].strip()
            if automatic and not _automatic_replacement(left, right):
                return None
            target, replacement = _literal(left, target=True), _literal(right)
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


def _last_sentence(draft: str) -> tuple[int, int, int] | None:
    """Return the last sentence span, or abstain at an uncertain attached period."""
    end = len(draft.rstrip())
    masked = mask_quotes(draft, fill=_MASK)
    initials = list(_DOTTED_INITIALS.finditer(draft, 0, end))
    initial_periods = {
        offset
        for match in initials
        for offset in range(match.start(), match.end() - 1)
        if draft[offset] == "."
    }
    initial_ends = {match.end() - 1 for match in initials}
    separator = 0
    uncertain = False
    for boundary in _SENTENCE_BREAK.finditer(draft, 0, end):
        position = boundary.end()
        if position == end:
            break
        marks = boundary["marks"]
        if marks:
            following = _NEXT_NONSPACE.search(draft, position, end).start()
            next_char = draft[following]
            if masked[boundary.start()] == _MASK and (masked[position] == _MASK or next_char.islower()):
                continue
            if marks.startswith(("…", "...")) and next_char.islower():
                continue
            if marks == ".":
                point = boundary.start()
                mark_end = boundary.end("marks")
                if point in initial_periods or _ABBREVIATION.search(draft, max(0, mark_end - 8), mark_end):
                    continue
                if following == position:
                    if point and mark_end == position and draft[point - 1].isdecimal() and next_char.isdecimal():
                        continue
                    token_start = point
                    while token_start and (draft[token_start - 1].isalnum() or draft[token_start - 1] == "_"):
                        token_start -= 1
                    # A capital after a period also occurs in qualified names.
                    # Keep the boundary uncertain in a naming context or chain.
                    left = draft[token_start:point]
                    dotted_left = token_start > separator and draft[token_start - 1] == "."
                    name_context = bool(left) and bool(
                        _IDENTIFIER_CONTEXT.search(masked, separator, token_start)
                        or _IDENTIFIER_ROLE.match(masked, position, end)
                    )
                    single_letter_lead = draft[position + 1:position + 2].isspace()
                    prose_end = not left or left.isdecimal() or (
                        left.isalpha() and (left.islower() or (left.istitle() and single_letter_lead))
                    )
                    prose_break = (
                        prose_end and not (dotted_left or name_context)
                        and _SENTENCE_LEAD.match(draft, position, end)
                    )
                    initials_break = point in initial_ends and not name_context
                    explicit_break = next_char in '¡¿«“"' or (
                        next_char.isupper() and (mark_end != position or initials_break or prose_break)
                    )
                    if not explicit_break:
                        uncertain = True
                        continue
        separator = position if marks else boundary.start()
        while separator and draft[separator - 1].isspace():
            separator -= 1
        uncertain = False
    if uncertain:
        return None
    start = end - len(draft[separator:end].lstrip())
    return separator, start, end


def _joined_offsets(draft: str) -> set[int]:
    """Find offsets inside combining sequences and composed emoji."""
    joined = set()
    regional_run = 0
    previous = ""
    for offset, character in enumerate(draft):
        point = ord(character)
        regional = 0x1F1E6 <= point <= 0x1F1FF
        if offset and (
            _JOINER in (previous, character)
            or unicodedata.category(character).startswith("M")
            or 0x1F3FB <= point <= 0x1F3FF
            or 0xE0020 <= point <= 0xE007F
            or (regional and regional_run % 2)
        ):
            joined.add(offset)
        regional_run = regional_run + 1 if regional else 0
        previous = character
    return joined


def _target_spans(draft: str, target: str):
    pattern = re.escape(target)
    if target[0].isalnum() or target[0] == "_":
        pattern = rf"(?<!\w){pattern}"
    if target[-1].isalnum() or target[-1] == "_":
        pattern = rf"{pattern}(?!\w)"
    folded = target.casefold()
    joined = _joined_offsets(draft) if not draft.isascii() else set()
    for match in re.finditer(rf"(?=({pattern}))", draft, _FLAGS):
        if match[1].casefold() != folded:
            continue
        start, end = match.span(1)
        if start in joined or end in joined:
            continue
        if start and unicodedata.category(draft[start - 1]).startswith("M") and target[0].isalnum():
            continue
        yield start, end


def _change(draft: str, start: int, end: int, replacement: str) -> tuple[Edit | None, str | None]:
    if draft[start:end] == replacement:
        return None, "edit_no_change"
    return Edit(op="replace", start=start, end=end, text=replacement), None


def _change_in_view(
    draft: str, view: str, start: int, end: int, replacement: str,
) -> tuple[Edit | None, str | None]:
    if draft == view:
        return _change(draft, start, end, replacement)
    # Canonically equivalent prefixes have equal NFD lengths. Map those
    # boundaries to the original code points without slicing a character.
    offsets = {0: 0}
    decomposed = 0
    for raw_offset, character in enumerate(draft, 1):
        decomposed += len(unicodedata.normalize("NFD", character))
        offsets[decomposed] = raw_offset
    raw_start = offsets.get(len(unicodedata.normalize("NFD", view[:start])))
    raw_end = offsets.get(len(unicodedata.normalize("NFD", view[:end])))
    if raw_start is None or raw_end is None:
        return None, "edit_target_ambiguous"
    return _change(draft, raw_start, raw_end, replacement)


def _direct_edit(command: Command, draft: str) -> tuple[Edit | None, str | None]:
    view = unicodedata.normalize("NFC", draft)
    if command.kind == "uppercase_draft":
        return _change(draft, 0, len(draft), view.upper())
    if command.kind in {"delete_sentence", "uppercase_sentence"}:
        span = _last_sentence(view)
        if span is None:
            return None, "edit_target_ambiguous"
        separator, start, end = span
        if start == end:
            return None, "edit_target_missing"
        if command.kind == "delete_sentence":
            return _change_in_view(draft, view, separator, len(view), "")
        return _change_in_view(draft, view, start, end, view[start:end].upper())

    spans = _target_spans(view, command.target)
    span = next(spans, None)
    if span is None:
        return None, "edit_target_missing"
    if next(spans, None) is not None:
        return None, "edit_target_ambiguous"
    start, end = span
    replacement = command.replacement if command.kind == "replace" else view[start:end].upper()
    return _change_in_view(draft, view, start, end, replacement)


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
    command = _classify(text, automatic=mode == "auto")
    if command is None:
        return None
    if not isinstance(draft, str):
        return None, "edit_draft_missing"
    if command.kind in {"undo", "repeat"}:
        return _history_edit(command.kind, draft, context.get("edit_history"))
    edit, warning = _direct_edit(command, draft)
    if (mode == "auto" and command.kind in {"replace", "uppercase_literal"}
            and warning in {"edit_target_missing", "edit_target_ambiguous"}):
        return None
    return edit, warning
