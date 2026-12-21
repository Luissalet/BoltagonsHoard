"""What a good reader says when the eye finds an abbreviation, a unit, a score, a file name or a word of another language.

It runs before the figures are read (:func:`~boltagon_hoard.rules.speech.prepare_for_reading`). The words of another language
come out with a private mark in front, so an engine that knows the sounds of both can change for them and the rest can drop
it with :func:`plain`.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from .speech_numbers import cardinal, digits, ordinal

FOREIGN = {"en": "\ue000", "fr": "\ue001", "es": "\ue002"}
_DROP = {ord(mark): None for mark in FOREIGN.values()}
_S = r"[ \t\u00a0\u202f]"
_NUM_ES = r"(?:\d{1,3}(?:[.\u00a0\u202f ]\d{3})+(?:,\d+)?|\d+(?:,\d+)?)"
_NUM_EN = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_ROMAN = r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
_ROMAN_END = rf"{_ROMAN}(?<=[IVXLCDM])(?!\w)"
_UP = "⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹"
_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_FEMININE = re.compile(
    r"(?:a|as|ción|ciones|sión|siones|dad|dades|tud|tudes|umbre|umbres|noches?|veces|partes?|clases?|flor|flores|llaves?|calles?|torres?|"
    r"ley|leyes|red|redes|naves?|tardes?|fuentes?|mujer|mujeres|órdenes|sedes?|series?|crisis|tesis|manos?)$")
_MASCULINE = re.compile(
    r"(?:días?|mapas?|planetas?|cometas?|tranvías?|sofás?|atletas|colegas|poetas|guardias|\w*[eo]mas?|\w*gramas?|\w*istas?)$")
_ENGLISH_SHAPE = re.compile(r"sh|ght|wh|ck|oo[kt]|ee[kt]|ph|tion$|^kn|^wr|[b-df-hj-np-tv-z]y$|ing$|ow$|ew$")
_ENGLISH_SMALL = frozenset("the of and with from for to by is are was your you how what why when my our this that not we it".split())
_NAME = r"[A-ZÁÉÍÓÚÜÑÀÈÇ][^\W\d_]+"
_VERSIONED = (r"python|node(?:\.js)?|java|php|ruby|perl|versi[oó]n|release|ios|ipados|macos|android|windows|ubuntu|debian|fedora|linux|"
              r"kernel|usb|http|tls|bluetooth|gpt|claude|llama|gemini|qwen|cuda|firmware|art[ií]culos?|article|apartados?|secci[oó]n|"
              r"section|cap[ií]tulo|chapter|punto|ep[ií]grafe|figura|figure|tabla|table|anexo")
_KNOWN_FORMULAS = {"CO2", "H2O", "NO2", "N2O", "O3", "SO2", "CH4", "NH3", "H2O2"}
_FRACTIONS = {"½": (1, 2), "⅓": (1, 3), "⅔": (2, 3), "¼": (1, 4), "¾": (3, 4), "⅛": (1, 8)}
_ES_NAMES = dict(zip("abcdefghijklmnopqrstuvwxyz",
                     "a|be|ce|de|e|efe|ge|hache|i|jota|ka|ele|eme|ene|o|pe|cu|erre|ese|te|u|uve|uve doble|equis|i griega|zeta".split("|")))
_MONTHS = {name: full for full in ("January February March April May June July August September October November December").split()
           for name in (full, full[:3])} | {"Sept": "September"}
_MONTH_LIST = list(dict.fromkeys(_MONTHS.values()))

_FORMULA = re.compile(rf"(?<!\w)(?:(?:[A-Z][a-z]?[₀-₉]*)+[⁺⁻]?|{'|'.join(sorted(_KNOWN_FORMULAS, key=len, reverse=True))})(?!\w)")
_POWER = re.compile(rf"(?P<base>10|[a-zA-Z])(?P<exp>[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^\{{?[+-]?\d+\}}?)")
_EMOJI = re.compile("[\U0001f000-\U0001faff☀-☄☇-♧♩-♬♰-➿⬀-⯿️‍⃣]+")
_FILE = re.compile(
    r"(?<![\w./@-])(?P<name>[\w-]*(?:\.[\w-]+)*?)\.(?P<ext>py|js|ts|tsx|jsx|md|txt|json|ya?ml|toml|csv|pdf|docx?|xlsx?|pptx?|html?|"
    r"css|zip|tar|gz|exe|sh|bat|png|jpe?g|svg|gif|mp3|mp4|wav|srt|epub|stl|sql|ini|cfg|env|log|xml|rs|go|java|cpp|rb|php)(?![\w/])")
_MAIL = re.compile(r"(?<![\w.])([\w.+-]+)@([\w-]+(?:\.[\w-]+)+)")
_DOMAIN = re.compile(
    r"(?<![\w@./-])(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+(?:com|org|net|es|eu|io|dev|app|ai|info|edu|gov|gob|cat|gal|eus|uk|fr|"
    r"de|it|pt|tv|me|co|us))(?:/[^\s,;)»”\"]*)?(?![\w@])", re.IGNORECASE)
_VERSION = re.compile(rf"(?P<cue>\b(?:{_VERSIONED}){_S}+)?(?<![\w.,])(?P<v>v\.?{_S}?)?(?P<number>\d+(?:\.\d+){{1,4}})(?P<plus>\+)?(?![\w,]|\.\d)",
                      re.IGNORECASE)
_PAIR = re.compile(r"(?<![\w.,/-])(\d{1,3})[-–](\d{1,3})(?![\w/%]|[.,]\d|[-–]\d)")


def plain(text: str) -> str:
    """The same words without the marks of another language."""
    return text.translate(_DROP)


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(Path(__file__).with_name("wording.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=2)
def _foreign_words(lang: str) -> frozenset[str]:
    return frozenset(_data()["foreign"][lang].split())


@lru_cache(maxsize=1)
def _respelled() -> frozenset[str]:
    """The names the pronunciation dictionary already writes the way they sound."""
    entries = json.loads(Path(__file__).with_name("speech_pronunciations.json").read_text(encoding="utf-8"))["es"]
    return frozenset(word for name in entries for word in name.split())


def _any(words) -> str:
    return "|".join(re.escape(word) for word in sorted(words, key=lambda word: (-len(word), word)))


def _roman(value: str) -> int:
    numbers = [dict(zip("IVXLCDM", (1, 5, 10, 50, 100, 500, 1000)))[letter] for letter in value]
    return sum(-left if left < right else left for left, right in zip(numbers, [*numbers[1:], 0]))


def feminine(noun: str) -> bool:
    return bool(_FEMININE.search(noun.lower())) and not _MASCULINE.search(noun.lower())


class _Rules:
    """The tables and patterns of one language."""

    def __init__(self, lang: str):
        self.es = lang == "es"
        table = _data()[lang]
        self.table = table
        self.num = _NUM_ES if self.es else _NUM_EN
        self.units = units = dict(table["units"])
        for unit in ("km", "m", "cm", "mm", "hm"):
            for digit, raised in (("2", "²"), ("3", "³")):
                if unit + raised in units:
                    units[unit + digit] = units[unit + raised]
        self.money = table["currencies"]
        money, unit = _any(self.money), _any(units)
        words = table["ordinals_m"].split() if self.es else ()
        self.masculine_ordinals, self.feminine_ordinals = set(words), set(table.get("ordinals_f", "").split())
        self.acronyms = set(table["words"].split())
        long = [key for key in units if key in ("kWh", "MWh", "GWh", "TWh", "rpm", "ppm", "fps", "Mbps", "Gbps", "km/h") or key[-1] in "²³" and len(key) > 1]
        self.rate = re.compile(rf"(?<![\w.,/])(?P<n>{self.num}){_S}?(?P<top>{unit}|{money}|[^\W\d_]{{3,}})/(?P<low>{unit})(?![\w/])")
        self.money_rate = re.compile(rf"(?<![\w.,])(?:(?P<n>{self.num}){_S}?)?(?P<top>{money})/(?P<low>{money}|{unit})(?![\w/])")
        self.measure = re.compile(rf"(?<![\w.,/])(?P<n>{self.num}){_S}?(?P<unit>{unit})(?![\w/²³º°]|-\w)")
        self.alone = re.compile(rf"(?<![\w/])(?:{_any(long)})(?![\w/])")
        self.quantity = re.compile(rf"(?<![\w.,/])(?P<n>{self.num}){_S}?(?P<word>{_any(table['quantities'])})(?P<dot>\.)?(?!\w)")
        number = "|".join(re.escape(key) + ("" if key[-1] in "º°" else r"\.") for key in sorted(table["before_number"], key=len, reverse=True))
        self.before_number = re.compile(rf"(?<![\w./])(?P<word>{number}){_S}*(?=\d|{_ROMAN_END})", re.IGNORECASE)
        self.anywhere = re.compile(rf"(?<![\w.])(?P<word>{_any(table['anywhere'])})\.(?P<gap>{_S}*)(?P<next>\S|$)", re.IGNORECASE)
        self.bare = re.compile(rf"(?<![\w/])(?:{_any(table['bare'])})(?!\w)")
        self.titles = re.compile(rf"(?<![\w.])(?P<word>{_any(table['titles'])})(?P<dot>\.?)(?P<gap>{_S}+)(?=[A-ZÁÉÍÓÚÑ][^\W\d_])", re.IGNORECASE)
        self.numbered = re.compile(rf"\b(?P<word>{_any(table['numbered'].split())}){_S}+(?P<roman>{_ROMAN_END})", re.IGNORECASE)
        self.monarch = re.compile(rf"\b(?P<name>{_any(table['monarchs'].split())}){_S}+(?P<roman>{_ROMAN_END})")
        self.scale = re.compile(rf"(?P<front>[$€£])?(?<![\w.,/])(?P<n>{self.num}){_S}?(?P<scale>{_any(table['scales'])}){_S}?(?P<money>{money})?(?!\w)")
        self.kitchen = re.compile(rf"(?<![\w/.,])(\d)/(\d)(?![\d/])(?:\s+(del?\s+[^\W\d_]+|(?:{unit}|{_any(table['quantities'])})(?!\w)\.?|[^\W\d_]{{3,}}))?")
        self.saints = re.compile(rf"\bS\.\s+(?=(?:{_any(table.get('saints', '-').split())})\b)")
        self.after_name = re.compile(rf"\b(?P<name>{_NAME}|\d+(?:st|nd|rd|th)){_S}+(?P<word>{_any(k.capitalize() for k in table.get('after_name', ['-']))})\.")


@lru_cache(maxsize=2)
def _rules(lang: str) -> _Rules:
    return _Rules(lang)


# ------------------------------------------------------------------------------------------------ both languages

def _count(raw: str, one: str, many: str, spanish: bool) -> str:
    """A number and what is counted, agreeing: «una hora», «doscientas cincuenta toneladas», «1,8 hectáreas»."""
    whole = re.sub(r"[.\s]" if spanish else ",", "", raw)
    if whole == "1":
        return (("una " if feminine(one.split()[0]) else "un ") if spanish else "one ") + one
    if spanish and whole.isdigit() and len(whole) < 13 and feminine(many.split()[0]):
        return f"{cardinal(int(whole), True, 'f')} {many}"
    return f"{raw} {many}"


def _letters(value: str, spanish: bool) -> str:
    return " ".join(_ES_NAMES.get(letter, letter) for letter in value.lower()) if spanish else " ".join(value.upper())


def _case(written: str, spoken: str) -> str:
    return spoken[0].upper() + spoken[1:] if written[0].isupper() else spoken


def _suffix(value: int) -> str:
    return "th" if 11 <= value % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")


def _formula(match: re.Match[str], spanish: bool) -> str:
    raw = match.group()
    body = raw.rstrip("⁺⁻").translate(_SUB)
    if not re.search(r"[₀-₉]", raw) and body not in _KNOWN_FORMULAS:
        return raw
    parts = [_letters(part, spanish) if part.isalpha() else cardinal(int(part), spanish) for part in re.findall(r"[A-Za-z]|\d+", body)]
    if raw[-1] in "⁺⁻":
        parts.append({"⁺": ("plus", "más"), "⁻": ("minus", "menos")}[raw[-1]][spanish])
    return " ".join(parts)


def _power(match: re.Match[str], spanish: bool) -> str:
    base, raw = match["base"], match["exp"].strip("^{}").translate(_SUPER)
    if base != "10" and "^" not in match["exp"]:
        return match.group()
    minus, value = raw.startswith("-"), int(raw.lstrip("+-"))
    if spanish:
        named = "" if base == "10" or minus else {2: " al cuadrado", 3: " al cubo"}.get(value, "")
        return base + (named or f" elevado a {'menos ' if minus else ''}{cardinal(value, True)}")
    named = "" if base == "10" or minus else {2: " squared", 3: " cubed"}.get(value, "")
    return base + (named or f" to the {'minus ' + cardinal(value, False) if minus else ordinal(value, False, _suffix(value))}")


def _filename(match: re.Match[str], spanish: bool) -> str:
    point = "punto" if spanish else "dot"
    ext = match["ext"].lower()
    spoken = {"json": "yeison" if spanish else "jason", "zip": "zip", "log": "log", "env": "env", "java": "java",
              "yaml": "yamel", "yml": "yamel", "toml": "tomel"}.get(ext) or _letters(ext, spanish)
    name = re.sub(r"[_-]+", " ", match["name"].replace(".", f" {point} ")).strip().replace("README", "read me")
    return " ".join(part for part in (name, point, spoken) if part)


def _version(match: re.Match[str], spanish: bool) -> str:
    cue, number, letter = (match["cue"] or "").strip(), match["number"], match["v"]
    parts = number.split(".")
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", number) or (spanish and not letter and all(len(part) == 3 for part in parts[1:]) and len(parts[0]) < 4):
        return match.group()  # A date, or thousands.
    if len(parts) == 2 and not cue and not letter and not re.search(r"(?<![.!?:]\s)(?<!^)\b[A-Z][\w-]*\s$", match.string[:match.start()]):
        return match.group()  # «Ubuntu 24.04» is a version; «cuesta 3.5» is a number.
    point = " punto " if spanish else " point "
    say = point.join(digits(part, spanish) if len(part) > 1 and part[0] == "0" else cardinal(int(part), spanish) for part in parts)
    if letter and not cue:
        cue = "versión" if spanish else "version"
    plus = (" o superior" if spanish else " or later") if match["plus"] else ""
    return f"{cue} {say}{plus}".strip()


def _scores(text: str, spanish: bool) -> str:
    """«3-1» is said «tres a uno»; the sets of a match, «seis cuatro, cuatro seis»."""
    def sentence(match: re.Match[str]) -> str:
        part = match.group()
        pairs = _PAIR.findall(part)
        if not any(int(a) > int(b) for a, b in pairs):
            return part
        link = " " if len(pairs) > 1 else " a " if spanish else " to "
        return _PAIR.sub(lambda found: found[1] + link + found[2], part)

    return re.sub(r"(?:[^.!?\n]|[.!?](?=\S))+", sentence, text)


def _foreign(text: str, spanish: bool) -> str:
    """Put the mark of its language in front of each word that is not in the language of the text."""
    if not spanish:
        run = re.compile(rf"(?:{_NAME} )?[^\W\d_]*[ñáíóú][^\W\d_]*")
        return run.sub(lambda match: re.sub(r"[^\W\d_]+", lambda word: FOREIGN["es"] + word.group(), match.group()), text)
    english, french, respelled = _foreign_words("en"), _foreign_words("fr"), _respelled()

    def run(match: re.Match[str]) -> str:
        raw = match.group()
        tokens = list(re.finditer(r"[^\W\d_]+", raw))
        labels = []
        for token in tokens:
            low = token.group().lower()
            before, after = raw[token.start() - 1:token.start()] if token.start() else "", raw[token.end():token.end() + 1]
            if token.group() in respelled:
                labels.append("")
            elif low in english:
                labels.append("en")
            elif low in _ENGLISH_SMALL or (before in "'’" and before and low in ("s", "t", "re", "ll", "ve", "d")):
                labels.append("en?")
            elif low in french or re.search(r"[èêçœâîûàë]", low) or (low in ("l", "d", "qu", "j", "c") and after in "'’" and after) or (before in "'’" and before):
                labels.append("fr")
            elif _ENGLISH_SHAPE.search(low) and not re.search(r"[áéíóúñ]", low):
                labels.append("en" if len(low) > 3 else "en?")
            else:
                labels.append("cap" if token.group()[0].isupper() else "")
        # «The Night Shift»: words that are not sure on their own are, next to others that are.
        index = 0
        while index < len(labels):
            end = index
            while end < len(labels) and labels[end]:
                end += 1
            group = labels[index:end]
            spots = [spot for spot, label in enumerate(group) if label in ("en", "en?")]
            if len(spots) >= 2 and "en?" in group:
                first, last = spots[0], spots[-1]
                while last + 1 < len(group) and group[last + 1] == "cap":
                    last += 1
                labels[index + first:index + last + 1] = ["en"] * (last + 1 - first)
            index = end + 1
        if len(tokens) >= 5 and sum(label in ("en", "en?") for label in labels) * 5 >= 2 * len(tokens):
            labels = ["en"] * len(tokens)
        out, cut = [], 0
        for token, label in zip(tokens, labels):
            out += [raw[cut:token.start()], FOREIGN.get(label, ""), token.group()]
            cut = token.end()
        return "".join([*out, raw[cut:]])

    return re.sub(r"[^\W\d_]+(?:(?: |-|['’])[^\W\d_]+)*", run, text)


def _acronyms(text: str, words: set[str], spanish: bool) -> str:
    """Capitals that nobody can say as a word are spelled; the ones people say as a word are written as one."""
    if len(re.findall(r"\b[A-ZÁÉÍÓÚÑ]{2,}\b", text)) > 3 and not re.search(r"[a-záéíóúñ]{3}", text):
        return text.capitalize()  # A line in capitals is a heading, not a row of acronyms.

    def say(match: re.Match[str]) -> str:
        raw = match.group()
        if raw in words:
            return raw.lower()
        if re.fullmatch(_ROMAN, raw) and not (raw in ("CD", "DM", "DC", "CC", "MD") and spanish):
            return raw
        sayable = re.search(r"[AEIOU]", raw) and len(raw) > 3 and len(raw) < 6 and not re.search(r"[^AEIOU]{3}|^[^AEIOU]{2}(?<![BCDFGPT][LR])|[^AEIOUNRSLDZ]$", raw)
        return raw.capitalize() if sayable or len(raw) > 5 else _letters(raw, spanish)

    return re.sub(r"(?<![\w./@-])(?!(?:GTX|RTX|RX)\s*\d)[A-Z]{2,8}(?![\w@]|[./-]\w)", say, text)


def _signs(text: str, spanish: bool) -> str:
    sub = re.sub
    words = (("unos ", "más menos ", "menos de ", "más de ", " o más", " estrellas", " a ", "arroba ", "sección ") if spanish else
             ("about ", "plus or minus ", "less than ", "more than ", " plus", " stars", " to ", "at ", "section "))
    text = sub(r"[~≈]\s?(?=[\d$€£])", words[0], text)
    text = sub(r"±\s?(?=\d)", words[1], text)
    text = sub(rf"(?:(?<=^)|(?<=[(])|(?<=\bis )|(?<=\bof )|(?<=\bes )|(?<=\bde )|(?<=\bwas )|(?<=\bson )|(?<=\bcon ))<\s?(?=\d)", words[2], text)
    text = sub(r"(?:(?<=^)|(?<=[(])|(?<=\bis )|(?<=\bof )|(?<=\bes )|(?<=\bde )|(?<=\bwas )|(?<=\bson )|(?<=\bcon ))>\s?(?=\d)", words[3], text)
    text = sub(r"(?<=\d)\+(?=\s|$|[,.)])", words[4], text)
    text = sub(r"(?<=\d)\s?[★⭐☆]+", words[5], text)
    text = _EMOJI.sub(" ", text)
    text = sub(r"\s*(?:→|➜|➔|=>|->)\s*", words[6], text)
    text = sub(r"\s+[·•|]\s+", ", ", text)
    text = sub(r"(?<!\w)#(?=[^\W\d_])", "", text)
    text = sub(r"(?<!\w)@(?=[^\W\d_])", words[7], text)
    text = sub(r"§\s?", words[8], text)
    return sub(r"(?<![\w-])--?(?=[a-z]{2})", "", text)


def _tidy(text: str) -> str:
    text = re.sub(r"\(\s*\)|\[\s*\]", "", text)
    text = re.sub(r"[ \t]+([,.;:!?…»”)])", r"\1", re.sub(r"[ \t]{2,}", " ", text))
    return re.sub(r"([,;:])(?:\s*,)+", r"\1", text).strip(" ,")


# ------------------------------------------------------------------------------------------------ Spanish

def _clock(hours: int, minutes: int) -> str:
    return cardinal(hours, True, "f") + (f" {cardinal(minutes, True)}" if minutes > 9 else f" cero {cardinal(minutes, True)}" if minutes else "")


def _spanish(text: str) -> str:
    rules, sub = _rules("es"), re.sub
    table, units, money = rules.table, rules.units, rules.money
    text = sub(r"(?<=\d)\s?[ºo]C\b", " °C", text)
    text = sub(rf"(\d)\s*[x×]\s*10(?=[{_UP}^])", r"\1 por 10", text)
    text = _POWER.sub(lambda m: _power(m, True), text)
    text = _FORMULA.sub(lambda m: _formula(m, True), text)
    text = sub(r"\bPM\s?(\d+(?:[.,]\d+)?)\b", lambda m: "pe eme " + m[1].replace(".", ","), text)

    def scaled(match: re.Match[str]) -> str:
        name = match["money"] or match["front"]
        if not name:
            return match.group()
        scale = table["scales"][match["scale"]]
        if match["n"] == "1" and scale == "millones de":
            return f"un millón de {money[name][1]}"
        return f"{match['n']} {scale} {money[name][1]}"

    text = rules.scale.sub(scaled, text)
    text = sub(rf"(?<=\d){_S}?(?:p\.{_S}?p\.|pp\b\.?)", " puntos porcentuales", text)
    text = sub(rf"(?<=\d){_S}?(?:p\.{_S}?b\.|pb\b\.?)", " puntos básicos", text)
    text = sub(r"\b100\s?%", "cien por cien", text)

    def period(match: re.Match[str]) -> str:
        letter, number = match["a"] or match["d"], int(match["b"] or match["c"])
        quarter = letter in "TQ"
        if not quarter and number > 2:
            return match.group()
        known = re.search(r"\b(?:el|del|al|un|cada|este|ese|último)\s+$", text[:match.start()], re.IGNORECASE)
        name = "primer segundo tercer cuarto".split()[number - 1]
        return f"{'' if known else 'el '}{name} {'trimestre' if quarter else 'semestre'}" + (f" de {match['year']}" if match["year"] else "")

    text = sub(r"\b(?:(?P<a>[TQSH])(?P<b>[1-4])|(?P<c>[1-4])(?P<d>[TQSH]))(?:(?:\s+de|-)?\s*(?P<year>(?:19|20)\d\d))?\b(?!\s?[%€])", period, text)

    # Clock, pace, laws, codes and years.
    text = sub(r"\b(\d{1,2}):(\d{2})\s?min/km\b", lambda m: f"{m[1]} minutos {int(m[2])} por kilómetro", text)
    text = sub(r"(\d{1,2}:\d{2})\s?h\b\.?(?=\W|$)", r"\1", text)
    text = sub(r"\b([Dd])e (\d{1,2}):(\d{2}) a (\d{1,2}):(\d{2})\b", lambda m: f"{m[1]}e {_clock(int(m[2]), int(m[3]))} a {_clock(int(m[4]), int(m[5]))}", text)
    text = sub(r"\b([Ll]as?) (\d{1,2}):00\b", lambda m: f"{m[1]} {_clock(int(m[2]), 0)}" + (" horas" if int(m[2]) > 12 else ""), text)
    text = sub(r"\b(\d{1,5})/((?:19|20)\d{2})\b(?!/)(?<!\d/\d\d/\d{4})", lambda m: m.group() if text[:m.start()].endswith("/") else f"{int(m[1])} de {m[2]}", text)
    text = sub(r"\b((?:19|20)\d{2})/(\d{2})\b(?!/)", lambda m: f"{m[1]} {int(m[2])}", text)
    text = sub(r"\b((?:19|20)\d{2})/(\d{3,8})(?:-([A-Z]))?\b", lambda m: f"{m[1]}, {digits(m[2], True)}" + (f", {_letters(m[3], True)}" if m[3] else ""), text)
    text = sub(r"\b((?:1\d|20)\d{2})[-–]((?:1\d|20)\d{2})\b", r"\1 a \2", text)
    text = sub(r"\bc/\s*(?=[^\W\d_])", "calle ", text)

    # Fractions of a cup and of a cup final.
    for sign, (top, bottom) in _FRACTIONS.items():
        text = text.replace(sign, f" {top}/{bottom} ")
    text = sub(r"\b1/([248])\s+de\s+final\b", lambda m: {"2": "semifinales", "4": "cuartos de final", "8": "octavos de final"}[m[1]], text)
    text = sub(r"\b(\d+)\s+1/2\b", r"\1 y medio", text)

    def fraction(match: re.Match[str]) -> str:
        top, bottom, noun = int(match[1]), int(match[2]), (match[3] or "").strip()
        if bottom not in (2, 3, 4, 8) or top >= bottom:
            return match.group()
        noun = units[noun][0] if noun in units else table["quantities"].get(noun.rstrip("."), noun)
        if (top, bottom) == (1, 2):
            return (f"la mitad {noun}" if noun.startswith("de") else f"{'media' if feminine(noun) else 'medio'} {noun}") if noun else "un medio"
        name = {2: "medio", 3: "tercio", 4: "cuarto", 8: "octavo"}[bottom] + ("s" if top > 1 else "")
        return f"{cardinal(top, True, 'm')} {name} {'' if not noun or noun.startswith('de') else 'de '}{noun}".strip()

    text = rules.kitchen.sub(fraction, text)

    # Units, alone and per something.
    text = rules.money_rate.sub(lambda m: f"{(m['n'] + ' ') if m['n'] else ''}{money[m['top']][1]} por {(money.get(m['low']) or units.get(m['low']))[0]}", text)
    text = rules.rate.sub(lambda m: f"{_count(m['n'], *units[m['top']], True) if m['top'] in units else m['n'] + ' ' + m['top']} por {units[m['low']][0]}", text)
    text = rules.measure.sub(lambda m: _count(m["n"], *units[m["unit"]], True), text)
    text = sub(r"\b(horas?) (\S+ minutos?) (\S+ segundos?)\b", r"\1, \2 y \3", text)
    text = sub(r"\b(horas?|minutos?) (\S+ (?:minutos?|segundos?))\b", r"\1 y \2", text)
    text = sub(rf"\b(elevado a (?:menos )?[^\W\d_]+) ({_any(units)})/({_any(units)})(?!\w)", lambda m: f"{m[1]} {units[m[2]][1]} por {units[m[3]][0]}", text)
    text = sub(rf"\b(elevado a (?:menos )?[^\W\d_]+) ({_any(k for k in units if len(k) < 4 or k[-1] in '²³')})(?!\w)", lambda m: f"{m[1]} {units[m[2]][1]}", text)
    text = rules.alone.sub(lambda m: units[m.group()][0], text)

    def quantity(match: re.Match[str]) -> str:
        name, dot = table["quantities"][match["word"]], match["dot"] or ""
        if name == "puntos":
            value = int(re.sub(r"\D", "", match["n"].split(",")[0]))
            if re.search(r"peseta|cuesta|costaba|costó|precio|pagó|pagar|sueldo|jornal", text) or (value >= 200 and not re.search(r"punt|partid|gol|liga|test", text)):
                return match.group()  # Old money, not a score.
        one = name.removesuffix("es") if name == "unidades" else name.removesuffix("s")
        many = name if name.endswith("s") else name + ("s" if name[-1] in "aeiou" else "es")
        ends = dot and re.match(r"\s*$|\s+[A-ZÁÉÍÓÚ]", text[match.end():])
        return _count(match["n"], one, many, True) + ("." if ends else "")

    text = rules.quantity.sub(quantity, text)

    # Abbreviations.
    text = sub(rf"\b([Ss])(s?)\.{_S}*(?={_ROMAN_END})", lambda m: _case(m[1], "siglos " if m[2] else "siglo "), text)
    text = rules.titles.sub(lambda m: _case(m["word"], table["titles"][m["word"].lower()]) + m["gap"] if m["dot"] or m["word"][-1] in "ªa" and len(m["word"]) > 2
                            and m["word"].lower() not in ("sta",) else m.group(), text)
    text = rules.before_number.sub(lambda m: _case(m["word"], table["before_number"][m["word"].lower().rstrip(".")]) + " ", text)
    text = sub(r"\b([Dd])ir\.\s+(del?)\b", r"\1irección \2", text)
    text = sub(r"\b([Dd])irección del\b(?= museo| hospital| centro| instituto)", r"\1irector del", text)
    text = _abbreviations(text, rules, "«\"“(¿¡", keep=("av", "avda", "pza", "plza", "pl", "ctra", "dir", "tel", "urb", "ee. uu", "ee.uu", "a. c", "a.c", "d. c", "d.c", "vs", "expte"))
    text = rules.saints.sub("San ", text)
    text = rules.bare.sub(lambda m: table["bare"][m.group()], text)
    text = sub(r"\bUSB-([A-C])\b", lambda m: f"u ese be {_letters(m[1], True)}", text)

    # Roman numbers.
    text = rules.numbered.sub(lambda m: f"{m['word']} {cardinal(_roman(m['roman']), True)}", text)
    text = sub(rf"\b(?:siglos?|capítulos?|tomos?) [^\W\d_]+(?:(?:,| y| a| al| o) {_ROMAN_END})+",
               lambda m: sub(rf"\b{_ROMAN_END}", lambda r: cardinal(_roman(r.group()), True), m.group()), text)

    def monarch(match: re.Match[str]) -> str:
        number = _roman(match["roman"])
        if number > 30:
            return match.group()
        name = match["name"]
        return f"{name} " + (cardinal(number, True) if number > 10 else ordinal(number, True, "ª" if name[-1] == "a" or name == "Isabel" else "º"))

    text = rules.monarch.sub(monarch, text)

    def ordinal_noun(match: re.Match[str]) -> str:
        noun, number = match[2], _roman(match[1])
        female = noun.lower() in rules.feminine_ordinals
        if not female and noun.lower() not in rules.masculine_ordinals:
            return match.group()
        return f"{cardinal(number, True) if number > 20 else ordinal(number, True, 'ª' if female else 'er' if number in (1, 3) else 'º')} {noun}"

    text = sub(rf"\b({_ROMAN_END}){_S}+([^\W\d_]+)", ordinal_noun, text)

    text = _MAIL.sub(lambda m: f"{m[1].replace('.', ' punto ').replace('_', ' guion bajo ')} arroba {m[2].replace('.', ' punto ')}", text)
    text = _FILE.sub(lambda m: _filename(m, True), text)
    text = _DOMAIN.sub(lambda m: m[1].replace(".", " punto ").replace("-", " "), text)
    text = _VERSION.sub(lambda m: _version(m, True), text)
    text = sub(r"(?<![\w.])v(\d{1,3})(\+)?(?!\w)", lambda m: f"versión {m[1]}" + (" o superior" if m[2] else ""), text)
    text = _scores(text, True)
    text = sub(rf"(?<![\w.,/])(\d{{1,4}}){_S}?[x×]{_S}?(?=\d)", r"\1 por ", text)
    text = sub(r"(?<![\w.,])(\d{1,4})\s?B\b(?!\.)", r"\1 be", text)
    text = _signs(text, True)
    text = sub(r"\b([^\W\d_]{2,}[oea]s?)/(?:as?|os?|es)\b", r"\1", text)
    text = sub(r"\b(él|ella|el|la|los|las|uno|una|sí|no)/(él|ella|el|la|los|las|uno|una|no|sí)\b", r"\1 o \2", text)
    text = sub(r"(?<=[^\W\d_]{2})/(?=[^\W\d_]{2})", " ", text)
    text = _acronyms(_agree(text), rules.acronyms, True)
    return _tidy(_foreign(text, True))


_NOT_COUNTED = frozenset("de del a al y o u en con por para que es se el la los las un una entre como más menos coma punto elevado igual menor mayor millón "
                         "millones mil euros dólares libras medio uno dos tres cuatro cinco seis siete ocho nueve be fue era son ha y se está ya no".split())


def _agree(text: str) -> str:
    """«1 sobre» is «un sobre»; «450 plazas», «cuatrocientas cincuenta plazas»."""
    def one(match: re.Match[str]) -> str:
        value, noun = int(match[1].replace(".", "")), match[2]
        female = feminine(noun)
        if noun.lower() in _NOT_COUNTED or re.search(r"\b(?:[Ee]l|[Dd]el|[Aa]l|número|página|capítulo)\s$", text[:match.start()]):
            return match.group()
        if value == 1:
            return f"{'una' if female else 'un'} {noun}"
        if value % 10 == 1 and value % 100 != 11 or female and value % 1000 >= 200:
            return f"{cardinal(value, True, 'f' if female else 'm')} {noun}"
        return match.group()

    return re.sub(rf"(?<![\w.,:/-])(\d{{1,3}}(?:\.\d{{3}})*){_S}([a-záéíóúñü]{{2,}})\b", one, text)


def _abbreviations(text: str, rules: _Rules, opening: str, keep: tuple[str, ...]) -> str:
    def say(match: re.Match[str]) -> str:
        word, following = match["word"], match["next"]
        if not rules.es and word.lower() in _MONTH_DAY and not word[0].isupper():
            return match.group()
        spoken = rules.table["anywhere"][word.lower()]
        spoken = spoken if spoken[0].isupper() else _case(word, spoken) if len(word) > 2 or "." not in word else spoken
        # The full stop of the abbreviation can also be the one of the sentence.
        ends = not following or (match["gap"] and following.isupper() and word.lower() not in keep)
        gap = " " if following.isalnum() or following in opening else ""
        return spoken + ((". " if following else ".") if ends else gap) + following

    return rules.anywhere.sub(say, text)


# ------------------------------------------------------------------------------------------------ English

_MONTH_DAY = frozenset("jan feb mar apr jun jul aug sep sept oct nov dec mon tue tues wed thu thurs fri sat sun min max est".split())
_COUNTED = (r"(?!\s*(?:%|percent|people|years|times|miles|feet|met(?:re|er)s|kilos|dollars|pounds|euros|tons|words|pages|steps|hours|days|homes|"
            r"copies|units|points|degrees|calories|grams|votes|seats|books|children|workers|men|women)\b)")


# «A $3 bn plant» is a three billion dollar plant.
_NOUN_AFTER = r" (?!(?:in|of|for|on|to|from|and|or|a|an|per|this|last|by|at|the|that|which|is|was|were|are|will|would|with|less|more|over|under|each|every|as|than|but|when|while|if|since|after|before|between|during|annually|yearly|worth)\b)[a-z]+"


def year(value: int) -> str:
    """«1887» as a year: eighteen eighty-seven."""
    head, tail = divmod(value, 100)
    if 2000 <= value <= 2009 or not tail and not head % 10:
        return cardinal(value, False)
    return f"{cardinal(head, False)} " + ("hundred" if not tail else ("oh " if tail < 10 else "") + cardinal(tail, False))


def _decade(tens: int) -> str:
    name = cardinal(tens, False)
    return name[:-1] + "ies" if name.endswith("y") else name + "s"


def _english(text: str) -> str:
    rules, sub = _rules("en"), re.sub
    table, units, money = rules.table, rules.units, rules.money
    text = sub(rf"(\d)\s*[x×]\s*10(?=[{_UP}^])", r"\1 times 10", text)
    text = _POWER.sub(lambda m: _power(m, False), text)
    text = _FORMULA.sub(lambda m: _formula(m, False), text)
    text = sub(r"\bPM\s?(\d+(?:\.\d+)?)\b", r"P M \1", text)
    text = rules.scale.sub(lambda m: f"{m['n']} {table['scales'][m['scale']]} {money[m['money'] or m['front']][not re.match(_NOUN_AFTER, text[m.end():])]}" if m["money"] or m["front"] else m.group(), text)

    def period(match: re.Match[str]) -> str:
        number, quarter = int(match["n"]), match["h"] == "Q"
        if not quarter and number > 2:
            return match.group()
        known = re.search(r"\b(?:the|a|each|every|last|this)\s+$", text[:match.start()], re.IGNORECASE)
        return f"{'' if known else 'the '}{'first second third fourth'.split()[number - 1]} {'quarter' if quarter else 'half'}" + (f" of {year(int(match['year']))}" if match["year"] else "")

    text = sub(r"\b(?P<h>[QH])(?P<n>[1-4])(?:\s*(?:of\s+)?(?P<year>(?:19|20)\d\d))?\b", period, text)
    text = sub(r"\$0\.(\d\d)\b", lambda m: f"{int(m[1])} cents", text)

    # Decades, dates and years.
    text = sub(r"(?<![\w.,])['’](\d)0s\b", lambda m: _decade(int(m[1]) * 10), text)
    text = sub(r"\b(1[1-9]|20)([1-9])0s\b", lambda m: f"{cardinal(int(m[1]), False)} {_decade(int(m[2]) * 10)}", text)
    text = sub(rf"\b({'|'.join(_MONTHS)})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:1[1-9]|20)\d\d)\b",
               lambda m: f"{_MONTHS[m[1]]} {ordinal(int(m[2]), False, _suffix(int(m[2])))}, {year(int(m[3]))}", text)
    text = sub(rf"\b({'|'.join(_MONTHS)})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!\d|[:.]\d)", lambda m: f"{_MONTHS[m[1]]} {ordinal(int(m[2]), False, _suffix(int(m[2])))}", text)
    text = sub(r"\b(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])/((?:19|20)\d\d)\b",
               lambda m: f"{_MONTH_LIST[int(m[1]) - 1]} {ordinal(int(m[2]), False, _suffix(int(m[2])))}, {year(int(m[3]))}", text)
    span = r"(?:1[1-9]|20)\d\d"
    text = sub(rf"(?<![\w.,$£€#/-])({span})[-–]({span})(?![\w/]|[.,]\d)", lambda m: f"{year(int(m[1]))} to {year(int(m[2]))}", text)
    text = sub(rf"(?<![\w.,$£€#/-])({span})(?![\w/%-]|[.,]\d){_COUNTED}", lambda m: year(int(m[1])), text)

    # Heights, ratios, error codes and hours.
    text = sub(r"\b(\d)['’′]\s?(\d{1,2})[\"”″]", r"\1 foot \2", text)
    text = sub(r"\b(\d+)[\"″](?!\w)", r"\1 inches", text)
    text = sub(r"(?<![\d:])1:(\d{2,4}|[1-9])\b(?!\s?[ap]\.?m)", r"1 to \1", text)
    text = sub(r"\b((?:error|status|code|http)\s+)([1-5])(\d)(\d)\b", lambda m: m[1] + " ".join("oh" if d == "0" else digits(d, False) for d in m.groups()[1:]), text, flags=re.IGNORECASE)
    text = sub(r"\b([1-5])xx\b", lambda m: f"{cardinal(int(m[1]), False)} hundred", text)
    text = sub(r"(?<=\d)\s?([ap])\.?m\.(\s+[A-Z]|\s*$)", lambda m: f" {m[1]}m.{m[2]}", text)
    text = sub(r"(?<=\d)\s?([ap])\.m\.?(?!\w)|(?<=\d)([ap])m\b", lambda m: f" {m[1] or m[2]}m", text)

    for sign, (top, bottom) in _FRACTIONS.items():
        text = text.replace(sign, f" {top}/{bottom} ")
    text = sub(r"\b(\d+)\s+1/2\b", r"\1 and a half", text)
    text = sub(r"(?<![\w/.,])1/2(?:\s+(?:of\s+)?(?:an?\s+)?([a-z]+))?(?!\w)", lambda m: f"half a{'n' if m[1][0] in 'aeiou' or m[1] == 'hour' else ''} {m[1]}" if m[1] else "one half", text)
    text = rules.money_rate.sub(lambda m: f"{(m['n'] + ' ') if m['n'] else ''}{money[m['top']][1]} per {(money.get(m['low']) or units.get(m['low']))[0]}", text)
    text = rules.rate.sub(lambda m: f"{_count(m['n'], *units[m['top']], False) if m['top'] in units else m['n'] + ' ' + m['top']} per {units[m['low']][0]}", text)
    text = rules.measure.sub(lambda m: _count(m["n"], *units[m["unit"]], False), text)
    text = rules.alone.sub(lambda m: units[m.group()][0], text)

    def quantity(match: re.Match[str]) -> str:
        name = table["quantities"][match["word"]]
        if match["word"] in ("in", "mos") and not match["dot"]:
            return match.group()
        one = {"feet": "foot", "inches": "inch"}.get(name, name.removesuffix("s"))
        ends = match["dot"] and re.match(r"\s*$|\s+[A-Z]", text[match.end():])
        return _count(match["n"], one, name if name.endswith("s") or name == "feet" else name + "s", False) + ("." if ends else "")

    text = rules.quantity.sub(quantity, text)
    text = sub(r"(?<=\d) ([ap])m\b", lambda m: f" {m[1].upper()} M", text)
    text = rules.after_name.sub(lambda m: f"{m['name']} {table['after_name'][m['word'].lower()].capitalize()}" + ("." if re.match(r"\s*$|\s+[A-Z]", text[m.end():]) else ""), text)
    text = rules.titles.sub(lambda m: _case(m["word"], table["titles"][m["word"].lower()]) + m["gap"] if m["word"][0].isupper() and (m["dot"] or m["word"] in ("Mr", "Mrs", "Ms", "Dr")) else m.group(), text)
    text = sub(r"\b(Mr|Mrs|Ms|Dr)\.(?=\s+(?:&|and)\s)", lambda m: _case("X", table["titles"][m[1].lower()]), text)
    text = rules.before_number.sub(lambda m: _case(m["word"], table["before_number"][m["word"].lower().rstrip(".")]) + " ", text)
    text = _abbreviations(text, rules, "\"“('", keep=tuple(key for key in table["anywhere"] if key != "etc"))
    text = rules.bare.sub(lambda m: table["bare"][m.group()], text)
    text = sub(r"\bUSB-([A-C])\b", r"U S B \1", text)
    text = rules.numbered.sub(lambda m: f"{m['word']} {cardinal(_roman(m['roman']), False)}" if len(m["roman"]) > 1 or m["roman"] in "VX" or m["word"][0].isupper() else m.group(), text)
    text = rules.monarch.sub(lambda m: f"{m['name']} the {ordinal(_roman(m['roman']), False, _suffix(_roman(m['roman'])))}" if len(m["roman"]) > 1 or m["roman"] in "VX" else m.group(), text)
    text = _MAIL.sub(lambda m: f"{m[1].replace('.', ' dot ')} at {m[2].replace('.', ' dot ')}", text)
    text = _FILE.sub(lambda m: _filename(m, False), text)
    text = _DOMAIN.sub(lambda m: m[1].replace(".", " dot ").replace("-", " "), text)
    text = _VERSION.sub(lambda m: _version(m, False), text)
    text = sub(r"(?<![\w.])v(\d{1,3})(\+)?(?!\w)", lambda m: f"version {m[1]}" + (" or later" if m[2] else ""), text)
    text = sub(r"\b([A-Z]{1,3})(\d{1,5})\b", lambda m: f"{_letters(m[1], False)} " + (digits(m[2], False) if len(m[2]) > 2 else m[2]), text)
    text = _scores(text, False)
    text = sub(rf"(?<![\w.,/])(\d{{1,4}}){_S}?[x×]{_S}?(?=\d)", r"\1 by ", text)
    text = _signs(text, False).replace("♭", " flat").replace("♯", " sharp")
    text = sub(r"(?<=[^\W\d_]{2})/(?=[^\W\d_]{2})", " ", text)
    return _tidy(_foreign(_acronyms(text, rules.acronyms, False), False))


def reword(text: str, *, language: str = "es-ES") -> str:
    """The words a reader says. What is between ``[[`` and ``]]`` is a control of the caller and is not touched."""
    speak = _english if language.lower().startswith("en") else _spanish
    out = []
    for index, part in enumerate(re.split(r"(\[\[[^\[\]\r\n]+\]\])", text.replace("μ", "µ"))):
        if index % 2 or not part.strip():
            out.append(part)
        else:
            out += [part[:len(part) - len(part.lstrip())], speak(part), part[len(part.rstrip()):]]
    return "".join(out)
