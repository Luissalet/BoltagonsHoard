"""Full cleanup of free dictation in Spanish and English: what was said, without the stumbles.

Callers ask for it with ``context.cleanup = "full"``. The conservative cleanup stays the default because it also feeds
amounts and recipients. Nothing here rewrites or summarises: it drops hesitations and repeated starts, applies the
corrections a person makes aloud and turns spoken layout into layout.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .clean import mask_quotes
from .edits import _classify, _direct_edit, _history_edit
from .quantities import NUMBER_WORDS, fold

_MASK = "\0"
_STOP = r"[\s,;:.…—-]"
_FILLERS = {
    "es": r"e+h+|e+m+|u+m+|m{2,}|h+m+|a+h+m+",
    "en": r"u+h+m*|u+m+|e+r+m*|m{2,}|h+m+|a+h+m+|e+h+m+",
}
_OPENERS = {
    "es": r"(?:bueno|pues|a ver|vale|este)(?:\s*,\s*(?:bueno|pues|a ver|vale))*\s*,\s*",
    "en": r"(?:well|so|okay|ok|right)(?:\s*,\s*(?:well|so|okay|ok|right))*\s*,\s*",
}
_ASIDES = {
    "es": r"(?:o sea|digamos|es decir que|como te digo|sabes|no se)",
    "en": r"(?:you know|i mean|like|sort of|kind of)",
}
# Doubling these is ordinary speech or ordinary grammar.
_DOUBLE = {
    "es": frozenset("muy no si ya bien tan mas poco vale venga ja je hola adios toc pio bla nos gran que".split()),
    "en": frozenset("very so really no yes bye ha had that much far long bla blah knock please again is".split()),
}
_MARKERS = {
    "es": (r"(?:(?:no|ay|uy)[\s,.…]+)?(?:perdon(?:a|ame)?|digo|quiero decir|mejor dicho|corrijo|rectifico|me he equivocado)"
           r"|no[\s,.…]+(?:espera|mejor)"),
    "en": r"(?:(?:no|oh)[\s,.…]+)?(?:sorry|i mean|or rather|correction|scratch that)|no[\s,.…]+wait|wait[\s,.…]+no",
}
_CLASSES = {
    "es": (
        "el la los las un una unos unas este esta estos estas ese esa esos esas mi mis tu tus su sus nuestro nuestra al del",
        "lunes martes miercoles jueves viernes sabado domingo hoy mañana ayer",
        "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    ),
    "en": (
        "the a an this that these those my your his her its our their",
        "monday tuesday wednesday thursday friday saturday sunday today tomorrow yesterday",
        "january february march april june july august september october november december",
    ),
}
_LAYOUT = {
    "es": (
        (r"punto y aparte|nuevo parrafo|parrafo nuevo", "paragraph"), (r"nueva linea|salto de linea|linea nueva", "line"),
        (r"nueva viñeta|siguiente viñeta|nuevo elemento de la lista", "bullet"), (r"punto y seguido", "stop"), (r"punto final", "stop"),
        (r"(?:abre|abrir) parentesis", "("), (r"(?:cierra|cerrar) parentesis", ")"),
        (r"(?:abre|abrir) comillas", "«"), (r"(?:cierra|cerrar) comillas", "»"),
    ),
    "en": (
        (r"new paragraph", "paragraph"), (r"new line|newline|line break", "line"), (r"new bullet(?: point)?|next bullet(?: point)?", "bullet"),
        (r"full stop", "stop"), (r"open paren(?:thesis|theses|s)?", "("), (r"close paren(?:thesis|theses|s)?", ")"),
        (r"open quotes?", "“"), (r"close quotes?", "”"),
    ),
}
_MENTION = {"es": r"\b(?:palabra|expresion|comando|dice|significa|escribe)\b", "en": r"\b(?:word|phrase|command|says|means|type)\b"}
_BACK = {
    "es": r"(?:no[\s,]+)?(?:borra|quita|elimina|tacha|olvida)\s+(?:eso|esto|lo ultimo|lo que acabo de decir|esa frase)",
    "en": r"(?:no[\s,]+)?(?:scratch|delete|undo|remove|forget)\s+(?:that|the last (?:one|bit|part))",
}
_WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*")


def _language(code: str) -> str | None:
    base = code.lower().replace("_", "-").split("-", 1)[0]
    return base if base in _FILLERS else None


def _fold(text: str) -> str:
    """Accent-free lowercase with the same length, so offsets stay valid."""
    folded = fold(text)
    return folded if len(folded) == len(text) else text.lower()


def _fillers(text: str, language: str) -> str:
    # "la, eh, factura" was one phrase: both commas belong to the hesitation.
    text = re.sub(rf"(?<=\w)\s*,\s*(?:{_FILLERS[language]})\s*(?:…|\.\.\.|,)\s*(?=\w)", " ", text, flags=re.I)
    text = re.sub(rf"(?<!\w)(?:{_FILLERS[language]})(?!\w)(?:\s*(?:…|\.\.\.|[,;:]))?\s*", "", text, flags=re.I)
    aside = re.compile(rf"(?P<left>,)?\s*(?<!\w){_ASIDES[language]}\s*,\s*")
    pieces, end = [], 0
    for match in aside.finditer(_fold(text)):
        # An aside is set off by commas on both sides or opens the sentence.
        before = text[:match.start()].rstrip()
        if not match["left"] and before and not before.endswith((".", "!", "?", "…", "\n")):
            continue
        pieces += [text[end:match.start()], ", " if match["left"] and before else " " if before else ""]
        end = match.end()
    text = "".join([*pieces, text[end:]])
    opener = re.match(rf"\s*{_OPENERS[language]}(?=\w)", _fold(text))
    return text[opener.end():] if opener else text


def _stutters(text: str, language: str) -> str:
    """Keep one of "los, los", "I want to, I want to" and similar false starts of up to four words."""
    position = 0
    while True:
        words = [(match.start(), match.end(), _fold(match[0])) for match in _WORD.finditer(text)]
        for index in range(position, len(words)):
            for size in range(4, 0, -1):
                if index + 2 * size > len(words):
                    continue
                first, second = words[index:index + size], words[index + size:index + 2 * size]
                if [word[2] for word in first] != [word[2] for word in second]:
                    continue
                if size == 1 and (first[0][2] in _DOUBLE[language] or first[0][2].isdecimal() or first[0][2] in NUMBER_WORDS):
                    continue
                between = text[first[-1][1]:second[0][0]]
                if re.fullmatch(r"\s*(?:,|…|\.\.\.|-|—)?\s*", between) is None or not between:
                    continue
                inside = text[second[0][0]:second[-1][1]]
                # Keep the capital letter of the first attempt.
                if text[first[0][0]].isupper():
                    inside = inside[0].upper() + inside[1:]
                text = text[:first[0][0]] + inside + text[second[-1][1]:]
                break
            else:
                continue
            position = max(0, index - 1)
            break
        else:
            return text


def _kind(word: str, language: str) -> object:
    for group in _CLASSES[language]:
        if word in group.split():
            return group
    if word.isdecimal() or (language == "es" and word in NUMBER_WORDS):
        return "number"
    return word


def _repairs(text: str, language: str) -> str:
    """Replace "los movimientos, no, perdón, las facturas" with what the person settled on."""
    marker = re.compile(rf"{_STOP}+(?:{_MARKERS[language]})(?!\w){_STOP}+")
    start = 0
    while match := marker.search(_fold(text), start):
        before = [(word.start(), _fold(word[0])) for word in _WORD.finditer(text, 0, match.start())]
        clause = max((text.rfind(mark, 0, match.start()) for mark in ".!?\n"), default=-1) + 1
        before = [word for word in before[-6:] if word[0] >= clause]
        after = [_fold(word[0]) for word in _WORD.finditer(text, match.end())][:3]
        replaced = None
        if before and after:
            kind = _kind(after[0], language)
            for offset, word in reversed(before):
                if _kind(word, language) == kind:
                    replaced = offset
                    break
        if replaced is None:
            start = match.end()
            continue
        text = text[:replaced] + text[match.end():]
        start = replaced
    return text


def _layout(text: str, language: str) -> str:
    if re.search(_MENTION[language], _fold(text)):
        return text
    for pattern, action in _LAYOUT[language]:
        command = re.compile(rf"(?P<left>[\s,;:.…]*)(?<!\w)(?:{pattern})(?!\w)(?P<right>[\s,;:.…]*)")
        pieces, end = [], 0
        for match in command.finditer(_fold(text)):
            before = text[end:match.start()]
            closed = before.rstrip().endswith(("!", "?", "…", ".")) or not "".join([*pieces, before]).strip()
            if action in "(«“":
                mark = " " + action
            elif action in ")»”":
                tail = match["right"].strip()[:1]
                mark = action + (tail or "") + " "
            elif action == "line":
                mark = (match["left"].strip()[:1] if match["left"].strip()[:1] in (".", ":") else "") + "\n"
            elif action == "bullet":
                mark = (match["left"].strip()[:1] if match["left"].strip()[:1] in (".", ":") else "") + "\n- "
            else:
                mark = ("" if closed else ".") + ("\n\n" if action == "paragraph" else " ")
            pieces += [before, mark]
            end = match.end()
        text = "".join([*pieces, text[end:]])
    return text


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r" +([,;:.!?…)»”])", r"\1", text)
    text = re.sub(r"([(«“¿¡]) +", r"\1", text)
    text = re.sub(r",(?:\s*,)+", ",", text)
    text = re.sub(r"([.!?…]),", r"\1", text)
    text = re.sub(r",([.!?])", r"\1", text)
    text = re.sub(r"(?<!\.)\.\.(?!\.)", ".", text)
    text = text.strip(" \t\r,;")
    return re.sub(r"(^|[.!?…]\s+|\n(?:- )?)([a-záéíóúüñ])", lambda match: match[1] + match[2].upper(), text)


def polish(text: str, language: str) -> str:
    """The cleaned utterance. Quoted passages are kept literally."""
    code = _language(language)
    text = unicodedata.normalize("NFC", text).strip()
    if code is None or not text:
        return text
    quotes: list[str] = []
    masked = mask_quotes(text, fill=_MASK)
    if _MASK in masked:
        def keep(match: re.Match) -> str:
            quotes.append(text[match.start():match.end()])
            return _MASK + chr(0xE000 + len(quotes) - 1)
        text = re.sub(f"{_MASK}+", keep, masked)
    started_lower = text[:1].islower()
    text = _layout(text, code)
    text = _fillers(text, code)
    text = _stutters(text, code)
    text = _repairs(text, code)
    text = _tidy(text)
    if started_lower and text[:1].isupper() and "\n" not in text and not re.search(r"[.!?…]", text):
        # A fragment that joins a sentence already started keeps its small letter.
        text = text[0].lower() + text[1:]
    return re.sub(f"{_MASK}([-])", lambda match: quotes[ord(match[1]) - 0xE000], text)


def compose(text: str, language: str, context: dict[str, Any]) -> dict[str, Any]:
    """One turn of a note: an edit of the draft when the person gives an order, the cleaned text otherwise."""
    output: dict[str, Any] = {"text_clean": "", "fields": {}, "ambiguous": [], "warnings": []}
    code = _language(language)
    draft = context.get("draft")
    if code is not None and isinstance(draft, str) and draft.strip() and context.get("edit_mode") != "dictation":
        spoken = _fold(text).strip(" \t\r\n.,!¡…")
        edit = warning = None
        command = None if code != "es" else _classify(text)
        if re.fullmatch(_BACK[code], spoken) or (command is not None and command.kind == "undo") or (
                code == "en" and re.fullmatch(r"undo(?: (?:it|the last change))?", spoken)):
            edit, warning = _history_edit("undo", draft, context.get("edit_history"), mode="command") or (None, None)
            recognised = True
        elif command is not None and command.kind != "repeat":
            edit, warning = _direct_edit(command, draft)
            # "Cambia el lunes por el martes" is an order only when the draft has that text.
            recognised = command.kind != "replace" or edit is not None or warning == "edit_target_ambiguous"
        else:
            recognised = False
        if recognised:
            if edit is not None:
                output["operations"] = [edit.model_dump()]
            if warning is not None:
                output["warnings"].append(warning)
            return output
    output["text_clean"] = polish(text, language)
    if code is None:
        output["warnings"].append("unsupported_rules_language")
    return output
