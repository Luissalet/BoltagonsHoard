
"""Cardinals, ordinals and lossless decimal spelling for speech rules."""

from __future__ import annotations

import re
from contextvars import ContextVar

# A text that is listened to says «coma ciento noventa y cinco», where a dictated figure is checked digit by digit.
NATURAL: ContextVar[bool] = ContextVar("natural_figures", default=False)

ES_DIGITS = "cero uno dos tres cuatro cinco seis siete ocho nueve".split()
EN_DIGITS = "zero one two three four five six seven eight nine".split()
_ES_SMALL = ES_DIGITS + (
    "diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve "
    "veinte veintiuno veintidós veintitrés veinticuatro veinticinco veintiséis "
    "veintisiete veintiocho veintinueve"
).split()
_EN_SMALL = EN_DIGITS + "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_ES_TENS = "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split()
_EN_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_ES_HUNDREDS = (
    "doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos"
).split()
_EN_SCALES = "thousand million billion trillion quadrillion".split()


def digits(value: str, spanish: bool) -> str:
    names = ES_DIGITS if spanish else EN_DIGITS
    return " ".join(names[int(char)] for char in value)


def cardinal(value: int, spanish: bool, gender: str = "") -> str:
    """Render a nonnegative integer below 10**18."""
    if not spanish:
        if value < 20:
            return _EN_SMALL[value]
        if value < 100:
            tens, tail = divmod(value, 10)
            return _EN_TENS[tens - 2] + ("-" + _EN_SMALL[tail] if tail else "")
        if value < 1000:
            hundreds, tail = divmod(value, 100)
            return _EN_SMALL[hundreds] + " hundred" + (" " + cardinal(tail, False) if tail else "")
        scale = (len(str(value)) - 1) // 3
        lead, tail = divmod(value, 1000 ** scale)
        head = cardinal(lead, False) + " " + _EN_SCALES[scale - 1]
        return head + (" " + cardinal(tail, False) if tail else "")

    if value < 30:
        if value == 1:
            return {"m": "un", "f": "una"}.get(gender, "uno")
        if value == 21:
            return {"m": "veintiún", "f": "veintiuna"}.get(gender, "veintiuno")
        return _ES_SMALL[value]
    if value < 100:
        tens, tail = divmod(value, 10)
        return _ES_TENS[tens - 3] + (" y " + cardinal(tail, True, gender) if tail else "")
    if value < 1000:
        hundreds, tail = divmod(value, 100)
        if value == 100:
            return "cien"
        head = "ciento" if hundreds == 1 else _ES_HUNDREDS[hundreds - 2]
        if gender == "f" and hundreds > 1:
            head = head[:-2] + "as"
    elif value < 1_000_000:
        thousands, tail = divmod(value, 1000)
        head = (cardinal(thousands, True, "f" if gender == "f" else "m") + " " if thousands > 1 else "") + "mil"
    else:
        divisor, singular, plural = (10**12, "billón", "billones") if value >= 10**12 else (10**6, "millón", "millones")
        lead, tail = divmod(value, divisor)
        head = cardinal(lead, True, "m") + " " + (singular if lead == 1 else plural)
    return head + (" " + cardinal(tail, True, gender) if tail else "")


def _decimals(fraction: str) -> str:
    bare = fraction.lstrip("0")
    if len(bare) > 3 or not bare:
        return digits(fraction, True)
    return "cero " * (len(fraction) - len(bare)) + cardinal(int(bare), True)


def number_parts(value: str, spanish: bool) -> tuple[str, str, str] | None:
    """Return sign, integer digits and fraction digits, without rounding."""
    sign = value[0] if value and value[0] in "+-−" else ""
    body = value[len(sign):]
    group, decimal = (".", ",") if spanish else (",", ".")
    grouping = re.escape(group) + r"|[ \u00a0\u202f]"
    whole, marker, fraction = body.partition(decimal)
    if not re.fullmatch(r"[0-9]+", whole):
        grouped = rf"[1-9][0-9]{{0,2}}(?P<sep>{grouping})[0-9]{{3}}(?:(?P=sep)[0-9]{{3}})*"
        if re.fullmatch(grouped, whole):
            whole = re.sub(r"\D", "", whole)
        elif not marker and spanish and re.fullmatch(r"[0-9]+\.[0-9]+", whole):
            whole, fraction = whole.split(".")
        else:
            return None
    if marker and not re.fullmatch(r"[0-9]+", fraction):
        return None
    return sign, whole, fraction


def signed(sign: str, body: str, spanish: bool) -> str:
    if not sign:
        return body
    word = ("más" if spanish else "plus") if sign == "+" else ("menos" if spanish else "minus")
    return f"{word} {body}"


def say_number(parts: tuple[str, str, str], spanish: bool, gender: str = "") -> str:
    sign, whole, fraction = parts
    if len(whole) > 18 or (len(whole) > 1 and whole.startswith("0")):
        head = digits(whole, spanish)
    else:
        head = cardinal(int(whole), spanish, "" if fraction else gender)
    if fraction:
        marker = "coma" if spanish else "point"
        head = f"{head} {marker} {_decimals(fraction) if spanish and NATURAL.get() else digits(fraction, spanish)}"
    return signed(sign, head, spanish)


_ES_ORDINAL_UNITS = "primero segundo tercero cuarto quinto sexto séptimo octavo noveno".split()
_ES_ORDINAL_TENS = (
    "décimo vigésimo trigésimo cuadragésimo quincuagésimo sexagésimo septuagésimo octogésimo nonagésimo"
).split()
_ES_ORDINAL_HUNDREDS = (
    "centésimo ducentésimo tricentésimo cuadringentésimo quingentésimo sexcentésimo "
    "septingentésimo octingentésimo noningentésimo"
).split()
_EN_IRREGULAR = {
    "one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
    "nine": "ninth", "twelve": "twelfth",
}


def ordinal(value: int, spanish: bool, ending: str) -> str | None:
    if value == 0:
        return None
    if not spanish:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th") if not 11 <= value % 100 <= 13 else "th"
        if ending != suffix:
            return None
        spoken = cardinal(value, False)
        last = re.search(r"[a-z]+$", spoken).group()
        word = _EN_IRREGULAR.get(last, last[:-1] + "ieth" if last.endswith("y") else last + "th")
        return spoken[:-len(last)] + word
    if value > 1000:
        return None
    if value == 1000:
        words = ["milésimo"]
    else:
        hundreds, rest = divmod(value, 100)
        tens, unit = divmod(rest, 10)
        words = [_ES_ORDINAL_HUNDREDS[hundreds - 1]] if hundreds else []
        if rest in (11, 12):
            words.append({11: "undécimo", 12: "duodécimo"}[rest])
        else:
            if tens:
                words.append(_ES_ORDINAL_TENS[tens - 1])
            if unit:
                words.append(_ES_ORDINAL_UNITS[unit - 1])
    if ending == "ª":
        words = [word[:-1] + "a" for word in words]
    elif ending in {"er", "ᵉʳ"} and words[-1] in {"primero", "tercero"}:
        words[-1] = words[-1][:-1]
    elif ending != "º":
        return None
    return " ".join(words)
