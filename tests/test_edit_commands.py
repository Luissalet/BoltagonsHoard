"""Check Spanish edit proposals and their final drafts at the wire boundary."""

from base64 import b64encode
import json
from pathlib import Path

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
import pytest

from cyrano_hoard import VERSION
from cyrano_hoard.main import create_app

from conftest import BASE_URL


BANK = json.loads((Path(__file__).with_name("fixtures") / "edit_commands_es.json").read_text(encoding="utf-8"))
DOCS = Path(__file__).resolve().parents[1] / "docs"


@pytest.fixture(scope="module")
def response_schema():
    return Draft202012Validator(json.loads((DOCS / "dictation-v0.schema.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize("case", BANK, ids=lambda case: case["id"])
def test_spanish_edit_bank(client, response_schema, case):
    request = {key: value for key, value in case.items() if key not in {"id", "expected"}}
    response = client.post("/api/dictation/understand", json={"version": VERSION, **request})
    assert response.status_code == 200, response.text
    result = response.json()
    response_schema.validate(result)
    assert result["raw_transcript"] == case["text"]
    assert result["fields"] == {}
    assert result["ambiguous"] == []
    assert result["changed"] == []
    assert result["is_final"] is True
    expected = case["expected"]
    for key in ("text_clean", "edits", "warnings"):
        assert result[key] == expected[key]
    if "draft" in expected:
        draft = request["context"]["draft"]
        for edit in reversed(result["edits"]):
            draft = draft[:edit["start"]] + edit["text"] + draft[edit["end"]:]
        assert draft == expected["draft"]


def test_history_request_matches_the_published_schema(client):
    request = {
        "version": VERSION,
        "text": "Deshaz",
        "context": {
            "draft": "☔ Dos.",
            "edit_mode": "command",
            "edit_history": {"before": "☔ Uno.", "after": "☔ Dos.", "command": "Cambia Uno por Dos"},
            "consumer_metadata": {"document": "example"},
        },
        "is_final": False,
    }
    schema = json.loads((DOCS / "dictation-v0.request.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(request)
    result = client.post("/api/dictation/understand", json=request).json()
    assert result["is_final"] is False
    assert result["edits"] == [{"op": "replace", "start": 2, "end": 5, "text": "Uno"}]


def test_session_returns_proposal_without_changing_caller_draft(client):
    context = {"draft": "Primera. Segunda."}
    opened = client.post("/api/dictation/sessions", json={"version": VERSION, "context": context}).json()
    turn = f"/api/dictation/sessions/{opened['session_id']}/turn"
    request = {"version": VERSION, "text": "Borra la última frase"}
    preview = client.post(turn, json={**request, "revision": 0, "is_final": False}).json()
    assert preview["revision"] == 0
    assert preview["result"]["is_final"] is False
    accepted = client.post(turn, json={**request, "revision": 0}).json()
    assert accepted["revision"] == 1
    assert accepted["result"]["edits"] == preview["result"]["edits"]
    assert accepted["result"]["edits"] == [{"op": "replace", "start": 8, "end": 17, "text": ""}]

    # The client confirms the change and supplies the next draft and its history.
    undone = client.post(turn, json={
        "version": VERSION,
        "text": "Deshaz",
        "revision": 1,
        "context": {"draft": "Primera.", "edit_history": {"before": context["draft"], "after": "Primera."}},
    }).json()
    assert undone["revision"] == 2
    assert undone["result"]["edits"] == [{"op": "replace", "start": 8, "end": 8, "text": " Segunda."}]


def test_audio_uses_the_same_edit_rules_after_transcription(tmp_path):
    utterance = "Cambia «lunes» por «martes»"
    audio = b"synthetic audio"

    def transcribe(path, **_):
        assert Path(path).read_bytes() == audio
        return {"ok": True, "text": utterance}

    with TestClient(create_app(data_dir=tmp_path, transcriber=transcribe), base_url=BASE_URL) as audio_client:
        response = audio_client.post("/api/dictation/understand", json={
            "version": VERSION,
            "audio": {"mime_type": "audio/webm", "data_base64": b64encode(audio).decode("ascii")},
            "context": {"draft": "Se entrega el lunes.", "edit_mode": "command"},
        })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["raw_transcript"] == utterance
    assert result["text_clean"] == ""
    assert result["edits"] == [{"op": "replace", "start": 14, "end": 19, "text": "martes"}]
    assert result["timings_ms"]["transcription"] >= 0
