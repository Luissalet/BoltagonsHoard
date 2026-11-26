import json
from pathlib import Path

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from cyrano_hoard import VERSION
from cyrano_hoard.main import create_app

SCHEMAS = Path(__file__).resolve().parents[1] / "docs"


def test_health_and_text_contract():
    client = TestClient(create_app())
    request = {
        "version": VERSION, "text": "Hola",
        "schema": {"type": "object", "properties": {"concept": {"type": "string"}}, "required": ["concept"]},
    }
    assert client.get("/api/health").json()["service"] == "cyrano-hoard"
    response = client.post("/api/dictation/understand", json=request)
    assert response.status_code == 200
    result = response.json()
    for name, value in (("dictation-v0.request.schema.json", request), ("dictation-v0.schema.json", result)):
        Draft202012Validator(json.loads((SCHEMAS / name).read_text(encoding="utf-8"))).validate(value)
    assert result["text"].startswith("Hola")
    assert result["missing"] == ["concept"]
    assert result["timings_ms"]["transcription"] is None


def test_wrong_version_and_both_inputs_fail():
    client = TestClient(create_app())
    for request in (
        {"version": "unknown", "text": "hola"},
        {"version": VERSION, "text": "hola", "audio": {"mime_type": "audio/wav", "data_base64": "eA=="}},
    ):
        assert client.post("/api/dictation/understand", json=request).status_code == 422
