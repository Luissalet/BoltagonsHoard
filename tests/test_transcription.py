import base64
from pathlib import Path

from fastapi.testclient import TestClient

from cyrano_hoard import VERSION, main

BASE_URL = "http://127.0.0.1:5253"


def test_upload_uses_family_transcription_and_cleans_temporary_audio(tmp_path, monkeypatch):
    seen = {}
    content = b"synthetic test fixture"

    def provider(path, **options):
        source = Path(path)
        seen.update(path=source, options=options)
        assert source.suffix == ".webm" and source.read_bytes() == content
        return {"ok": True, "text": "Texto sintético"}

    monkeypatch.setattr(main.fam_media, "transcribe", provider)
    client = TestClient(main.create_app(data_dir=tmp_path), base_url=BASE_URL)
    audio = {"mime_type": "audio/webm;codecs=opus", "data_base64": base64.b64encode(content).decode("ascii")}
    response = client.post("/api/dictation/understand", json={
        "version": VERSION, "audio": audio, "language": "es-ES", "vocabulary": ["María"],
        "context": {"contacts": [{"id": "m1", "name": "María"}, {"id": "c1", "name": "Celia"}]},
    })
    assert response.status_code == 200
    assert response.json()["raw_transcript"] == "Texto sintético"
    assert response.json()["timings_ms"]["transcription"] >= 0
    assert not seen["path"].exists()
    assert seen["options"]["language"] == "es"
    assert seen["options"]["initial_prompt"] == "María, Celia"
    assert seen["options"]["local_fallback"] is False


def test_invalid_audio_and_unavailable_provider_preserve_text(tmp_path):
    calls = []

    def unavailable(path, **options):
        calls.append(Path(path))
        return {"ok": False, "kind": "hub_down"}

    client = TestClient(main.create_app(data_dir=tmp_path, transcriber=unavailable), base_url=BASE_URL)
    endpoint = "/api/dictation/understand"
    bad = {"mime_type": "audio/wav", "data_base64": "%%%%"}
    assert client.post(endpoint, json={"version": VERSION, "audio": bad}).status_code == 422
    assert calls == []
    good = {"mime_type": "audio/wav", "data_base64": "UklGRg=="}
    failed = client.post(endpoint, json={"version": VERSION, "audio": good})
    assert failed.status_code == 503
    assert failed.json()["detail"]["code"] == "transcription_unavailable"
    assert len(calls) == 1 and not calls[0].exists()
    typed = client.post(endpoint, json={"version": VERSION, "text": "Hola"})
    assert typed.status_code == 200 and len(calls) == 1


def test_agent_audio_preserves_original_file(tmp_path):
    audio = tmp_path / "utterance.wav"
    audio.write_bytes(b"RIFF")

    def provider(path, **options):
        assert Path(path) == audio
        return {"ok": True, "text": "Simulado"}

    client = TestClient(main.create_app(data_dir=tmp_path, transcriber=provider), base_url=BASE_URL)
    token = (tmp_path / "mcp-token").read_text().strip()
    result = client.post("/api/agent/call", json={
        "name": "dictation_audio", "arguments": {"path": str(audio)},
    }, headers={"Authorization": f"Bearer {token}"})
    assert result.status_code == 200, result.json()
    assert result.json()["raw_transcript"] == "Simulado"
    assert audio.read_bytes() == b"RIFF"
