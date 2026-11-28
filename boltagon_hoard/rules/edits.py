"""Classify Spanish draft commands and propose edits without mutating state."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal
import unicodedata

from ..config import setting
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
_PARAGRAPH_BREAK = re.compile(r"\r\n|[\r\n\u2028\u2029]")
_SENTENCE_CANDIDATE = re.compile(
    r"""(?P<marks>[.!?…]+)[»”’"')\]}\x60]*|""" + _PARAGRAPH_BREAK.pattern
)
_NEXT_NONSPACE = re.compile(r"\S")
_ABBREVIATIONS = {
    "title": ("sr.", "sra.", "srta.", "dr.", "dra.", "d.", "dña.", "mr.", "mrs.", "ms.",
              "prof.", "ing.", "lic."),
    "reference": ("pág.", "pag.", "págs.", "pags.", "pp.", "núm.", "n.º.", "n.º", "no.", "fig.",
                  "vol.", "cap.", "art.", "sec.", "ch.", "ref.", "approx."),
    "example": ("p. ej.", "e.g.", "i.e.", "ej."),
    "general": ("etc.", "ud.", "uds.", "vs.", "a. m.", "p. m.", "et al.", "p."),
}
_INLINE_SPACE = r"[^\S\r\n\u2028\u2029]"
_INITIAL_LETTER = r"[A-ZÁÉÍÓÚÑÜ]"
_INITIAL_COMPONENT = rf"{_INITIAL_LETTER}{{1,2}}\."
_INITIALS = rf"(?:{_INITIAL_COMPONENT}{_INLINE_SPACE}*)+{_INITIAL_COMPONENT}|{_INITIAL_LETTER}\."
_ABBREVIATION_FORMS = {
    kind: "|".join(re.escape(item).replace(r"\ ", _INLINE_SPACE + "*") for item in entries)
    for kind, entries in _ABBREVIATIONS.items()
}
_ABBREVIATION = re.compile(
    r"(?<![\w.])(?:" + "|".join(
        rf"(?P<{kind}>(?i:{forms}))" for kind, forms in _ABBREVIATION_FORMS.items()
    ) + rf"|(?P<initials>{_INITIALS}))(?![\w.])"
)
_TITLE_REPLY = re.compile(
    rf"(?<![\w.])(?:{_ABBREVIATION_FORMS['title']})\s+(?:excelente|awesome)\b", _FLAGS
)
# A standalone I could be a Roman numeral or the English personal pronoun.
_REFERENCE_VALUE = re.compile(r"(?:\d|(?:I[IVXLCDM]+|[VXLCDM][IVXLCDM]*)\b)")
_TITLE_NAME = re.compile(r"[^\W\d_]+(?=[.!?,;:]|$)")
_STANDALONE_UTTERANCES = frozenset("""
    adiós adios adelante ahora anotado aprobado atentos bien buenas bueno chao claro confirmado correcto
    corrección entendido espera espere exacto fin genial gracias hasta hecho hola hoy igual listo
    mañana mejor no ojo ok olvídalo oye perdón perfecto probablemente recibido realmente repito saludos
    seguro sí si silencio tarde vale venga volvemos vaya vete
    absolutely actually agreed alright attention bye certainly congratulations correct done enough exactly
    fine goodbye goodnight granted great hello hi listen maybe morning never next noted now
    okay please ready really right seriously sorry stop sure thanks today tomorrow understood wait
    welcome well wonderful yes yesterday
""".split())
_CONTINUATION = re.compile(r"(?:y|o|and|or|para|for)\s")
_BRACKETS = {"(": ")", "[": "]", "{": "}"}
_QUOTES = {"«": "»", "“": "”", "‘": "’", '"': '"', "'": "'", "`": "`"}
_WRAPPERS = {**_BRACKETS, **_QUOTES}
_CLOSERS = set(_WRAPPERS.values())
_QUOTE_SCOPE = 1
_BRACKET_SCOPE = 2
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


def _sentence_scopes(draft: str) -> bytearray | None:
    """Record whether each position is inside a quote or a bracketed aside."""
    scopes = bytearray(len(draft))
    stack: list[tuple[str, int]] = []
    bracket_depth = 0
    for offset, char in enumerate(draft):
        if stack:
            scopes[offset] = _BRACKET_SCOPE if bracket_depth else _QUOTE_SCOPE
        expected = stack[-1][0] if stack else None
        if char in "'’" and offset and draft[offset - 1].isalnum() and (
            char != expected or draft[offset + 1:offset + 2].isalnum()
        ):
            # Apostrophes in contractions, names and possessives.
            continue
        if char == expected:
            _, scope = stack.pop()
            bracket_depth -= scope == _BRACKET_SCOPE
        elif char in _WRAPPERS:
            scope = _BRACKET_SCOPE if char in _BRACKETS else _QUOTE_SCOPE
            stack.append((_WRAPPERS[char], scope))
            bracket_depth += scope == _BRACKET_SCOPE
        elif char in _CLOSERS:
            return None
    return None if stack else scopes


def _abbreviation_continues(kind: str, draft: str, following: int, end: int) -> bool:
    lead = draft[following]
    if lead in ",;:":
        return True
    if kind == "reference":
        return _REFERENCE_VALUE.match(draft, following, end) is not None
    if kind == "title":
        name = _TITLE_NAME.match(draft, following, end)
        return lead.isupper() and name is not None and name[0].casefold() not in _STANDALONE_UTTERANCES
    if kind == "example":
        return lead.islower() or lead.isdecimal()
    return _CONTINUATION.match(draft, following, end) is not None


def _abbreviation_periods(draft: str, end: int) -> dict[int, str | None]:
    return {
        offset: match.lastgroup if offset == match.end() - 1 else "internal"
        for match in _ABBREVIATION.finditer(draft, 0, end)
        for offset in range(match.start(), match.end())
        if draft[offset] == "."
    }


def _decimal_period(draft: str, point: int) -> bool:
    return point > 0 and draft[point - 1].isdecimal() and draft[point + 1:point + 2].isdecimal()


def _last_sentence(draft: str) -> tuple[int, int, int] | None:
    """Return the last sentence span when its starting boundary is clear."""
    end = len(draft.rstrip())
    scopes = _sentence_scopes(draft)
    if scopes is None:
        return None
    abbreviation_periods = _abbreviation_periods(draft, end)
    separator = 0
    start = _NEXT_NONSPACE.search(draft, 0, end).start() if end else 0
    uncertain = False
    for candidate in _SENTENCE_CANDIDATE.finditer(draft, 0, end):
        point, position = candidate.span()
        if position == end:
            break
        marks = candidate["marks"]
        scope = scopes[point]
        if not marks:
            if not scope and start < point:
                uncertain = True
            continue
        abbreviation = abbreviation_periods.get(point) if marks == "." else None
        if abbreviation == "internal" or (marks == "." and _decimal_period(draft, point)):
            continue
        if scope and scopes[position]:
            # A draft consisting of a multi-sentence quotation or aside
            # has no independently removable suffix inside that wrapper.
            if draft[start] in _WRAPPERS:
                uncertain = True
            continue
        if scope and draft[position] in ".!?…,;:":
            continue
        if abbreviation:
            following = _NEXT_NONSPACE.search(draft, position, end).start()
            if not _abbreviation_continues(abbreviation, draft, following, end):
                uncertain = True
            continue
        if not draft[position].isspace():
            uncertain = True
            continue
        following = _NEXT_NONSPACE.search(draft, position, end).start()
        next_char = draft[following]
        elision = marks.endswith(("…", "..."))
        if next_char.islower() and (scope or elision):
            continue
        if (
            scope == _BRACKET_SCOPE or elision
            or (marks.endswith(".") and (next_char.islower() or next_char.isdecimal()))
        ):
            uncertain = True
            continue
        separator, start = position, following
        uncertain = False
    if uncertain:
        return None
    return separator, start, end


def _single_clear_sentence(draft: str) -> bool:
    """Require evidence for every internal mark before allowing a whole-draft deletion."""
    draft = draft.strip()
    if not draft or _PARAGRAPH_BREAK.search(draft):
        return False
    scopes = _sentence_scopes(draft)
    if scopes is None:
        return False
    end = len(draft)
    abbreviations = _abbreviation_periods(draft, end)
    for candidate in _SENTENCE_CANDIDATE.finditer(draft):
        point, position = candidate.span()
        if position == end:
            break
        marks = candidate["marks"]
        abbreviation = abbreviations.get(point) if marks == "." else None
        if abbreviation == "internal" or (marks == "." and _decimal_period(draft, point)):
            continue
        if scopes[point] and scopes[position] and draft[0] not in _WRAPPERS:
            continue
        if scopes[point] and draft[position] in ".!?…,;:":
            continue
        following = _NEXT_NONSPACE.search(draft, position).start()
        if abbreviation and _abbreviation_continues(abbreviation, draft, following, end):
            if abbreviation == "title":
                name = _TITLE_NAME.match(draft, following, end)
                # A stressed Spanish patronymic supplies positive surname evidence.
                if name is None or not (name[0].endswith("ez") and any(ch in "áéíóúÁÉÍÓÚ" for ch in name[0])):
                    return False
            continue
        if draft[position].isspace() and draft[following].islower() and (
            scopes[point] or marks.endswith(("…", "..."))
        ):
            continue
        return False
    return True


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


def _delete_sentence(draft: str, view: str, separator: int) -> tuple[Edit | None, str | None]:
    if not 0 <= separator < len(view):
        return None, "edit_target_ambiguous"
    target = view[separator:].strip().rstrip("。")
    if "\x85" in target or "。" in target or _TITLE_REPLY.search(target):
        return None, "edit_target_ambiguous"
    edit, warning = _change_in_view(draft, view, separator, len(view), "")
    if edit is None:
        return edit, warning
    # Validate the proposed edit against the original snapshot, independently
    # of how the last-sentence span was selected or mapped back from NFC.
    if edit.op != "replace" or edit.text or not 0 <= edit.start < edit.end == len(draft):
        return None, "edit_target_ambiguous"
    if edit.start == 0:
        if not _single_clear_sentence(view):
            return None, "edit_target_ambiguous"
    elif not draft[:edit.start].strip():
        return None, "edit_target_ambiguous"
    return edit, warning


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
            return _delete_sentence(draft, view, separator)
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


def _sentence_delete_policy(mode: str) -> Literal["disabled", "dictation", "enabled"]:
    if setting("DELETE_SENTENCE") != "1":
        return "disabled"
    if mode == "auto" and setting("AUTO_DELETE_SENTENCE", "1") == "0":
        return "dictation"
    return "enabled"


def _history_edit(
    kind: str, draft: str, history: object, *, mode: str,
) -> tuple[Edit | None, str | None] | None:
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
    if command.kind == "delete_sentence":
        policy = _sentence_delete_policy(mode)
        if policy != "enabled":
            return (None, "edit_sentence_delete_disabled") if policy == "disabled" else None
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
    if mode == "dictation":
        return None
    command = _classify(text, automatic=mode == "auto")
    if command is None:
        return None
    if command.kind == "delete_sentence":
        policy = _sentence_delete_policy(mode)
        if policy != "enabled":
            return (None, "edit_sentence_delete_disabled") if policy == "disabled" else None
    if not isinstance(draft, str):
        return None if mode == "auto" else (None, "edit_draft_missing")
    if command.kind in {"undo", "repeat"}:
        return _history_edit(command.kind, draft, context.get("edit_history"), mode=mode)
    edit, warning = _direct_edit(command, draft)
    if (mode == "auto" and command.kind in {"replace", "uppercase_literal"}
            and warning in {"edit_target_missing", "edit_target_ambiguous"}):
        return None
    return edit, warning
