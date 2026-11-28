"""Exact Spanish quantities for the text rules."""

from __future__ import annotations

from decimal import Decimal
import re
import unicodedata


def fold(text: str) -> str:
    """Case and accents do not affect recognition; keep ñ distinct from n."""
    text = unicodedata.normalize("NFC", text).lower()
    folded = []
    for char in text:
        plain = "".join(c for c in unicodedata.normalize("NFD", char) if not unicodedata.combining(c))
        folded.append(plain if char != "ñ" and len(plain) == 1 else char)
    return "".join(folded)


_DIGITS = "cero uno dos tres cuatro cinco seis siete ocho nueve".split()
DIGIT_WORDS = {word: index for index, word in enumerate(_DIGITS)}
_UNITS = {**DIGIT_WORDS, "un": 1, "una": 1}
_TEENS = dict(zip(
    "diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve".split(),
    range(10, 20),
))
_TWENTIES = {
    "veinte": 20, "veintiun": 21, "veintiuna": 21,
    **{"veinti" + word: 20 + value for word, value in list(DIGIT_WORDS.items())[1:]},
}
_TENS = dict(zip("treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(), range(30, 100, 10)))
_HUNDREDS = {
    "ciento": 100, "doscientos": 200, "trescientos": 300, "cuatrocientos": 400,
    "quinientos": 500, "seiscientos": 600, "setecientos": 700, "ochocientos": 800,
    "novecientos": 900,
}
_HUNDREDS.update({word[:-2] + "as": value for word, value in list(_HUNDREDS.items()) if value > 100})
_STANDALONE = {**_UNITS, **_TEENS, **_TWENTIES, **_TENS, **_HUNDREDS, "cien": 100}
NUMBER_WORDS = frozenset((*_STANDALONE, "mil", "millon", "millones", "y"))
NUMBER_PART = r"(?:[0-9]+(?:[.,][0-9]+)*|" + "|".join(
    sorted(NUMBER_WORDS - {"y"}, key=lambda word: (-len(word), word))
) + r")"
NUMBER = rf"(?<!\w){NUMBER_PART}(?:\s+(?:y\s+)?{NUMBER_PART})*(?!\w)"
EURO_UNIT = r"(?:euros?|eur|€)(?!\w)"
CENT_UNIT = r"centimos?\b"
CURRENCY_UNIT = rf"(?:{EURO_UNIT}|{CENT_UNIT})"
_AMOUNT_FRACTION = rf"{NUMBER}(?:\s+{CENT_UNIT})?"
_EURO_GAP = r"(?:(?:(?<=millon)|(?<=millones))\s+de\s+|\s*)"
# A second quantity with its own euro unit is a separate amount.
_EURO_TAIL = (
    rf"(?:(?!\s+(?:(?:con|y)\s+)?{NUMBER}{_EURO_GAP}{EURO_UNIT})"
    rf"\s+(?:(?:con|y)\s+(?:medio|pico)\b|(?:(?:con|y)\s+)?{_AMOUNT_FRACTION}))?"
)
AMOUNT = (
    rf"(?<!\w)(?:menos\s+|mas\s+|[-−+]\s*)?{NUMBER}"
    rf"(?:{_EURO_GAP}{EURO_UNIT}{_EURO_TAIL}|\s+{CENT_UNIT}"
    rf"|\s+(?:con|coma|punto)\s+{NUMBER}(?:\s*{CURRENCY_UNIT})?)?"
)
_EURO = re.compile(EURO_UNIT)


def _under_thousand(words: list[str]) -> int | None:
    if len(words) == 1:
        return _STANDALONE.get(words[0])
    if not words:
        return None
    if words[0] in _HUNDREDS:
        tail = _under_thousand(words[1:])
        if tail is not None and 0 < tail < 100:
            return _HUNDREDS[words[0]] + tail
    if len(words) == 3 and words[0] in _TENS and words[1] == "y" and _UNITS.get(words[2], 0):
        return _TENS[words[0]] + _UNITS[words[2]]
    return None


def _under_million(words: list[str]) -> int | None:
    if "mil" not in words:
        return _under_thousand(words)
    if words.count("mil") != 1:
        return None
    index = words.index("mil")
    left = _under_thousand(words[:index]) if index else 1
    right = _under_thousand(words[index + 1:]) if index + 1 < len(words) else 0
    if left and right is not None:
        return left * 1000 + right
    return None


def word_integer(words: list[str]) -> int | None:
    scales = [i for i, word in enumerate(words) if word in {"millon", "millones"}]
    if not scales:
        return _under_million(words)
    if len(scales) != 1:
        return None
    index = scales[0]
    left = _under_million(words[:index])
    right = _under_million(words[index + 1:]) if index + 1 < len(words) else 0
    if left and (left == 1) == (words[index] == "millon") and right is not None:
        return left * 1_000_000 + right
    return None


def _digits_value(text: str) -> Decimal | None:
    if re.fullmatch(r"[0-9]{1,15}", text):
        return Decimal(text)
    if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{3}){1,4}(?:,[0-9]{1,12})?", text):
        return Decimal(text.replace(".", "").replace(",", "."))
    if re.fullmatch(r"[0-9]{1,15}[.,][0-9]{1,12}", text):
        return Decimal(text.replace(",", "."))
    return None


def _fraction(text: str) -> str | None:
    words = text.split()
    if re.fullmatch(r"[0-9]{1,12}", text):
        return text
    if words and all(word in DIGIT_WORDS for word in words):
        return "".join(str(DIGIT_WORDS[word]) for word in words)
    value = word_integer(words)
    return str(value) if value is not None else None


def number_value(text: str) -> Decimal | None:
    text = " ".join(fold(text).split())
    sign = -1 if re.match(r"^(?:menos\s+|[-−])", text) else 1
    text = re.sub(r"^(?:menos\s+|[-−+]|\bmas\s+)", "", text).strip()
    whole, marker, decimals = re.split(r"\s+(coma|punto)\s+", text, maxsplit=1) if re.search(
        r"\s+(?:coma|punto)\s+", text
    ) else (text, "", "")
    value = _digits_value(whole)
    if value is None:
        integer = word_integer(whole.split())
        if integer is None:
            return None
        value = Decimal(integer)
    if marker:
        fraction = _fraction(decimals)
        if fraction is None or len(fraction) > 12 or "." in str(value):
            return None
        value = Decimal(f"{value}.{fraction}")
    return sign * value


def _with_cents(left: str, right: str) -> int | None:
    whole = number_value(left)
    if whole is None or whole.as_tuple().exponent < 0:
        return None
    fraction = "50" if right == "medio" else _fraction(re.sub(rf"\s+{CENT_UNIT}$", "", right))
    if fraction is None or len(fraction) > 2:
        return None
    cents = int(whole) * 100
    return cents - int(fraction) if left.startswith(("menos ", "-", "−")) else cents + int(fraction)


def cents_value(text: str) -> int | None:
    """Parse a full EUR phrase. «Con cinco» is five cents; «coma cinco» is fifty."""
    text = " ".join(fold(text).split())
    if euro := _EURO.search(text):
        left = text[:euro.start()].strip()
        if re.search(r"\b(?:millon|millones) de$", left):
            left = left.removesuffix(" de")
        tail = text[euro.end():].strip()
        if tail:
            # A suffix after an explicit euro unit is in cents, except when
            # another euro unit makes it a second independent amount.
            return _with_cents(left, re.sub(r"^(?:con|y)\s+", "", tail))
        text = left
    if text.endswith(" y medio"):
        return _with_cents(text.removesuffix(" y medio"), "medio")
    if " con " in text:
        return _with_cents(*text.split(" con ", 1))
    if re.search(rf"\s+{CENT_UNIT}$", text):
        value = number_value(re.sub(rf"\s+{CENT_UNIT}$", "", text))
        return int(value) if value is not None and value == value.to_integral_value() else None
    value = number_value(text)
    if value is None or value.as_tuple().exponent < -2:
        return None
    return int(value * 100)
