
"""Data-driven speech cases, inverse rules and the agent wire contract."""

import json
import os
from datetime import date
from pathlib import Path

import pytest

from boltagon_hoard import VERSION as DICTATION_VERSION
from boltagon_hoard.rules.identifiers import date_value, iban_candidate, starts_iban, valid_iban
from boltagon_hoard.rules.quantities import cents_value, number_value
from boltagon_hoard.rules.speech import VERSION, normalize_for_speech, prepare_for_synthesis

_CASES = json.loads(Path(__file__).with_name("speech_normalization_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("language,text,expected", _CASES, ids=[f"speech-{i:03}" for i in range(1, len(_CASES) + 1)])
def test_written_speech_bank(language, text, expected):
    assert normalize_for_speech(text, language=language) == expected
    assert normalize_for_speech(expected, language=language) == expected
    prepared = prepare_for_synthesis(text, language=language)
    assert prepare_for_synthesis(prepared, language=language) == prepared


@pytest.mark.parametrize("text", [
    "1.234,56 €", "-0,01 EUR", "21 EUR", "1,01 €", "0 €", "-15 €",
    "1.000.000 €", "-2.000.000,01 EUR", "+21.000.000 €", "1.000.000.000 €",
])
def test_euros_round_trip(text):
    assert cents_value(normalize_for_speech(text)) == cents_value(text) is not None


@pytest.mark.parametrize("text", ["16", "26", "15,05", "0,0060", "201", "2.000.001", "-12,5", "1.234,56"])
def test_numbers_round_trip(text):
    assert number_value(normalize_for_speech(text)) == number_value(text) is not None


@pytest.mark.parametrize("text", ["26/11/2026", "2026-11-26", "29-feb"])
def test_dates_round_trip(text):
    reference = date(2024, 1, 1)
    expected = "2024-02-29" if text == "29-feb" else "2026-11-26"
    assert date_value(normalize_for_speech(text), reference) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("ES91 2100 0418 4502 0005 1332", "ES9121000418450200051332"),
    ("NL91 ABNA 0417 1643 00", "NL91ABNA0417164300"),
    ("GB82 WEST 1234 5698 7654 32", "GB82WEST12345698765432"),
    ("GB82WEST12345698765432", "GB82WEST12345698765432"),
    ("GB82-WEST-1234-5698-7654-32", "GB82WEST12345698765432"),
])
def test_iban_round_trip(text, expected):
    spoken = normalize_for_speech(text)
    assert starts_iban(spoken)
    assert iban_candidate(text) == expected
    actual = iban_candidate(spoken)
    assert actual == expected
    assert valid_iban(actual)


@pytest.mark.parametrize(
    "text", ["uno de euros", "millon de euros", "dos millones uno de euros", "un millón de céntimos"],
)
def test_de_does_not_broaden_other_euro_and_cent_phrases(text):
    assert cents_value(text) is None


def test_spoken_million_and_spelled_iban_use_normal_dictation_route(client):
    amount = normalize_for_speech("1.000.000,01 €")
    iban = normalize_for_speech("GB82 WEST 1234 5698 7654 32")
    response = client.post("/api/dictation/understand", json={
        "version": DICTATION_VERSION,
        "text": f"Importe {amount}, al IBAN {iban}",
        "schema": {"type": "object", "properties": {
            "amount_cents": {"type": "integer"},
            "destination_iban": {"type": "string"},
        }},
    })
    assert response.status_code == 200
    fields = response.json()["fields"]
    assert fields["amount_cents"]["value"] == 100000001
    assert fields["destination_iban"]["value"] == "GB82WEST12345698765432"


@pytest.mark.parametrize(("language", "text", "expected"), [
    ("es-ES", "La cita es a las 00:00h.", "La cita es a las cero en punto."),
    ("es-ES", "El total is USD 1,234.56 mañana.",
     "El total is mil doscientos treinta y cuatro dólares con cincuenta y seis centavos mañana."),
    ("es-ES", "ID XG123 y código v1.2.", "ID XG uno dos tres y código v uno.dos."),
    ("es-ES", "Pulsa 1️⃣ o #️⃣; código X12️⃣.", "Pulsa 1️⃣ o #️⃣; código X uno 2️⃣."),
    ("en", "Review X9. A 25:45h token.", "Review X nine. A two five:four five h token."),
    ("en", "ID A١٢. Emoji 2️⃣.", "ID A one two. Emoji 2️⃣."),
])
def test_model_preparation_spells_unparsed_figures_without_breaking_emoji(language, text, expected):
    prepared = prepare_for_synthesis(text, language=language)
    assert prepared == expected
    assert prepare_for_synthesis(prepared, language=language) == prepared


def test_editable_pronunciations_override_known_acronyms_and_model_prefix(tmp_path, monkeypatch):
    path = tmp_path / "pronunciations.json"
    path.write_text(json.dumps({"es": {
        "GPU": "ge pe ú", "Dánae": "dána e", "GPU Cluster": "ge pe ú clúster",
        "RTX": "erre té equis", "PDF": "pe de éfe",
    }, "en": {}}), encoding="utf-8")
    monkeypatch.setenv("CYRANO_SPEECH_PRONUNCIATIONS", str(path))
    text = "GPU, GPU Cluster, P.D.F. y Dánae usan RTX 5060. https://example.invalid/GPU"
    spoken = "ge pe ú, ge pe ú clúster, pe de éfe. y dána e usan erre té equis cincuenta sesenta. https://example.invalid/GPU"
    assert normalize_for_speech(text) == spoken
    assert normalize_for_speech(spoken) == spoken


def test_editable_pronunciations_keep_protected_spans_and_existing_words(tmp_path, monkeypatch):
    path = tmp_path / "pronunciations.json"
    monkeypatch.setenv("CYRANO_SPEECH_PRONUNCIATIONS", str(path))
    path.write_text(json.dumps({"es": {"North Star": "norz estar"}, "en": {"North Star": "north starr"}}),
                    encoding="utf-8")
    text = "North Star, north star, https://example.invalid/North/Star. 1 €"
    spoken = "norz estar, north star, https://example.invalid/North/Star. un euro"
    assert normalize_for_speech(text) == spoken
    assert normalize_for_speech(spoken) == spoken
    assert normalize_for_speech("North Star", language="en") == "north starr"
    original_stamp = path.stat().st_mtime_ns
    path.write_text('{"es":{"North Star":"norz estár"},"en":{}}', encoding="utf-8")
    os.utime(path, ns=(original_stamp + 1_000_000_000, original_stamp + 1_000_000_000))
    assert normalize_for_speech("North Star") == "norz estár"


@pytest.mark.parametrize("entries", [{"north": "north"}, {"a": "b", "b": "a"}, {"North": ""}, {"Name": "2"}])
def test_invalid_pronunciation_cannot_delete_words_or_form_chains(entries, tmp_path, monkeypatch):
    path = tmp_path / "pronunciations.json"
    path.write_text(json.dumps({"es": entries, "en": {}}), encoding="utf-8")
    monkeypatch.setenv("CYRANO_SPEECH_PRONUNCIATIONS", str(path))
    with pytest.raises(ValueError, match="Pronunciación no válida"):
        normalize_for_speech("Some text.")


def test_read_only_speech_tool_on_normal_agent_router(client, tmp_path):
    catalog = {tool["name"]: tool for tool in client.get("/api/agent/tools").json()["tools"]}
    assert catalog["speech_normalize"]["annotations"]["readOnlyHint"] is True
    token = (tmp_path / "mcp-token").read_text().strip()
    headers = {"Authorization": f"Bearer {token}"}
    call = {"name": "speech_normalize", "arguments": {"version": VERSION, "language": "ES", "text": "-1,01 €"}}
    assert client.post("/api/agent/call", json=call).status_code == 401
    response = client.post("/api/agent/call", json=call, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"version": VERSION, "language": "es-ES", "text": "menos un euro con un céntimo",
                               "changed": True}
    call["arguments"]["text"] = response.json()["text"]
    assert client.post("/api/agent/call", json=call, headers=headers).json()["changed"] is False


@pytest.mark.parametrize("invalid", [
    {"version": "cyrano.speech-normalize/v2"},
    {"language": "fr-FR"},
    {"extra": "value"},
    {"text": "a" * 20_001},
])
def test_agent_tool_validates_the_versioned_arguments(client, tmp_path, invalid):
    token = (tmp_path / "mcp-token").read_text().strip()
    call = {"name": "speech_normalize", "arguments": {"text": "12 €", **invalid}}
    response = client.post("/api/agent/call", json=call, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_arguments"
