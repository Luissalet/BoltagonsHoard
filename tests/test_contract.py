import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from jsonschema import Draft202012Validator

from boltagon_hoard import VERSION
from boltagon_hoard import main

SCHEMAS = Path(__file__).resolve().parents[1] / "docs"


def check_schema(name, value):
    draft = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(draft)
    Draft202012Validator(draft).validate(value)


def test_health_and_text_contract(client):
    request = {
        "version": VERSION, "text": "Hola",
        "schema": {"type": "object", "properties": {"concept": {"type": "string"}}, "required": ["concept"]},
    }
    health = client.get("/api/health").json()
    assert health["id"] == "boltagon"
    assert health["service"] == "cyrano-hoard"
    assert health["name"] == "Boltagon's Hoard"
    response = client.post("/api/dictation/understand", json=request)
    assert response.status_code == 200
    result = response.json()
    check_schema("dictation-v0.request.schema.json", request)
    check_schema("dictation-v0.schema.json", result)
    assert result["raw_transcript"] == "Hola"
    assert result["text_clean"].startswith("Hola")
    assert result["timings_ms"]["transcription"] is None
    assert result["timings_ms"]["rewrite"] == 0
    assert result["transcription_trace"] is None
    assert response.headers["Server-Timing"].startswith("boltagon;dur=")


def test_legacy_browser_module_serves_canonical_module(client, caplog):
    canonical = client.get("/boltagon-client.js")
    legacy = client.get("/cyrano-client.js")
    assert canonical.status_code == legacy.status_code == 200
    assert legacy.content == canonical.content
    assert legacy.headers["content-type"].startswith("text/javascript")
    assert "/cyrano-client.js is deprecated" in caplog.text


def test_legacy_environment_keys_yield_to_canonical_settings(tmp_path, monkeypatch, caplog):
    legacy, canonical = tmp_path / "legacy", tmp_path / "canonical"
    monkeypatch.delenv("BOLTAGON_DATA_DIR", raising=False)
    monkeypatch.setenv("CYRANO_DATA_DIR", str(legacy))
    main.create_app()
    assert (legacy / "mcp-token").is_file()
    assert "CYRANO_DATA_DIR is deprecated" in caplog.text
    monkeypatch.setenv("BOLTAGON_DATA_DIR", str(canonical))
    caplog.clear()
    main.create_app()
    assert (canonical / "mcp-token").is_file()
    assert "CYRANO_DATA_DIR" not in caplog.text


@pytest.mark.parametrize("token_setting", [None, "BOLTAGON_TOKEN_FILE", "CYRANO_TOKEN_FILE"])
def test_server_and_bridge_share_the_external_token(tmp_path, monkeypatch, token_setting):
    from fastapi.testclient import TestClient
    from boltagon_hoard import mcp

    folder = tmp_path / "external-data"
    monkeypatch.setenv("BOLTAGON_DATA_DIR", str(folder))
    monkeypatch.delenv("BOLTAGON_TOKEN", raising=False)
    monkeypatch.delenv("CYRANO_TOKEN", raising=False)
    expected = folder / "mcp-token"
    if token_setting:
        expected = tmp_path / "external-token"
        monkeypatch.setenv(token_setting, str(expected))

    with TestClient(main.create_app(), base_url="http://127.0.0.1:5253") as server:
        assert expected.is_file()
        if token_setting:
            assert not (folder / "mcp-token").exists()

        def call(bridge):
            response = server.post(
                "/api/agent/call", json={"name": "dictation_understand", "arguments": {"text": "hola"}},
                headers={"Authorization": "Bearer " + bridge.token()},
            )
            assert response.status_code == 200
            assert response.json()["raw_transcript"] == "hola"

        monkeypatch.setattr(mcp._DisplayNameBridge, "run_bridge", call)
        with patch.dict(os.environ):
            assert mcp.main() == 0


@pytest.mark.parametrize("invalid", [
    {"version": "unknown", "text": "hola"},
    {"version": VERSION, "text": "hola", "audio": None},
    {"version": VERSION, "text": None},
    {"version": VERSION, "text": "   "},
    {"version": VERSION, "text": "hola", "schema": {"type": "object", "required": [10]}},
    {"version": VERSION, "text": "hola", "vocabulary": ["  "]},
    {"version": VERSION, "text": "hola", "audio": {"mime_type": "audio/wav", "data_base64": "eA=="}},
])
def test_invalid_input(client, invalid):
    response = client.post("/api/dictation/understand", json=invalid)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_arguments"
    assert all("input" not in issue for issue in response.json()["detail"]["issues"])


def test_only_declared_valid_fields_and_literal_evidence_survive(client, monkeypatch):
    output = main.RulesResult(
        text="A María, por 20 euros.",
        fields={"amount_cents": 2000, "extra": "x", "date": "2026-02-30",
                "iban": "ES0021000418450200051332", "concept": "invented"},
        evidence={"amount_cents": "veinte euros", "concept": "invented"},
        ambiguities={"contact": ["x", "m1", "m2", "m1"], "single": ["alt"]},
        field_confidence={"amount_cents": 0.8},
    )
    monkeypatch.setattr(main, "_rules", lambda *_: output)
    raw = "a María por veinte euros"
    response = client.post("/api/dictation/understand", json={
        "version": VERSION, "text": raw,
        "schema": {"type": "object", "properties": {
            "amount_cents": {"type": "integer", "minimum": 1},
            "date": {"type": "string", "format": "date"},
            "iban": {"type": "string", "format": "iban"},
            "contact": {"type": "string", "enum": ["m1", "m2"]},
            "single": {"type": "string", "enum": ["alt"]},
            "concept": {"type": "string"},
        }, "required": ["contact", "amount_cents", "date", "iban", "concept"]},
    })
    assert response.status_code == 200
    result = response.json()
    check_schema("dictation-v0.schema.json", result)
    assert result["raw_transcript"] == raw
    assert result["fields"] == {"amount_cents": {
        "value": 2000, "quote": "veinte euros", "validation": "valid", "confidence": 0.8,
    }}
    assert result["ambiguous"] == [
        {"field": "contact", "candidates": ["m1", "m2"]},
        {"field": "single", "candidates": ["alt"]},
    ]
    assert result["missing"] == ["contact", "date", "iban", "concept"]
    assert result["changed"] == ["amount_cents"]


def test_schema_refs_resolve_locally_without_network(client, monkeypatch):
    monkeypatch.setattr(main, "_rules", lambda text, _: main.RulesResult(text=text, fields={"amount": 5}))
    schema = {"type": "object", "$defs": {"value": {"type": "integer"}},
              "properties": {"amount": {"$ref": "#/$defs/value"}}}
    response = client.post("/api/dictation/understand", json={"version": VERSION, "text": "cinco", "schema": schema})
    assert response.json()["fields"]["amount"]["value"] == 5
    schema["properties"]["amount"]["$ref"] = "http://127.0.0.1:1/example"
    response = client.post("/api/dictation/understand", json={"version": VERSION, "text": "cinco", "schema": schema})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_schema"


def test_agent_read_tools_require_the_family_token(tmp_path):
    from fastapi.testclient import TestClient

    interop = TestClient(main.create_app(data_dir=tmp_path), base_url="http://127.0.0.1:5253")
    catalog = {tool["name"]: tool for tool in interop.get("/api/agent/tools").json()["tools"]}
    assert catalog["dictation_understand"]["annotations"]["readOnlyHint"]
    assert not catalog["dictation_session_fix"]["annotations"]["readOnlyHint"]
    call = {"name": "dictation_understand", "arguments": {"text": "Hola"}}
    assert interop.post("/api/agent/call", json=call).status_code == 401
    token = (tmp_path / "mcp-token").read_text().strip()
    result = interop.post("/api/agent/call", json=call, headers={"Authorization": f"Bearer {token}"})
    assert result.json()["version"] == VERSION
    assert result.json()["raw_transcript"] == "Hola"


def test_startup_exercises_free_and_structured_dictation_without_a_model(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    calls = []
    rules = main._rules

    def record(text, options):
        result = rules(text, options)
        calls.append(("field_schema" in options.model_fields_set, result.fields))
        return result

    def reject_rewrite(*_args, **_kwargs):
        pytest.fail("Startup and structured requests must skip the rewrite path")

    monkeypatch.setattr(main, "_rules", record)
    monkeypatch.setattr(main, "rewrite_turn", reject_rewrite)
    with TestClient(main.create_app(59452, data_dir=tmp_path), base_url="http://127.0.0.1:59452") as client:
        assert calls == [(False, {}), (True, {
            "amount_cents": 2000, "concept": "prueba",
            "destination_contact_id": "ana", "source_account_id": "diaria",
        })]
        schema = {"type": "object", "properties": {"amount_cents": {"type": "integer"}}}
        for _ in range(2):
            response = client.post("/api/dictation/understand", json={
                "version": VERSION, "text": "Veinte euros", "schema": schema,
            })
            assert response.json()["fields"]["amount_cents"]["value"] == 2000
            assert response.json()["timings_ms"]["rewrite"] == 0
        assert len(calls) == 4
