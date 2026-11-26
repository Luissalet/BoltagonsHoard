
"""Deterministic rendering of written text for a speech synthesizer."""

from __future__ import annotations

import json
import os
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from ..contract import WireModel
from ..hoard_link.idcheck import _IBAN_LENGTHS
from .speech_numbers import cardinal, digits, number_parts, ordinal, say_number, signed

VERSION = "cyrano.speech-normalize/v1"
SYNTHESIS_PROFILE = f"{VERSION}/figures"
Language = Literal["es-ES", "en", "en-US", "en-GB"]
_LANGUAGES = {"es": "es-ES", "es-es": "es-ES", "en": "en", "en-us": "en-US", "en-gb": "en-GB"}
_ES_LETTERS = "a be ce de e efe ge hache i jota ka ele eme ene o pe cu erre ese te u uve".split() + [
    "uve doble", "equis", "ye", "zeta",
]
_EN_LETTERS = "ay bee see dee ee ef gee aitch eye jay kay el em en oh pee cue ar ess tee you vee".split() + [
    "double you", "ex", "why", "zee",
]
_MONTHS_ES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
_MONTHS_EN = "january february march april may june july august september october november december".split()
_NAMED_MONTHS = {
    name: index
    for months in (_MONTHS_ES, _MONTHS_EN)
    for index, month in enumerate(months, 1)
    for name in (month, month[:3])
}
_NAMED_MONTHS.update({"sept": 9, "set": 9, "setiembre": 9})
_ACRONYMS = (
    "AI API ASR BBC CPU DNI DNA FAQ FPS FTP GPU HDMI HTML HTTP HTTPS IA IBAN IPC ISBN ISO JSON LED "
    "LLM MCP NASA NIE NFC PDF PIN RAM ROM RTX SDK SSD STT TCP TTS UI USB UTC UX VAT VGA VPN VRAM WAV XML"
).split()
_MODELS = ("GTX", "RTX", "RX")
_ES_CURRENCIES = {
    "EUR": ("euro", "euros", "céntimo", "céntimos", "m"),
    "ESP": ("peseta", "pesetas", "céntimo", "céntimos", "f"),
    "USD": ("dólar", "dólares", "centavo", "centavos", "m"),
    "CAD": ("dólar canadiense", "dólares canadienses", "centavo", "centavos", "m"),
    "AUD": ("dólar australiano", "dólares australianos", "centavo", "centavos", "m"),
    "GBP": ("libra", "libras", "penique", "peniques", "f"),
    "CHF": ("franco suizo", "francos suizos", "céntimo", "céntimos", "m"),
    "JPY": ("yen", "yenes", "", "", "m"),
    "CNY": ("yuan", "yuanes", "fen", "fenes", "m"),
    "MXN": ("peso mexicano", "pesos mexicanos", "centavo", "centavos", "m"),
    "BRL": ("real brasileño", "reales brasileños", "centavo", "centavos", "m"),
}
_EN_CURRENCIES = {
    "EUR": ("euro", "euros", "cent", "cents"),
    "ESP": ("peseta", "pesetas", "centimo", "centimos"),
    "USD": ("dollar", "dollars", "cent", "cents"),
    "CAD": ("canadian dollar", "canadian dollars", "cent", "cents"),
    "AUD": ("australian dollar", "australian dollars", "cent", "cents"),
    "GBP": ("pound", "pounds", "penny", "pence"),
    "CHF": ("swiss franc", "swiss francs", "centime", "centimes"),
    "JPY": ("yen", "yen", "", ""),
    "CNY": ("yuan", "yuan", "fen", "fen"),
    "MXN": ("mexican peso", "mexican pesos", "centavo", "centavos"),
    "BRL": ("brazilian real", "brazilian reais", "centavo", "centavos"),
}
_CURRENCY_ALIASES = {
    "€": "EUR", "$": "USD", "US$": "USD", "£": "GBP", "¥": "JPY", "₧": "ESP",
    "PTS.": "ESP", "PTS": "ESP", "R$": "BRL",
}
_SYMBOLS = {
    "+": ("más", "plus"), "-": ("menos", "minus"), "−": ("menos", "minus"),
    "=": ("igual a", "equals"), "×": ("por", "times"), "÷": ("entre", "divided by"),
    "*": ("por", "times"),
    "±": ("más o menos", "plus or minus"), "≤": ("menor o igual que", "less than or equal to"),
    "≥": ("mayor o igual que", "greater than or equal to"), "<": ("menor que", "less than"),
    ">": ("mayor que", "greater than"), "&": ("y", "and"), "@": ("arroba", "at"),
    "#": ("almohadilla", "hash"), "%": ("por ciento", "percent"), "‰": ("por mil", "per mille"),
    "©": ("derechos de autor", "copyright"), "®": ("marca registrada", "registered trademark"),
    "€": ("euro", "euro"), "$": ("dólar", "dollar"), "£": ("libra", "pound"), "¥": ("yen", "yen"),
}
# ES singular, plural and gender, then EN singular and plural.
_UNITS = {
    "m": ("metro", "metros", "m", "metre", "metres"),
    "km": ("kilómetro", "kilómetros", "m", "kilometre", "kilometres"),
    "cm": ("centímetro", "centímetros", "m", "centimetre", "centimetres"),
    "mm": ("milímetro", "milímetros", "m", "millimetre", "millimetres"),
    "m²": ("metro cuadrado", "metros cuadrados", "m", "square metre", "square metres"),
    "m³": ("metro cúbico", "metros cúbicos", "m", "cubic metre", "cubic metres"),
    "g": ("gramo", "gramos", "m", "gram", "grams"),
    "kg": ("kilogramo", "kilogramos", "m", "kilogram", "kilograms"),
    "mg": ("miligramo", "miligramos", "m", "milligram", "milligrams"),
    "µg": ("microgramo", "microgramos", "m", "microgram", "micrograms"),
    "l": ("litro", "litros", "m", "litre", "litres"),
    "ml": ("mililitro", "mililitros", "m", "millilitre", "millilitres"),
    "s": ("segundo", "segundos", "m", "second", "seconds"),
    "ms": ("milisegundo", "milisegundos", "m", "millisecond", "milliseconds"),
    "min": ("minuto", "minutos", "m", "minute", "minutes"),
    "h": ("hora", "horas", "f", "hour", "hours"),
    "°C": ("grado Celsius", "grados Celsius", "m", "degree Celsius", "degrees Celsius"),
    "°F": ("grado Fahrenheit", "grados Fahrenheit", "m", "degree Fahrenheit", "degrees Fahrenheit"),
    "°": ("grado", "grados", "m", "degree", "degrees"),
    "km/h": ("kilómetro por hora", "kilómetros por hora", "m", "kilometre per hour", "kilometres per hour"),
    "m/s": ("metro por segundo", "metros por segundo", "m", "metre per second", "metres per second"),
    "Hz": ("hercio", "hercios", "m", "hertz", "hertz"),
    "kHz": ("kilohercio", "kilohercios", "m", "kilohertz", "kilohertz"),
    "MHz": ("megahercio", "megahercios", "m", "megahertz", "megahertz"),
    "GHz": ("gigahercio", "gigahercios", "m", "gigahertz", "gigahertz"),
    "W": ("vatio", "vatios", "m", "watt", "watts"),
    "kW": ("kilovatio", "kilovatios", "m", "kilowatt", "kilowatts"),
    "kWh": ("kilovatio hora", "kilovatios hora", "m", "kilowatt-hour", "kilowatt-hours"),
    "V": ("voltio", "voltios", "m", "volt", "volts"),
    "A": ("amperio", "amperios", "m", "ampere", "amperes"),
    "B": ("byte", "bytes", "m", "byte", "bytes"),
    "KB": ("kilobyte", "kilobytes", "m", "kilobyte", "kilobytes"),
    "MB": ("megabyte", "megabytes", "m", "megabyte", "megabytes"),
    "GB": ("gigabyte", "gigabytes", "m", "gigabyte", "gigabytes"),
    "TB": ("terabyte", "terabytes", "m", "terabyte", "terabytes"),
    "MiB": ("mebibyte", "mebibytes", "m", "mebibyte", "mebibytes"),
    "GiB": ("gibibyte", "gibibytes", "m", "gibibyte", "gibibytes"),
}
_UNITS.update({"L": _UNITS["l"], "mL": _UNITS["ml"]})
_GENDER = {
    "f": "cuenta cuentas persona personas página páginas planta plantas unidad unidades entrada entradas salida salidas "
         "vez veces semana semanas tarjeta tarjetas pieza piezas hora horas peseta pesetas libra libras factura facturas "
         "palabra palabras bolsa bolsas foto fotos",
    "m": "euro euros céntimo céntimos dólar dólares peso pesos yen yenes yuan yuanes franco francos metro metros "
         "kilo kilos minuto minutos segundo segundos vatio vatios voltio voltios litro litros kilómetro kilómetros "
         "punto puntos día días año años archivo archivos caso casos",
}


def _alternatives(values) -> str:
    return "|".join(re.escape(value) for value in sorted(values, key=lambda value: (-len(value), value)))


_H = r"[ \t\u00a0\u202f]"
_NUMBER = r"[-+−]?(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+(?:[.,]+[0-9]+)*|[0-9]+(?:[.,]+[0-9]+)*)"
_MATH_MARK = r"(?:[+−=×÷*±≤≥<>]|(?<=\s)-(?=\s))"
_MATH_TERM = rf"{_H}*(?P<operator>{_MATH_MARK}){_H}*(?P<operand>{_NUMBER})"
_MONEY = rf"(?i:{_alternatives((*_ES_CURRENCIES, *_CURRENCY_ALIASES))})"
_UNIT = _alternatives(unit for unit in _UNITS if unit != "B")
_ACRONYM = _alternatives((*_ACRONYMS, *(".".join(name) for name in _ACRONYMS)))
_MODEL = _alternatives(_MODELS)
_MONTH = _alternatives(_NAMED_MONTHS)
_END = r"(?!\w|[./-]\w|[\ufe0e\ufe0f\u20e3\u200d])"
_NUMBER_END = _END + r"(?!,[0-9])"
_PHONE_CUE = re.compile(r"\b(?:tel(?:éfono)?|phone|mobile|móvil|llama(?:r)?(?: al)?|call)"
                        r"(?:[.:\s]+)$", re.IGNORECASE)
_DOTTED_PHONE = re.compile(
    r"(?:\+34\.)?[6789][0-9]{2}\.(?:[0-9]{3}\.[0-9]{3}|[0-9]{2}\.[0-9]{2}\.[0-9]{2})"
)
_DOTTED_NANP = re.compile(r"(?:\+1\.)?[0-9]{3}\.[0-9]{3}\.[0-9]{4}")
_TIME_CUE = re.compile(r"\b(?:la|las)\s+$", re.IGNORECASE)
_CALENDAR_CUE = re.compile(r"\b(?:fecha|día|dia)(?:\s*:\s*|\s+)$", re.IGNORECASE)
_CALENDAR_TIME = re.compile(r"\s+a\s+las?\s+[0-9]{1,2}:[0-9]{2}(?:\s*h)?\b", re.IGNORECASE)
_MASC_NEXT = re.compile(rf"{_H}+(?:{_alternatives(_GENDER['m'].split())})\b", re.IGNORECASE)
_FEM_NEXT = re.compile(rf"{_H}+(?:{_alternatives(_GENDER['f'].split())})\b", re.IGNORECASE)
_ORDINAL_MASC_NEXT = re.compile(
    rf"{_H}+(?:acto|aniversario|capítulo|día|grado|intento|lugar|piso|puesto|trimestre|volumen)\b",
    re.IGNORECASE,
)
_EMOJI = r"(?:[0-9#*][\ufe0e\ufe0f]?\u20e3|[^\s][\ufe0e\ufe0f](?:\u200d[^\s][\ufe0e\ufe0f]?)*)"
_OPAQUE = (
    _EMOJI + r"|"
    r"""(?i:(?<![\w.-])(?:(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>()"']+"""
    r"""|[\w.%+-]+@[\w.-]+\.[a-z]{2,}(?!\w)|(?:[a-z]:[\\/]|\\\\)[^\s<>"']+)"""
    r")"
    r"|\x60+[^\x60\n]+\x60+|[/~][\w.-]+(?:[/\\][\w.-]+)+"
    r"""|(?<![\w.-])[\w][\w.-]*[/\\][\w]+[\w./\\-]*\.[A-Za-z][A-Za-z0-9]*(?!\w)"""
    r"|</?[A-Za-z][^<>\r\n]*>|#[^\W\d_]\w*|[0-9]*%[^\W\d_]\w*%?"
)
# Exact country lengths keep a following word or another number outside the account.
_IBAN = "|".join(
    rf"{country}[0-9]{{2}}(?:{_H}?[-]?{'[0-9]' if country == 'ES' else '[A-Z0-9]'}{{4}})"
    rf"{{{(length - 4) // 4}}}"
    + (rf"{_H}?[-]?[A-Z0-9]{{{(length - 4) % 4}}}" if (length - 4) % 4 else "")
    for country, length in _IBAN_LENGTHS.items()
)
_STRUCTURED_TOKENS = (
    rf"(?P<opaque>{_OPAQUE})"
    rf"|(?<![\w./\\@])(?P<iban>(?ai:{_IBAN})){_END}"
    rf"|(?<![\w./\\@])(?P<date>(?:[0-9]{{4}}-[0-9]{{1,2}}-[0-9]{{1,2}}"
    rf"|[0-9]{{1,2}}(?P<date_sep>[/.-])[0-9]{{1,2}}(?P=date_sep)[0-9]{{4}}"
    rf"|[0-9]{{1,2}}-(?i:{_MONTH})|(?P<short_date>[0-9]{{1,2}}/[0-9]{{1,2}}))){_END}"
    rf"|(?<![\w:/])(?P<time>(?P<clock>[0-9]+:[0-9]+(?::[0-9]+)?)(?:{_H}*[hH])?){_END}"
    rf"|(?P<plate>(?P<plate_label>(?i:\b(?:matr[ií]cula|plate)(?:{_H}+|:{_H}*)))"
    rf"(?P<plate_digits>[0-9]{{4}}){_H}*(?P<plate_letters>[BCDFGHJKLMNPRSTVWXYZ]{{3}})){_END}"
    rf"|(?<![\w./\\@+-])(?P<phone>(?:\+34{_H}?)?[6789][0-9]{{2}}(?P<tel_sep>{_H}|-)"
    rf"[0-9]{{3}}(?P=tel_sep)[0-9]{{3}}"
    rf"|(?:\+34{_H}?)?[6789][0-9]{{2}}(?P<tel_pair>{_H}|-)[0-9]{{2}}(?P=tel_pair)"
    rf"[0-9]{{2}}(?P=tel_pair)[0-9]{{2}}"
    rf"|(?:\+1{_H})?(?:\([0-9]{{3}}\){_H}*|[0-9]{{3}}-)[0-9]{{3}}-[0-9]{{4}}"
    rf"|\+[1-9][0-9]{{0,2}}{_H}?(?:[0-9]{{2,5}}(?:{_H}|-)){{1,4}}[0-9]{{2,5}}"
    rf"|\+34{_H}?[6789][0-9]{{8}}){_END}"
    rf"|(?<![\w./\\@+-])(?P<math>{_NUMBER}(?:{_MATH_TERM})+){_NUMBER_END}"
    rf"|(?<![\w./\\@+-])(?P<model>(?P<model_name>{_MODEL}){_H}*(?P<model_num>[0-9]{{3,4}})"
    rf"(?:{_H}*(?P<model_suffix>Ti|XT|XTX|SUPER))?){_END}"
    rf"|(?<![\w./\\@+-])(?P<model_size>(?P<family>Qwen(?:3(?:-TTS)?)?){_H}+"
    rf"(?P<parameters>{_NUMBER})(?P<scale>[BM])){_END}"
    rf"|(?<![\w./\\@+-])(?P<money>(?P<outer_sign>[-+−]?)(?P<prefix>{_MONEY}){_H}*(?P<after_prefix>{_NUMBER})"
    rf"|(?P<before_suffix>{_NUMBER}){_H}*(?P<suffix>{_MONEY})){_END}"
    rf"|(?<![\w./\\@+-])(?P<measure>(?P<quantity>{_NUMBER})(?:{_H}*(?P<unit>{_UNIT}|[%‰])|{_H}+(?P<byte>B))){_END}"
    rf"|(?<![\w./\\@+-])(?<![0-9],)(?P<ordinal>(?P<order>[0-9]+)(?:\.?(?P<es_order>º|ª|er|ᵉʳ)"
    rf"|(?P<en_order>st|nd|rd|th))){_END}"
)
_OTHER_TOKENS = (
    # Keep decimal punctuation with the number. Preserve ambiguous mixed codes and numeric ranges.
    rf"|(?<![\w./\\@])(?P<compound>(?=[\w./:-]*[0-9])(?=[\w./:-]*[^\W\d])\w+(?:[./:-]\w+)+"
    rf"|[0-9]+(?:[.,]+[0-9]+)+\.?[^\W\d_]\w*"
    rf"|[+-]?(?=[\w]*[0-9])(?=[\w]*[^\W\d])\w+"
    rf"|[0-9]+(?:[/–—:-][0-9]+)+){_END}"
    rf"|(?<![\w./\\@+-])(?P<number>{_NUMBER}){_NUMBER_END}"
    rf"|(?<![\w./\\@-])(?P<acronym>{_ACRONYM}){_END}"
    rf"|(?<![\w&+<=>€$£¥])(?P<symbol>{_alternatives(mark for mark in _SYMBOLS if mark not in '-*')})"
    rf"(?![\w&+<=>€$£¥])"
)
_FIRST_OPERAND = re.compile(_NUMBER)
_EXPRESSION_TERMS = re.compile(_MATH_TERM)
_RESIDUAL_DIGITS = re.compile(rf"{_EMOJI}|(?P<figures>(?:(?!{_EMOJI})\d)+)")


def _canonical_language(language: str) -> Language:
    try:
        return _LANGUAGES[language.lower()]
    except KeyError:
        raise ValueError("Use es, es-ES, en, en-GB or en-US. / Usa es, es-ES, en, en-GB o en-US.") from None


def _spell_letters(value: str, language: Language) -> str:
    names = _ES_LETTERS if language == "es-ES" else _EN_LETTERS
    return " ".join("zed" if char == "Z" and language == "en-GB" else names[ord(char) - ord("A")]
                    for char in value.upper())


def _read_iban(raw: str, language: Language) -> str:
    tidy = re.sub(r"[\s-]", "", raw).upper()
    groups = [tidy[index:index + 4] for index in range(0, len(tidy), 4)]
    spanish = language == "es-ES"
    return ", ".join(" ".join(digits(char, spanish) if char.isdigit() else _spell_letters(char, language)
                              for char in group) for group in groups)


def _read_phone(raw: str, spanish: bool) -> str | None:
    raw_digits = raw.removeprefix("+").replace("(", "").replace(")", " ")
    groups = re.split(r"[\s.-]+", raw_digits)
    all_digits = "".join(groups)
    if raw.startswith("+") and not 7 <= len(all_digits) <= 15:
        return None
    if raw.startswith("+") and all_digits.startswith("34") and len(all_digits) == 11 and len(groups) < 3:
        number = all_digits[2:]
        groups = ["34", number[:3], number[3:6], number[6:]]
    elif len(groups) == 1 and len(all_digits) in {9, 10}:
        groups = [all_digits[:3], all_digits[3:6], all_digits[6:]]
    result = ", ".join(digits(group, spanish) for group in groups)
    return signed("+" if raw.startswith("+") else "", result, spanish)


def _read_date(raw: str, language: Language) -> str | None:
    spanish = language == "es-ES"
    year = None
    parts = re.split(r"[/.-]", raw.rstrip("."))
    if len(parts) == 2:
        day = int(parts[0])
        month = int(parts[1]) if parts[1].isdigit() else _NAMED_MONTHS[parts[1].lower()]
    elif len(parts[0]) == 4:
        year, month, day = map(int, parts)
    elif language in {"en", "en-US"}:
        month, day, year = map(int, parts)
    else:
        day, month, year = map(int, parts)
    try:
        date(2000 if year is None else year, month, day)
    except ValueError:
        return None
    year_words = cardinal(year, spanish) if year is not None else ""
    if spanish:
        return f"{cardinal(day, True)} de {_MONTHS_ES[month - 1]}" + (f" de {year_words}" if year_words else "")
    day_suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th") if not 11 <= day <= 13 else "th"
    result = f"{_MONTHS_EN[month - 1]} {ordinal(day, False, day_suffix)}"
    return result + (f", {year_words}" if year_words else "")


def _read_time(raw: str, spanish: bool, after_article: bool) -> str | None:
    if not re.fullmatch(r"[0-9]{1,2}:[0-9]{2}", raw):
        return None
    hours, minutes = map(int, raw.split(":"))
    if hours > 23 or minutes > 59:
        return None
    hour = cardinal(hours, spanish, "f")
    minute = cardinal(minutes, spanish)
    if spanish:
        article = "" if after_article else ("la " if hours == 1 else "las ")
        minute_words = ("cero " if minutes < 10 else "") + minute if minutes else "en punto"
        return f"{article}{hour} {minute_words}"
    return f"{hour} " + (("oh " if minutes < 10 else "") + minute if minutes else "hundred")


def _scale_link(spoken: str, spanish: bool) -> str:
    if spanish and spoken.endswith((" millón", " millones", " billón", " billones")):
        return spoken + " de"
    return spoken


def _read_money(raw: str, mark: str, spanish: bool) -> str | None:
    parts = number_parts(raw, spanish)
    # Two distinct separators disambiguate a foreign amount independently
    # of the language in which the surrounding sentence will be read.
    if parts is None and "." in raw and "," in raw:
        parts = number_parts(raw, not spanish)
    if parts is None:
        return None
    sign, whole, fraction = parts
    if len(whole) > 18:
        return None
    mark = mark.upper()
    code = _CURRENCY_ALIASES.get(mark, mark)
    unit, units, cent, cents = (_ES_CURRENCIES if spanish else _EN_CURRENCIES)[code][:4]
    gender = _ES_CURRENCIES[code][4] if spanish else ""
    number = int(whole)
    if len(fraction) > 2 or (fraction and not cent):
        return f"{say_number(parts, spanish)} {units}"
    head = _scale_link(cardinal(number, spanish, gender), spanish)
    result = f"{head} {unit if number == 1 else units}"
    if minor := int(fraction.ljust(2, "0")):
        link = "con" if spanish else "and"
        result += f" {link} {cardinal(minor, spanish, 'm')} {cent if minor == 1 else cents}"
    return signed(sign, result, spanish)


def _read_measure(raw: str, unit: str, spanish: bool) -> str | None:
    if not (parts := number_parts(raw, spanish)):
        return None
    if unit in {"%", "‰"}:
        return f"{say_number(parts, spanish)} {_SYMBOLS[unit][0 if spanish else 1]}"
    es_one, es_many, gender, en_one, en_many = _UNITS[unit]
    one, many = (es_one, es_many) if spanish else (en_one, en_many)
    _, whole, fraction = parts
    singular = whole.lstrip("0") == "1" and not fraction
    spoken = _scale_link(say_number(parts, spanish, gender), spanish)
    return f"{spoken} {one if singular else many}"


def _read_model(match: re.Match[str], language: Language, pronunciations: dict[str, str]) -> str:
    name, number, suffix = match.group("model_name", "model_num", "model_suffix")
    spanish = language == "es-ES"
    if len(number) == 4:
        model_number = " ".join(
            digits(pair, spanish) if pair.startswith("0") else cardinal(int(pair), spanish)
            for pair in (number[:2], number[2:])
        )
    else:
        model_number = digits(number, spanish) if number.startswith("0") else cardinal(int(number), spanish)
    name_words = pronunciations.get(name) or _spell_letters(name, language)
    result = f"{name_words} {model_number}"
    if suffix:
        suffix_words = ("súper" if spanish else "super") if suffix == "SUPER" else _spell_letters(suffix, language)
        result += f" {suffix_words}"
    return result


def _read_math(raw: str, spanish: bool) -> str | None:
    first = _FIRST_OPERAND.match(raw)
    parts = number_parts(first.group(), spanish)
    if parts is None:
        return None
    words = [say_number(parts, spanish)]
    for term in _EXPRESSION_TERMS.finditer(raw, first.end()):
        parts = number_parts(term["operand"], spanish)
        if parts is None:
            return None
        words.extend((_SYMBOLS[term["operator"]][0 if spanish else 1], say_number(parts, spanish)))
    return " ".join(words)


def _rewrite(match: re.Match[str], language: Language, pronunciations: dict[str, str]) -> str:
    original, source = match.group(), match.string
    spanish = language == "es-ES"
    kind = match.lastgroup
    result = None
    if kind == "iban":
        result = _read_iban(original, language)
    elif kind == "date":
        if not match["short_date"] or (spanish and (
            _CALENDAR_CUE.search(source, 0, match.start()) or _CALENDAR_TIME.match(source, match.end())
        )):
            result = _read_date(original, language)
    elif kind == "time":
        result = _read_time(match["clock"], spanish, bool(_TIME_CUE.search(source, 0, match.start())))
    elif kind == "plate":
        result = (f"{match['plate_label']}{digits(match['plate_digits'], spanish)} "
                  f"{_spell_letters(match['plate_letters'], language)}")
    elif kind == "phone":
        result = _read_phone(original, spanish)
    elif kind == "math":
        result = _read_math(original, spanish)
    elif kind == "model":
        result = _read_model(match, language, pronunciations)
    elif kind == "model_size":
        if parts := number_parts(match["parameters"], spanish):
            size = say_number(parts, spanish)
            if match["scale"] == "B":
                scale = "mil millones" if spanish else "billion"
            else:
                scale = "millones" if spanish else "million"
            result = f"{match['family']} {size} {scale}"
    elif kind == "money":
        outer, prefix, body, amount, suffix = match.group(
            "outer_sign", "prefix", "after_prefix", "before_suffix", "suffix",
        )
        if not (outer and body.startswith(("+", "-", "−"))) and source[match.end():match.end() + 1] not in {
            "€", "$", "£", "¥", "₧",
        }:
            result = _read_money(outer + body if prefix else amount, prefix or suffix, spanish)
    elif kind == "measure":
        result = _read_measure(match["quantity"], match["unit"] or match["byte"], spanish)
    elif kind == "ordinal":
        order, es_order, en_order = match.group("order", "es_order", "en_order")
        ending = es_order if spanish else en_order
        if ending and len(order) <= 18 and not order.startswith("0"):
            result = ordinal(int(order), spanish, ending)
            if spanish and result and _ORDINAL_MASC_NEXT.match(source, match.end()):
                if result.endswith(("primero", "tercero")):
                    result = result[:-1]
    elif kind == "number":
        telephone_shape = (
            (original.isdigit() and len(original) in ({9} if spanish else {9, 10}))
            or _DOTTED_PHONE.fullmatch(original)
            or (not spanish and _DOTTED_NANP.fullmatch(original))
        )
        if telephone_shape and _PHONE_CUE.search(source, 0, match.start()):
            result = _read_phone(original, spanish)
        elif parts := number_parts(original, spanish):
            gender = ""
            if spanish:
                if _MASC_NEXT.match(source, match.end()):
                    gender = "m"
                elif _FEM_NEXT.match(source, match.end()):
                    gender = "f"
            result = say_number(parts, spanish, gender)
            if gender:
                result = _scale_link(result, spanish)
    elif kind == "alias":
        result = pronunciations[original]
    elif kind == "acronym":
        letters = original.replace(".", "")
        result = pronunciations.get(letters) or _spell_letters(letters, language)
    elif kind == "symbol":
        result = _SYMBOLS[original][0 if spanish else 1]
    return original if result is None else result


_WORD = r"[^\W_]+(?:['’-][^\W_]+)*"
_SPOKEN = re.compile(r"[^\W\d_]+(?: [^\W\d_]+)*")
_DEFAULT_LEXICON = Path(__file__).with_name("speech_pronunciations.json")


@lru_cache(maxsize=4)
def _load_pronunciations(
    path: Path, stamp: int, language: str,
) -> tuple[re.Pattern[str], re.Pattern[str], dict[str, str]]:
    """Compile editable, exact spellings. A file edit changes the cache key."""
    entries = json.loads(path.read_text(encoding="utf-8-sig"))[language]
    if not isinstance(entries, dict):
        raise ValueError("Pronunciations must be a JSON object. / Las pronunciaciones deben ser un objeto JSON.")
    for spelling, spoken in entries.items():
        words = spelling.split(" ")
        if (not re.fullmatch(rf"{_WORD}(?: {_WORD})*", spelling)
                or (len(words) > 1 and not all(word[0].isupper() for word in words))
                or not isinstance(spoken, str) or not _SPOKEN.fullmatch(spoken)
                or spoken != spoken.lower() or any(word in entries for word in spoken.split())):
            raise ValueError(f"Invalid pronunciation / Pronunciación no válida: {spelling}")
    aliases = rf"|(?<![\w./\\@-])(?P<alias>{_alternatives(entries)}){_END}" if entries else ""
    tokens = re.compile(f"{_STRUCTURED_TOKENS}{aliases}{_OTHER_TOKENS}")
    return tokens, re.compile(rf"(?P<opaque>{_OPAQUE}){aliases}"), entries


def normalize_for_speech(text: str, *, language: str = "es-ES") -> str:
    """Expand recognized spans and preserve the original text around them."""
    locale = _canonical_language(language)
    path = Path(os.environ.get("CYRANO_SPEECH_PRONUNCIATIONS") or _DEFAULT_LEXICON)
    tokens, aliases, dictionary = _load_pronunciations(
        path, path.stat().st_mtime_ns, "es" if locale == "es-ES" else "en",
    )

    def rewrite(value: str) -> str:
        rewritten = tokens.sub(lambda match: _rewrite(match, locale, dictionary), value)
        return aliases.sub(lambda match: dictionary[match.group()] if match.lastgroup == "alias" else match.group(),
                           rewritten)

    spoken = rewrite(text)
    # Joined punctuation can hide a new token in the output. Preserve the input
    # when a second pass would reinterpret text at one of those boundaries.
    return spoken if spoken == text or rewrite(spoken) == spoken else text


def prepare_for_synthesis(text: str, *, language: str = "es-ES") -> str:
    """Expand remaining decimal digits before the small model sees the text."""
    locale = _canonical_language(language)
    spoken = normalize_for_speech(text, language=locale)

    def spell_figures(match: re.Match[str]) -> str:
        if match.lastgroup != "figures":
            return match.group()
        start, end = match.span()
        before = " " if start and spoken[start - 1].isalnum() else ""
        after = " " if end < len(spoken) and spoken[end].isalnum() else ""
        return before + digits(match.group(), locale == "es-ES") + after

    expanded = _RESIDUAL_DIGITS.sub(spell_figures, spoken)
    return normalize_for_speech(expanded, language=locale) if expanded != spoken else spoken


class SpeechNormalizeArguments(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    text: str = Field(max_length=20_000, description="Text to speak / Texto que se va a leer")
    language: str = Field(default="es-ES", description="es-ES, en, en-US or en-GB / es-ES, en, en-US o en-GB")

    _validate_language = field_validator("language")(_canonical_language)


class SpeechNormalizeResult(WireModel):
    version: Literal["cyrano.speech-normalize/v1"] = VERSION
    language: Language
    text: str
    changed: bool


def speech_normalize(args: SpeechNormalizeArguments) -> SpeechNormalizeResult:
    normalized = normalize_for_speech(args.text, language=args.language)
    return SpeechNormalizeResult(language=args.language, text=normalized, changed=normalized != args.text)
