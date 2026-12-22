"""Voices for reading aloud with a cast: the catalogue and the suggestion of who gets which."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from unicodedata import combining, normalize

AGES = ("child", "young", "adult", "mature", "elder")
GENDERS = ("female", "male", "neutral")
TRAITS = {
    "calm": ("serena", "calm"), "clear": ("clara", "clear"), "firm": ("firme", "firm"), "dry": ("seca", "dry"),
    "warm": ("cálida", "warm"), "gentle": ("suave", "gentle"), "lively": ("viva", "lively"),
    "bright": ("luminosa", "bright"), "shy": ("tímida", "shy"), "deep": ("grave", "deep"),
    "solemn": ("solemne", "solemn"), "wise": ("reposada", "wise"), "rough": ("áspera", "rough"),
    "playful": ("juguetona", "playful"), "cold": ("fría", "cold"),
}
# Word stems in a character card that point to a trait. Folded to lower case without accents.
TRAIT_STEMS = {
    "calm": "seren tranquil calm pacien sosega templad ecuanim calm patient composed pausad unhurried",
    "clear": "claro direct sincer franc honest elocuent articulate honest candid",
    "firm": "firm autorit mand decidid segur valient lider tenaz terc testarud obstinad estrict severa severo bold stubborn stern leader commanding resolute brave",
    "dry": "seco seca ironic sarcast cinic practic pragmat escuet lacon dry ironic sarcastic cynical blunt laconic",
    "warm": "calid carinos afectuos bondad generos maternal paternal amable entranab warm kind affectionate generous loving",
    "gentle": "dulce suave delicad tiern compasiv sensib gentle sweet tender soft compassionate aterciopelad meliflu melodios susurr velvety mellow",
    "lively": "aleg energic impuls inquiet habladora hablador charlatan entusiast vivaz extrovert lively energetic cheerful talkative impulsive eager atropellad",
    "bright": "optimist risuen luminos ingenu curios ilusionad optimistic curious naive sunny agud cristalin cantarin crystalline",
    "shy": "timid insegur nervios callad introvert retraid miedos asustad reservad shy nervous quiet insecure timid withdrawn",
    "deep": "grave corpulent robust imponent grandull enorme deep burly imposing huge profund cavernos baritono baritone",
    "solemn": "solemn formal religios ceremonios noble aristocrat grandilocuent solemn formal pious noble",
    "wise": "sabi anciana anciano prudent reflexiv filosof experimentad wise prudent thoughtful experienced",
    "rough": "rud brusc aspero aspera grunon hosc cascarrab curtid tosc marinero gruff rough grumpy coarse ronc rota rasgad cascad rasposa rasposo aguardentos hoarse raspy husky gravelly",
    "playful": "travies juguet bromist picar gracios burlon playful mischievous joker cheeky",
    "cold": "fria frio calculador distant cruel arrogant manipulador cold distant cruel arrogant calculating ruthless",
}
AGE_WORDS = {
    "child": "nino nina crio cria chiquill infan bebe child kid boy girl toddler",
    "young": "joven adolescente muchacho muchacha chaval chavala veinteaner young teenager teen youth",
    "adult": "adulto adulta treintaner cuarenton adult",
    "mature": "maduro madura cincuenton mediana sesenton middle-aged mature",
    "elder": "anciano anciana viejo vieja abuelo abuela octogenari septuagenari nonagenari elderly old grandfather grandmother",
}
GENDER_WORDS = {
    "female": "femenino mujer female feminine woman chica nina senora ella hembra girl",
    "male": "masculino hombre male masculine man chico nino senor el varon boy",
    "neutral": "neutral nonbinary non-binary binario binaria elle",
}
UNITS = {word: n for n, word in enumerate(
    "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete "
    "dieciocho diecinueve veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete "
    "veintiocho veintinueve".split())}
TENS = {"treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90}
UNITS |= {word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())}
TENS |= {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def fold(text: str) -> str:
    return "".join(c for c in normalize("NFD", text.lower()) if not combining(c))


@dataclass(frozen=True)
class Recipe:
    mix: tuple[tuple[str, float], ...]
    pitch: float = 0.0
    speed: float = 1.0

    def key(self) -> list:
        return [[list(part) for part in self.mix], self.pitch, self.speed]


@dataclass(frozen=True)
class ReadingVoice:
    id: str
    name: str
    gender: str
    age: str
    traits: tuple[str, ...]
    recipes: tuple[tuple[str, Recipe], ...]

    def recipe(self, lang: str) -> Recipe:
        return dict(self.recipes)["en" if lang.lower().startswith("en") else "es"]

    def wire(self) -> dict:
        return {"id": self.id, "name": self.name, "gender": self.gender, "age": self.age, "traits": list(self.traits),
                "traits_es": [TRAITS[t][0] for t in self.traits], "languages": ["es", "en"]}


def _recipe(row: dict) -> Recipe:
    total = sum(row["mix"].values())
    return Recipe(tuple((name, round(share / total, 4)) for name, share in row["mix"].items()),
                  float(row.get("pitch", 0)), float(row.get("speed", 1)))


@lru_cache(maxsize=1)
def catalogue() -> dict[str, ReadingVoice]:
    rows = json.loads((Path(__file__).with_name("data") / "reading-voices.json").read_text(encoding="utf-8"))["voices"]
    return {row["id"]: ReadingVoice(row["id"], row["name"], row["gender"], row["age"], tuple(row["traits"]),
                                    (("es", _recipe(row["es"])), ("en", _recipe(row["en"])))) for row in rows}


def _has(words: list[str], stems: str) -> bool:
    return any(word == stem or (len(stem) >= 4 and word.startswith(stem)) for stem in stems.split() for word in words)


def read_gender(text: str) -> str | None:
    words = re.findall(r"[a-z-]+", fold(text))
    found = [g for g in ("neutral", "female", "male") if any(w in GENDER_WORDS[g].split() for w in words)]
    return found[0] if len(found) == 1 or found[:1] == ["neutral"] else None


def age_band(years: float) -> str:
    return AGES[0 if years < 13 else 1 if years < 27 else 2 if years < 48 else 3 if years < 66 else 4]


def read_age(text: str) -> str | None:
    """The age band in a card field: a number, a number in words, or a word such as «anciana»."""
    folded = fold(text)
    number = re.search(r"\d{1,3}", folded)
    if number:
        return age_band(int(number.group()))
    words = re.findall(r"[a-z-]+", folded)
    for band in ("elder", "child", "young", "mature", "adult"):
        if _has(words, AGE_WORDS[band]):
            return band
    words = re.findall(r"[a-z]+", folded)
    for index, word in enumerate(words):
        if word in TENS:
            rest = [w for w in words[index + 1:index + 3] if w not in ("y", "and")]
            return age_band(TENS[word] + (UNITS.get(rest[0], 0) if rest and UNITS.get(rest[0], 99) < 10 else 0))
        if word in UNITS and UNITS[word] > 2:
            return age_band(UNITS[word])
    return None


def read_traits(text: str) -> list[str]:
    words = re.findall(r"[a-z-]+", fold(text))
    return [trait for trait, stems in TRAIT_STEMS.items() if _has(words, stems)]


def likeness(a: ReadingVoice, b: ReadingVoice) -> float:
    """0..1, how easily two voices are confused by ear: same sex, near age, shared source voices and near pitch."""
    if a.id == b.id:
        return 1.0
    first, second = dict(a.recipe("es").mix), dict(b.recipe("es").mix)
    shared = sum(min(first.get(name, 0), second.get(name, 0)) for name in first)
    pitch = max(0.0, 1 - abs(a.recipe("es").pitch - b.recipe("es").pitch) / 4)
    ages = max(0.0, 1 - abs(AGES.index(a.age) - AGES.index(b.age)) / 2)
    return round((0.35 * (a.gender == b.gender) + 0.3 * shared + 0.2 * pitch + 0.15 * ages), 3)


def suggest(characters: list[dict], *, narrator: str | None = None) -> list[dict]:
    """A different voice for every character, the ones who speak most first.

    Each character: ``id``, ``name``, optional ``gender``, ``age``, ``about`` (card text), ``lines`` (how much they
    say) and ``voice`` (already chosen; kept). The answer gives the reason of each choice.
    """
    voices = catalogue()
    taken: dict[str, float] = {}
    if narrator in voices:
        taken[narrator] = 3.0
    chosen: dict[str, dict] = {}
    for row in characters:
        if row.get("voice") in voices:
            taken[row["voice"]] = max(taken.get(row["voice"], 0), 1.0 + min(2.0, (row.get("lines") or 0) / 10))
            chosen[row["id"]] = {"id": row["id"], "voice": row["voice"], "kept": True, "reasons": {}, "score": None}
    pending = sorted((row for row in characters if row["id"] not in chosen),
                     key=lambda row: (-(row.get("lines") or 0), row["name"], row["id"]))
    for row in pending:
        about = row.get("about") or ""
        gender = read_gender(row.get("gender") or "") or read_gender(about)
        age = read_age(row.get("age") or "") or (read_age(re.sub(r"\d+", " ", about)) if not row.get("age") else None)
        traits = read_traits(about)
        best = None
        for voice in voices.values():
            score = 0.0
            if gender:
                score += 0 if voice.gender == gender else -2.5 if "neutral" in (voice.gender, gender) else -8
            if age:
                score -= 1.6 * abs(AGES.index(voice.age) - AGES.index(age))
            else:
                score -= {"child": 3, "elder": 1.2, "mature": 0.4}.get(voice.age, 0)
            score += sum(1.0 for trait in traits if trait in voice.traits)
            if voice.id in taken:
                score -= 12
            score -= max((likeness(voice, voices[other]) * weight for other, weight in taken.items()), default=0)
            if best is None or score > best[0]:
                best = (score, voice)
        score, voice = best
        taken[voice.id] = max(taken.get(voice.id, 0), 1.0 + min(2.0, (row.get("lines") or 0) / 10))
        chosen[row["id"]] = {
            "id": row["id"], "voice": voice.id, "kept": False, "score": round(score, 2),
            "reasons": {"gender": gender, "age": age, "traits": [t for t in traits if t in voice.traits],
                        "shared_with": [other for other, item in chosen.items() if item["voice"] == voice.id]},
        }
    return [chosen[row["id"]] for row in characters]


def suggest_narrator(characters: list[dict]) -> str:
    """A calm, clear voice that no character uses, the one least like theirs."""
    voices = catalogue()
    used = [voices[row["voice"]] for row in characters if row.get("voice") in voices]
    calm = [voice for voice in voices.values() if "calm" in voice.traits and voice.age == "adult"]

    def rank(voice: ReadingVoice) -> tuple:
        # The neutral voice is an effect: it tells the story only when the plain ones are taken.
        return (voice in used, voice.gender == "neutral", max((likeness(voice, other) for other in used), default=0), voice.id != "clara")

    return min(calm, key=rank).id
