from fastapi.testclient import TestClient

from boltagon_hoard import VERSION, main
from boltagon_hoard.contract import RulesResult
from boltagon_hoard.sessions import SessionStore


def test_incremental_fields_revisions_manual_override_and_undo(client, monkeypatch):
    outputs = {
        "veinte": {"amount_cents": 2000},
        "no, cuarenta": {"amount_cents": 4000},
        "no, cincuenta": {"amount_cents": 5000},
        "alquiler": {"concept": "Alquiler"},
    }
    monkeypatch.setattr(main, "_rules", lambda text, _: RulesResult(text=text, fields=outputs[text]))
    opened = client.post("/api/dictation/sessions", json={
        "version": VERSION,
        "schema": {"type": "object", "properties": {
            "amount_cents": {"type": "integer", "minimum": 1},
            "concept": {"type": "string"},
        }, "required": ["amount_cents", "concept"]},
    })
    assert opened.status_code == 201
    url = "/api/dictation/sessions/" + opened.json()["session_id"]

    def turn(text, **options):
        return client.post(url + "/turn", json={"version": VERSION, "text": text, **options})

    first = turn("veinte", revision=0).json()
    assert first["result"]["missing"] == ["concept"]
    assert first["result"]["changed"] == ["amount_cents"]
    assert first["revision"] == 1
    preview = turn("no, cuarenta", revision=1, is_final=False).json()
    assert preview["result"]["fields"]["amount_cents"]["value"] == 4000
    assert not preview["result"]["is_final"]
    assert preview["undo_token"] is None
    saved = client.get(url).json()
    assert saved["result"]["fields"]["amount_cents"]["value"] == 2000
    assert saved["revision"] == 1
    corrected = turn("no, cuarenta", revision=1).json()
    assert corrected["result"]["fields"]["amount_cents"]["value"] == 4000
    assert corrected["revision"] == 2
    assert turn("no, cincuenta", revision=1).status_code == 409

    fixed = client.patch(url + "/fields", json={"fields": {"amount_cents": 3000}, "revision": 2}).json()
    assert fixed["result"]["fields"]["amount_cents"]["quote"] is None
    assert client.patch(url + "/fields", json={"fields": {"amount_cents": -1}}).status_code == 422
    ignored = turn("no, cincuenta", revision=3).json()
    assert ignored["result"]["fields"]["amount_cents"]["value"] == 3000
    assert ignored["result"]["changed"] == []

    completed = turn("alquiler", revision=4).json()
    assert completed["result"]["missing"] == []
    assert completed["result"]["fields"]["concept"]["quote"] == "alquiler"
    assert completed["result"]["fields"]["amount_cents"]["value"] == 3000
    undone = client.post(url + "/undo", json={"undo_token": completed["undo_token"]}).json()
    assert undone["result"]["missing"] == ["concept"]
    assert client.post(url + "/undo", json={"undo_token": completed["undo_token"]}).status_code == 409

    cancelled = client.delete(url).json()
    assert cancelled["state"] == "cancelled" and cancelled["result"] is None
    assert turn("alquiler").status_code == 409
    restored = client.post(url + "/undo", json={"undo_token": cancelled["undo_token"]}).json()
    assert restored["state"] == "active"
    assert restored["result"]["fields"]["amount_cents"]["value"] == 3000


def test_session_expiration_and_creation_undo(tmp_path):
    now = [1.0]
    store = SessionStore(ttl_s=5, clock=lambda: now[0])
    client = TestClient(main.create_app(data_dir=tmp_path, sessions=store), base_url="http://127.0.0.1:5253")
    expired = client.post("/api/dictation/sessions", json={}).json()
    expired_url = "/api/dictation/sessions/" + expired["session_id"]
    now[0] += 5
    assert client.get(expired_url).status_code == 404

    opened = client.post("/api/dictation/sessions", json={}).json()
    url = "/api/dictation/sessions/" + opened["session_id"]
    undone = client.post(url + "/undo", json={"undo_token": opened["undo_token"]}).json()
    assert undone["state"] == "removed"
    assert client.get(url).status_code == 404



def test_ambiguity_clears_a_spoken_field_and_preserves_a_manual_choice(client, monkeypatch):
    def rules(text, _):
        if text == "Marta":
            return RulesResult(text=text, fields={"contact": "marta"})
        return RulesResult(text=text, ambiguities={"contact": ["maria1", "maria2"]})

    monkeypatch.setattr(main, "_rules", rules)
    opened = client.post("/api/dictation/sessions", json={
        "schema": {"type": "object", "properties": {
            "contact": {"type": "string", "enum": ["marta", "maria1", "maria2"]},
        }, "required": ["contact"]},
    }).json()
    url = "/api/dictation/sessions/" + opened["session_id"]

    def turn(text):
        return client.post(url + "/turn", json={"version": VERSION, "text": text}).json()["result"]

    assert turn("Marta")["fields"]["contact"]["value"] == "marta"
    ambiguous = turn("María")
    assert ambiguous["fields"] == {}
    assert ambiguous["missing"] == ["contact"] and ambiguous["changed"] == ["contact"]
    assert ambiguous["ambiguous"] == [{"field": "contact", "candidates": ["maria1", "maria2"]}]
    client.patch(url + "/fields", json={"fields": {"contact": "maria1"}})
    fixed = turn("María")
    assert fixed["fields"]["contact"]["value"] == "maria1"
    assert not fixed["ambiguous"] and not fixed["changed"]



def test_a_pending_audio_turn_cannot_overwrite_a_newer_manual_value(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started, release = Event(), Event()

    def provider(path, **options):
        started.set()
        assert release.wait(8), "test did not release the recorder"
        return {"ok": True, "text": "hola"}

    client = TestClient(main.create_app(data_dir=tmp_path, transcriber=provider), base_url="http://127.0.0.1:5253")
    opened = client.post("/api/dictation/sessions", json={"schema": {"type": "object", "properties": {
        "amount": {"type": "number"},
    }}}).json()
    url = "/api/dictation/sessions/" + opened["session_id"]
    audio = {"mime_type": "audio/wav", "data_base64": "UklGRg=="}
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(client.post, url + "/turn", json={"version": VERSION, "audio": audio})
        try:
            assert started.wait(8)
            fixed = client.patch(url + "/fields", json={"fields": {"amount": 22}})
            assert fixed.json()["revision"] == 1
        finally:
            release.set()
        response = pending.result(timeout=8)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "session_changed"
    result = client.get(url).json()
    assert result["revision"] == 1 and result["result"]["fields"]["amount"]["value"] == 22


def test_nonfinite_numbers_cannot_enter_session_state(client):
    opened = client.post("/api/dictation/sessions", json={"schema": {
        "type": "object", "properties": {"amount": {"type": "number"}},
    }}).json()
    url = "/api/dictation/sessions/" + opened["session_id"]
    invalid = client.patch(url + "/fields", content='{"fields":{"amount":NaN}}',
                           headers={"Content-Type": "application/json"})
    assert invalid.status_code == 422
    assert client.get(url).json()["revision"] == 0
