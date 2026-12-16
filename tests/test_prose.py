"""Free dictation with full cleanup: stumbles out, spoken corrections and layout applied, meaning untouched."""

import pytest

from boltagon_hoard import VERSION

DRAFT = "Compra pan y leche. Llama a Marta el martes."


def turn(client, text, language="es-ES", **context):
    response = client.post("/api/dictation/understand", json={
        "version": VERSION, "text": text, "language": language, "context": {"cleanup": "full", **context}})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("said, kept", [
    ("Eh, quiero, quiero revisar los, los movimientos, no, perdón, las facturas.", "Quiero revisar las facturas."),
    ("Bueno, pues, mañana voy a, voy a llamar a mi hermana.", "Mañana voy a llamar a mi hermana."),
    ("Quedamos a las cinco, digo, a las seis en la puerta.", "Quedamos a las seis en la puerta."),
    ("Necesito la, eh, factura de marzo.", "Necesito la factura de marzo."),
    ("Nos vemos el lunes. Perdón, el martes.", "Nos vemos el martes."),
    ("Es muy, muy importante y no, no quiero que se pierda.", "Es muy, muy importante y no, no quiero que se pierda."),
    ("Le pedí perdón, y me fui.", "Le pedí perdón, y me fui."),
    ("El número es dos dos cuatro.", "El número es dos dos cuatro."),
    ("Esto es una prueba. Punto y aparte. Otra cosa.", "Esto es una prueba.\n\nOtra cosa."),
    ("Lista de la compra: nueva viñeta pan, nueva viñeta leche.", "Lista de la compra:\n- Pan\n- Leche."),
    ("El informe, abre paréntesis, versión dos, cierra paréntesis, está listo.", "El informe (versión dos), está listo."),
    ("La expresión nueva línea tiene dos palabras.", "La expresión nueva línea tiene dos palabras."),
    ("Me dijo «eh, los los perros» y se rio.", "Me dijo «eh, los los perros» y se rio."),
    ("El proyecto, o sea, la parte nueva, va bien.", "El proyecto, la parte nueva, va bien."),
])
def test_spanish_notes(client, said, kept):
    result = turn(client, said)
    assert result["text_clean"] == kept and result["raw_transcript"] == said and not result["edits"]


@pytest.mark.parametrize("said, kept", [
    ("Um, I want to, I want to review the, uh, invoices.", "I want to review the invoices."),
    ("Let's meet on Monday, sorry, Tuesday at noon.", "Let's meet on Tuesday at noon."),
    ("He had had enough. New paragraph. The end.", "He had had enough.\n\nThe end."),
    ("So, you know, it works.", "It works."),
])
def test_english_notes(client, said, kept):
    assert turn(client, said, "en")["text_clean"] == kept


def test_default_cleanup_is_unchanged(client):
    response = client.post("/api/dictation/understand", json={"version": VERSION, "text": "Quiero, quiero revisar los, los datos."})
    assert response.json()["text_clean"] == "Quiero, quiero revisar los, los datos."


@pytest.mark.parametrize("said, after", [
    ("Cambia Marta por Ana.", "Compra pan y leche. Llama a Ana el martes."),
    ("Borra la última frase.", "Compra pan y leche."),
    ("Borra eso.", "Compra pan y leche."),
    ("Pon Marta en mayúsculas.", "Compra pan y leche. Llama a MARTA el martes."),
])
def test_orders_change_the_draft(client, said, after):
    result = turn(client, said, draft=DRAFT, edit_history={"before": "Compra pan y leche.", "after": DRAFT})
    draft = DRAFT
    for edit in reversed(result["edits"]):
        draft = draft[:edit["start"]] + edit["text"] + draft[edit["end"]:]
    assert draft.strip() == after and result["text_clean"] == ""


def test_an_order_about_absent_text_is_dictation(client):
    result = turn(client, "Cambia el aceite por uno nuevo.", draft=DRAFT)
    assert result["text_clean"] == "Cambia el aceite por uno nuevo." and not result["edits"]
    assert turn(client, "Borra la última frase.", draft=DRAFT, edit_mode="dictation")["text_clean"] == "Borra la última frase."
