"""The spoken order that says where a note goes: «apúntalo como tarea», "send it to Kafka".

Nothing here knows an app. What each installed app can receive comes from the Hub, and the words of the order are
matched to its name, to what it makes and to what it says it does. Without a match the words stay in the note.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Iterable

_VERBS_ES = "anade|apunta|anota|guarda|manda|envia|lleva|pasa|pon|mete|archiva|convierte|deja|haz|lee"
_THIS_ES = r"(?:esto|est[ae] (?:nota|texto|dictado|idea)|la nota|el (?:texto|dictado)|lo dicho)"
_THIS_EN = r"(?:it|this|that)(?: (?:note|text|idea))?"
_ORDER = re.compile("|".join((
    rf"\b(?:{_VERBS_ES})(?:me|te|se)?l[oa]s?\b(?P<a>.*)",
    rf"\b(?:{_VERBS_ES})(?:me)? {_THIS_ES}\b(?P<b>.*)",
    rf"\b(?:crea|haz|prepara|saca)(?:me)? (?P<c>[^.;:!?]+?) (?:con|de|desde) {_THIS_ES}\b(?P<c2>.*)",
    rf"\b(?:send|save|file|put|add|keep|turn|make|store|move|write|read) {_THIS_EN}\b(?P<d>.*)",
    rf"\b(?:create|make|prepare) (?P<e>[^.;:!?]+?) (?:with|from|out of) {_THIS_EN}\b(?P<e2>.*)",
)))
_POLITE = re.compile(r"[\s,]*\b(?:por favor|gracias|please|thanks|thank you)\b[\s,.!]*$")
_EDGE = re.compile(r"(?:^|[.!?…\n])[\s¡¿\"«(-]*$")
_JOINT = re.compile(r"(?:[,;:]\s*|\s+(?:y|e|and)\s+)$")
_LOOSE_END = re.compile(r"[\s,;:]+(?:(?:y|e|and)\s*)?$|\s+(?:y|e|and)\s*$")
_STOP = frozenset(
    "a al como con de del desde el en la las lo los mi mis para por su sus un una uno unos y e o que se hoard hoards "
    "nuevo nueva nuevos app aplicacion texto text nota-de an and as at by down for from in into it its my new of on or our the their to with "
    "crea crear anade anadir guarda guardar lleva pone hace saca lee adds add creates create saves save keeps keep puts reads read makes make".split())
# What people call each type of thing, besides the name its app gives it.
_TYPES = {
    "task": "tarea pendiente compromiso recordatorio task todo reminder",
    "deadline": "plazo cita calendario deadline appointment calendar",
    "expense": "gasto pago recibo expense payment receipt",
    "recipe": "receta recipe",
    "deck": "presentacion diapositiva slide deck presentation",
    "document": "documento papel document paper",
    "text": "nota note",
    "audio": "audio lectura escuchar listen reading",
    "video": "video",
    "image": "imagen foto image picture photo",
    "mesh": "pieza modelo part model",
    "card": "leccion asignatura repasar lesson subject study",
    "page": "pagina web page",
    "link": "enlace link",
    "contact": "contacto contact",
}
MAX_WORDS = 9


@dataclass(frozen=True)
class Order:
    """``rest`` is the note without the order; ``sentence`` is false when the order only closes a longer sentence."""

    rest: str
    said: str
    phrase: str
    sentence: bool


def fold(text: str) -> str:
    """Lower case without accents, one character for each one of ``text``."""
    return "".join((unicodedata.normalize("NFD", char)[0].lower() or char)[:1] for char in text)


def _stem(word: str) -> str:
    if len(word) > 5 and word.endswith("es") and word[-3] not in "aeiou":
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def words(text: str) -> list[str]:
    split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text.replace("'s", " ").replace("’s", " "))
    return [_stem(word) for word in re.findall(r"[a-z0-9]+", fold(split)) if word not in _STOP]


def _sound(word: str) -> str:
    """How a name sounds in Spanish: a recogniser writes «cafca» or «jípatia» as readily as the name."""
    out = word.replace("ch", "x").replace("ph", "f").replace("qu", "k").replace("ll", "y")
    out = re.sub(r"c(?=[eiy])", "z", out)
    out = re.sub(r"g(?=[eiy])", "j", out)
    out = re.sub(r"(.)\1+", r"\1", out)
    return out.translate(str.maketrans({"c": "k", "q": "k", "z": "s", "v": "b", "y": "i", "w": "u", "h": None}))


def _same_name(said: str, name: str) -> bool:
    if len(said) < 4 or len(name) < 4:
        return said == name
    one, other = _sound(said), _sound(name)
    return one == other or min(len(one), len(other)) >= 5 and SequenceMatcher(None, one, other).ratio() >= 0.83


def find_order(text: str) -> Order | None:
    """The last order of a note, when nothing else follows it."""
    folded = fold(text)
    polite = _POLITE.search(folded)
    end = polite.start() if polite else len(text)
    found = None
    for start in re.finditer(r"\b[a-z]", folded):
        before = folded[:start.start()]
        sentence = bool(_EDGE.search(before))
        if not sentence and not _JOINT.search(before):
            continue
        match = _ORDER.match(folded, start.start(), end)
        if match is None:
            continue
        said = text[start.start():end].strip()
        tail = said.rstrip(" .!…")
        if re.search(r"[.!?…\n;]", tail) or len(tail.split()) > MAX_WORDS:
            continue
        parts = [part for part in match.groupdict().values() if part]
        found = Order(_LOOSE_END.sub("", text[:start.start()]).rstrip(), said, " ".join(parts).strip(" .,;:!…"), sentence)
    return found


def match(phrase: str, routes: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The routes that ``phrase`` can mean, the best first. Every word of it has to belong to the route."""
    said = list(dict.fromkeys(words(phrase)))
    if not said:
        return []
    found = []
    for route in routes:
        name = set(words(f"{route.get('app_name', '')} {route['app']}"))
        label = set(words(" ".join((route.get("to_label") or {}).values())))
        own = {_stem(word) for word in _TYPES.get(str(route.get("to", "")).split("/")[0], "").split()}
        does = set(words(" ".join((route.get("does") or {}).values())))
        score, heard = 0.0, 0
        for word in said:
            if any(_same_name(word, part) for part in name):
                score += 5
            elif word in label:
                score += 4
                heard += 1
            elif word in own:
                score += 3
            elif word in does:
                score += 2
            else:
                break
        else:
            found.append((score + (heard / len(label) if label else 0), route))
    if not found:
        return []
    found.sort(key=lambda pair: (-pair[0], -float(pair[1].get("score") or 0)))
    best = found[0][0]
    near = [route for score, route in found if score >= best - 0.5]
    short = min(len(route.get("steps") or "1") for route in near)
    return [route for route in near if len(route.get("steps") or "1") == short]
