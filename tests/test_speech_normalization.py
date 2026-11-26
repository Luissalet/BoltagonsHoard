
"""Data-driven speech cases, inverse rules and the agent wire contract."""

import json
import os
from datetime import date
from pathlib import Path

import pytest

from cyrano_hoard.rules.identifiers import date_value, iban_candidate, valid_iban
from cyrano_hoard.rules.quantities import cents_value, number_value
from cyrano_hoard.rules.speech import VERSION, normalize_for_speech

_CASES = json.loads(Path(__file__).with_name("speech_normalization_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("language,text,expected", _CASES, ids=[f"speech-{i:03}" for i in range(1, len(_CASES) + 1)])
def test_written_speech_bank(language, text, expected):
    assert normalize_for_speech(text, language=language) == expected
    assert normalize_for_speech(expected, language=language) == expected


@pytest.mark.parametrize("text", ["1.234,56 €", "-0,01 EUR", "21 EUR", "1,01 €", "0 €", "-15 €"])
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
])
def test_iban_round_trip(text, expected):
    actual = iban_candidate(normalize_for_speech(text))
    assert actual == expected
    assert valid_iban(actual)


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
