import base64
import io
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import VERSION, main
from boltagon_hoard.resident_stt import ResidentSpeech, ResidentUnavailable

BASE_URL = "http://127.0.0.1:5253"


def test_upload_uses_family_transcription_and_cleans_temporary_audio(tmp_path):
    seen = {}
    content = b"synthetic test fixture"

    def provider(path, **options):
        source = Path(path)
        seen.update(path=source, options=options)
        assert source.suffix == ".webm" and source.read_bytes() == content
        return {"ok": True, "text": "Texto sintético"}

    client = TestClient(main.create_app(data_dir=tmp_path, transcriber=provider), base_url=BASE_URL)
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


def test_family_word_times_preserve_silence_and_ignore_invalid_metadata(tmp_path):
    def provider(path, **options):
        assert options["word_timestamps"] is True
        return {"ok": True, "text": "Dos pasos", "duration_s": 4.0, "segments": [
            {"words": [{"word": " Dos", "start_s": 0, "end_s": 0.25, "p": 0.7}]},
            {"words": [{"word": " ", "start_s": 1, "end_s": 2}, {"word": "bad", "start_s": 2, "end_s": 1}]},
            {"words": [{"word": "zero", "start_s": 2, "end_s": 2},
                       {"word": "tiny", "start_s": 2, "end_s": 2.0000001},
                       {"word": " pasos", "start_s": 3.5, "end_s": 4.1},
                       {"word": "clipped", "start_s": 4, "end_s": 4.1}]},
        ]}

    app = main.create_app(data_dir=tmp_path, transcriber=provider)
    with TestClient(app, base_url=BASE_URL) as client:
        token = (tmp_path / "mcp-token").read_text().strip()
        audio = {"mime_type": "audio/wav", "data_base64": "UklGRg=="}
        reply = client.post("/api/agent/call", headers={"Authorization": f"Bearer {token}"}, json={
            "name": "speech_transcribe", "arguments": {"audio": audio, "word_timestamps": True},
        })
        assert reply.status_code == 200 and reply.json()["text"] == "Dos pasos"
        assert reply.json()["words"] == [
            {"word": "Dos", "start": 0, "end": 0.25, "probability": 0.7},
            {"word": "pasos", "start": 3.5, "end": 4.0, "probability": None},
        ]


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


def _wav(frames):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(b"\0\0" * frames)
    return output.getvalue()


def _upload(content, mime_type="audio/wav"):
    return {"mime_type": mime_type, "data_base64": base64.b64encode(content).decode("ascii")}


def test_overlong_audio_is_rejected_without_changing_resident_health(tmp_path, monkeypatch):
    resident = ResidentSpeech("small", tmp_path)
    resident._state = "ready"
    recognized = []
    family_calls = []

    def recognize(content, *, attempt, **_options):
        recognized.append(content)
        if len(content) > len(boundary):
            resident._record_request(0, "resident_timeout")
            raise ResidentUnavailable("resident_timeout")
        attempt.model = "small"
        return "Hasta el límite", "es", 30.0

    def family(path, **_options):
        family_calls.append(path)
        return {"ok": True, "text": "Fallback"}

    monkeypatch.setattr(resident, "recognize", recognize)
    app = main.create_app(data_dir=tmp_path, resident_stt=resident, transcriber=family)
    boundary = _wav(30 * 8000)
    longer = _wav(30 * 8000 + 8)
    path = tmp_path / "long.wav"
    path.write_bytes(longer)
    with TestClient(app, base_url=BASE_URL) as client:
        before = client.get("/api/health").json()["stt"]
        assert before["state"] == "ready"
        token = (tmp_path / "mcp-token").read_text().strip()
        endpoints = (
            client.post("/api/speech/transcribe", json={"audio": _upload(longer), "fallback": False}),
            client.post("/api/speech/transcribe", json={"path": str(path)},
                        headers={"Authorization": f"Bearer {token}"}),
            client.post("/api/dictation/understand", json={"audio": _upload(longer), "version": VERSION}),
            client.post("/v1/audio/transcriptions", data={"model": "whisper-1"},
                        files={"file": ("long.wav", longer, "audio/wav")}),
        )
        assert [reply.status_code for reply in endpoints] == [413] * 4
        for reply in endpoints:
            error = reply.json().get("detail") or reply.json()["error"]
            assert error["code"] == "audio_too_long"
            assert "transcribe_file" in error["message"] and "transcribe_status" in error["message"]
        assert endpoints[0].json()["detail"]["max_duration_s"] == 30
        assert client.get("/api/health").json()["stt"] == before
        assert recognized == family_calls == []
        control = client.post("/api/speech/transcribe", json={"audio": _upload(boundary), "fallback": False})
        assert control.status_code == 200
        assert control.json()["text"] == "Hasta el límite"
    assert recognized == [boundary] and family_calls == []


def test_overlong_webm_without_stream_duration_is_rejected(tmp_path):
    av = pytest.importorskip("av")
    content = io.BytesIO()
    with av.open(content, "w", format="webm") as media:
        stream = media.add_stream("libopus", rate=48000)
        stream.layout = "mono"
        frame = av.AudioFrame(format="s16", layout="mono", samples=960)
        frame.sample_rate = 48000
        frame.planes[0].update(bytes(frame.planes[0].buffer_size))
        for index in range(1550):
            frame.pts = index * frame.samples
            media.mux(stream.encode(frame))
        media.mux(stream.encode(None))
    recording = content.getvalue()
    with av.open(io.BytesIO(recording)) as media:
        assert media.streams.audio[0].duration is None

    client = TestClient(main.create_app(data_dir=tmp_path), base_url=BASE_URL)
    result = client.post("/v1/audio/transcriptions", data={"model": "whisper-1"},
                         files={"file": ("long.webm", recording, "audio/webm")})
    assert result.status_code == 413
    assert result.json()["error"]["code"] == "audio_too_long"
