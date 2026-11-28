from __future__ import annotations

import pytest

from boltagon_hoard import VERSION, main

SCHEMA = {
    "type": "object",
    "properties": {
        "destination_contact_id": {"type": "string", "format": "contact", "enum": ["lucia", "javier"]},
        "amount_cents": {"type": "integer", "format": "amount_cents", "minimum": 1},
        "concept": {"type": "string"},
        "source_account_id": {"type": "string", "format": "account", "enum": ["daily"]},
    },
    "required": ["amount_cents", "concept", "source_account_id"],
}
CONTEXT = {
    "contacts": [{"id": "lucia", "name": "Lucía Ferrer"}, {"id": "javier", "name": "Javier Navarro"}],
    "accounts": [{"id": "daily", "name": "Cuenta diaria"}],
    "draft": {"amount_cents": 8000},
}


@pytest.mark.parametrize("text,dialogue,field,reason", [
    ("Sí", "confirm", "auto", "confirmation"),
    ("Sí, confirmo.", "confirm", "auto", "confirmation"),
    ("No", "confirm", "auto", "incomplete"),
    ("Cancela.", "slots", "auto", "cancel"),
    ("Sí", "open", "auto", "incomplete"),
    ("A Lucía Ferrer", "slots", "destination_contact_id", "known_name"),
    ("A Lucía", "slots", "destination_contact_id", "incomplete"),
    ("Desde la cuenta diaria", "slots", "source_account_id", "known_name"),
    ("Veinte euros", "slots", "amount_cents", "amount"),
    ("Treinta y", "slots", "amount_cents", "incomplete"),
    ("No, mejor", "slots", "concept", "incomplete"),
    ("No, mejor cincuenta", "slots", "concept", "amount"),
    ("Concepto compra de", "slots", "concept", "incomplete"),
    ("Haz una transferencia de cuarenta euros a Javier Navarro con el concepto cena, desde la cuenta diaria",
     "slots", "auto", "complete_order"),
    ("Haz una transferencia de cuarenta euros a Javier Navarro con el concepto cena, desde",
     "slots", "auto", "incomplete"),
])
def test_end_turn_uses_dialogue_and_the_validated_provisional_parse(client, monkeypatch, text, dialogue, field, reason):
    def forbidden(*_args, **_kwargs):
        pytest.fail("A provisional parse must stay local")

    monkeypatch.setattr(main, "rewrite_turn", forbidden)
    response = client.post("/api/dictation/end-turn", json={
        "text": text, "dialogue": dialogue, "schema": SCHEMA, "context": {**CONTEXT, "field": field},
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["reason"] == reason
    assert result["decision"] == ("long" if reason in {"incomplete", "confirmation"} else "short")
    assert result["silence_ms"] == {"incomplete": 1650, "confirmation": 1500}.get(reason, 650)
    if reason not in {"confirmation", "cancel"}:
        assert result["interpretation"]["raw_transcript"] == text
        assert result["interpretation"]["is_final"] is False
        assert result["interpretation"]["timings_ms"]["rewrite"] == 0
    else:
        assert result["interpretation"] is None


def test_known_name_with_a_longer_matching_name_waits(client):
    context = {**CONTEXT, "field": "destination_contact_id", "contacts": [
        {"id": "lucia", "name": "Lucía Ferrer"},
        {"id": "javier", "name": "Lucía Ferrer Soler"},
    ]}
    response = client.post("/api/dictation/end-turn", json={
        "text": "A Lucía Ferrer", "dialogue": "slots", "schema": SCHEMA, "context": context,
    })
    assert response.json()["decision"] == "long"


def test_end_turn_is_exposed_to_the_same_agent_catalogue(client, tmp_path):
    tool = next(row for row in client.get("/api/agent/tools").json()["tools"] if row["name"] == "dictation_end_turn")
    assert tool["annotations"]["readOnlyHint"] is True
    token = (tmp_path / "mcp-token").read_text().strip()
    response = client.post("/api/agent/call", headers={"Authorization": f"Bearer {token}"}, json={
        "name": tool["name"], "arguments": {"version": VERSION, "text": "Sí", "dialogue": "confirm"},
    })
    assert response.status_code == 200
    assert response.json() == {
        "decision": "long", "silence_ms": 1500, "reason": "confirmation", "interpretation": None,
    }
