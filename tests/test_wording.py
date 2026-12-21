"""What is said of the things a page writes for the eye."""

import pytest

from boltagon_hoard.listening_text import script
from boltagon_hoard.rules.speech import prepare_for_reading, prepare_for_synthesis
from boltagon_hoard.rules.wording import FOREIGN, plain
from boltagon_hoard.speech_api import SpeechNormalizeArguments, speech_normalize

SPANISH = {
    "facturó 3,5 M€ en el 3T de 2026": "facturó tres coma cinco millones de euros en el tercer trimestre de dos mil veintiséis",
    "al 3,75 % y a 42,195 km": "al tres coma setenta y cinco por ciento y a cuarenta y dos coma ciento noventa y cinco kilómetros",
    "en el s. III a. C., con 4.000 habitantes": "en el siglo tres antes de Cristo, con cuatro mil habitantes",
    "D. Julián, dir. del museo, y la Dra. Sanz": "Don Julián, director del museo, y la Doctora Sanz",
    "EE. UU. pagó las obras, p. ej. la torre": "Estados Unidos pagó las obras, por ejemplo la torre",
    "22 kg de CO₂ y 40 µg/m³": "veintidós kilos de ce o dos y cuarenta microgramos por metro cúbico",
    "3 × 10⁸ m/s": "tres por diez elevado a ocho metros por segundo",
    "tardó 1 h 20 min y 2 h 4 min 35 s": "tardó una hora y veinte minutos y dos horas, cuatro minutos y treinta y cinco segundos",
    "ganó 3-1; en tenis, 6-4, 4-6 y 7-5": "ganó tres uno; en tenis, seis cuatro, cuatro seis y siete cinco",
    "ganó 3-1 en casa": "ganó tres a uno en casa",
    "de 7-9 años": "de siete a nueve años",
    "½ taza de aceite y 1/4 l de zumo": "media taza de aceite y un cuarto de litro de zumo",
    "los 1/4 de final": "los cuartos de final",
    "1 sobre y 450 plazas": "un sobre y cuatrocientas cincuenta plazas",
    "va 2.º, con 27 pts.": "va segundo, con veintisiete puntos.",
    "costaba 500 pts.": "costaba quinientas pesetas",
    "Python 3.11 y la versión v2.1.4": "Python tres punto once y la versión dos punto uno punto cuatro",
    "abre config.yaml o escribe a ana@ejemplo.org": "abre config punto yamel o escribe a ana arroba ejemplo punto org",
    "de 10:00 a 13:30, y cierra a las 16:00": "de diez a trece treinta, y cierra a las dieciséis horas",
    "la Ley 39/2015, art. 14.3": "la Ley treinta y nueve de dos mil quince, artículo catorce punto tres",
    "Expte. 2026/00412-B": "Expediente dos mil veintiséis, cero cero cuatro uno dos, be",
    "vive en la c/ Mayor, 3, 2.º dcha.": "vive en la calle Mayor, tres, segundo derecha.",
    "es buenísimo 😋 → 4,6 ★": "es buenísimo a cuatro coma seis estrellas",
    "1,08 $/€ y 0,142 €/kWh": "uno coma cero ocho dólares por euro y cero coma ciento cuarenta y dos euros por kilovatio hora",
    "La II Guerra Mundial y Alfonso XII": "La segunda Guerra Mundial y Alfonso doce",
    "la RTX 4090 y el BOE": "la erre te equis cuarenta noventa y el boe",
}
ENGLISH = {
    "a $3.2bn plant, the largest since the 1990s": "a three point two billion dollar plant, the largest since the nineteen nineties",
    "it cost $3.2bn in Q3 2027": "it cost three point two billion dollars in the third quarter of twenty twenty-seven",
    "built in 1887, on Jan. 3rd, 1888": "built in eighteen eighty-seven, on January third, eighteen eighty-eight",
    "2000 people came in 2009": "two thousand people came in two thousand nine",
    "St. Mary's, at 221 5th Ave., 10 min away": "Saint Mary's, at two hundred twenty-one fifth Avenue, ten minutes away",
    "during WWII, for 5 yrs": "during World War Two, for five years",
    "you're 6'2\" and it is 31 in. wide": "you're six foot two and it is thirty-one inches wide",
    "from 48 to 71 µg/dL, ~48%": "from forty-eight to seventy-one micrograms per decilitre, about forty-eight percent",
    "latency is <50 ms": "latency is less than fifty milliseconds",
    "Node.js v20+ and a README.md": "Node dot J S version twenty or later and a read me dot M D",
    "error 404 at 6 p.m.": "error four oh four at six P M.",
}


@pytest.mark.parametrize(("written", "said"), SPANISH.items())
def test_spanish_is_said_as_people_say_it(written, said):
    assert plain(prepare_for_reading(written)) == said


@pytest.mark.parametrize(("written", "said"), ENGLISH.items())
def test_english_is_said_as_people_say_it(written, said):
    assert plain(prepare_for_reading(written, language="en-US")) == said


def test_words_of_another_language_are_marked_and_ordinary_ones_are_not():
    said = prepare_for_reading("Ayer vi The Night Shift, un thriller, y me dio por leer y cooperar en la boulangerie.")
    english, french = FOREIGN["en"], FOREIGN["fr"]
    assert f"{english}The {english}Night {english}Shift, un {english}thriller" in said and f"{french}boulangerie" in said
    assert "leer y cooperar" in said


def test_what_is_already_said_does_not_change_and_the_literal_reading_stays():
    said = plain(prepare_for_reading("Cuesta 1.284,50 € y pesa 3,5 kg."))
    assert plain(prepare_for_reading(said)) == said
    assert prepare_for_synthesis("mide 42,195 km") == "mide cuarenta y dos coma uno nueve cinco kilómetros"
    assert prepare_for_reading("Hola [[pause:300ms]] Dr. [[Ruiz|ruis]]") == "Hola [[pause:300ms]] Dr. ruis"


WEB = """[Inicio](/) · [Cultura](/c) · [Alta](/alta)

# El molino

Por Ana Gil · 6 min de lectura

![El molino al amanecer](https://ejemplo.es/a.jpg)

*El molino. Foto: Archivo*

Abrió en 1890.[^1] El papel gana (López, 2019; Pérez et al., 2021), como se ve (Fig. 2) [12].

**Lee también:** [Diez faros](https://ejemplo.es/f)

> No se negocia.

Aceptamos cookies para mejorar tu experiencia.

[^1]: Según el padrón.

## Referencias

López, A. (2019). Leer.
"""


def test_only_the_text_is_read_and_the_rest_can_be_seen():
    made = script(WEB)
    assert [line.text for line in made.phrases] == [
        "El molino.", "Por Ana Gil", "Abrió en 1890.", "El papel gana, como se ve.", "No se negocia."]
    assert made.phrases[-1].say == "Cita: No se negocia."
    found = [(item.kind, item.before) for item in made.skipped]
    assert found == [("menu", 0), ("notice", 1), ("image", 2), ("caption", 2), ("citation", 2), ("citation", 2), ("citation", 2),
                     ("related", 4), ("notice", 5), ("note", 5), ("references", 5)]
    assert "López, A. (2019)" in made.skipped[-1].text and made.skipped[0].wire()["label"]["es"] == "Menú o botones"
    everything = " ".join(line.text for line in script(WEB, everything=True).phrases)
    assert "Según el padrón" in everything and "Lee también" in everything


def test_a_table_is_told_and_a_long_one_is_described():
    made = script("| Medio | Duración | Precio |\n|---|---:|---:|\n| Avión | 1 h | 85 € |\n| Tren | 9 h | 62 € |")
    assert [line.spoken for line in made.phrases] == [
        "Una tabla con 2 filas: Duración y Precio.", "Avión: duración, 1 h; precio, 85 €.", "Tren: duración, 9 h; precio, 62 €."]
    rows = "\n".join(f"| Pueblo {n} | {n * 100} |" for n in range(1, 21))
    long = script(f"| Pueblo | Habitantes |\n|---|---|\n{rows}\n\nY nada más.")
    said = [line.spoken for line in long.phrases]
    assert said[0] == "Una tabla con 20 filas: Pueblo, Habitantes." and len(said) == 6
    assert said[4] == "En Habitantes, el valor más alto es 2000, de Pueblo 20, y el más bajo, 100, de Pueblo 1."
    assert "Pueblo 12 | 1200" in long.skipped[0].text


def test_code_is_announced_pages_are_joined_and_an_interview_says_who_speaks():
    code = script("Escribe esto:\n\n```python\nprint(1)\nprint(2)\n```\n\nY ya.")
    assert [line.spoken for line in code.phrases] == ["Escribe esto:", "Aquí hay un código en Python, de 2 líneas.", "Y ya."]
    pages = script("Plan de aguas\n\n1\n\nEl centro concentra la ciu-\ndad entera y la\n\nPlan de aguas\n\n2\n\nzona norte.\n\nPlan de aguas\n\n3\n\nFin.")
    assert [line.text for line in pages.phrases] == ["Plan de aguas", "El centro concentra la ciudad entera y la zona norte.", "Fin."]
    talk = script("P. ¿Duerme bien?\n\nR. Siete horas, casi siempre.")
    assert [line.spoken for line in talk.phrases] == ["Pregunta. ¿Duerme bien?", "Respuesta. Siete horas, casi siempre."]


def test_the_speech_tool_prepares_a_page_for_listening():
    made = speech_normalize(SpeechNormalizeArguments(text=WEB, style="listen"))
    assert made.text.startswith("El molino.\n\nPor Ana Gil\n\nAbrió en mil ochocientos noventa. El papel gana") and len(made.skipped) == 11
    assert not hasattr(speech_normalize(SpeechNormalizeArguments(text="Son 3,5 kg")), "skipped")
