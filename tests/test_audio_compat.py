import wave
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import audio_compat, display_name
from boltagon_hoard.main import create_app
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import ToneVoiceEngine

PORT = 59441
ORIGIN = f"http://127.0.0.1:{PORT}"
RECORDING = b"synthetic audio"
SPEECH = {"model": "tts-1", "input": "Hello.", "voice": "default", "language": "en-GB"}


@pytest.fixture
def audio_service(tmp_path):
    received = []

    def transcribe(path, **options):
        source = Path(path)
        received.append((source, source.read_bytes(), options))
        return {"ok": True, "text": "Transcripción sintética."}

    voice = ResidentVoice(
        tmp_path / "voice", factory=ToneVoiceEngine, engine_id=ToneVoiceEngine.engine_id,
        sample_rate=ToneVoiceEngine.sample_rate, queue_limit=2,
    )
    app = create_app(port=PORT, data_dir=tmp_path, transcriber=transcribe, resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, received, voice


def test_discovery_matches_routes_and_does_not_start_either_engine(audio_service, tmp_path):
    client, received, voice = audio_service
    path = client.get("/api/health").json()["audio_capabilities_url"]
    assert path == "/.well-known/audio-capabilities.json"
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    capabilities = response.json()
    assert capabilities["version"] == "boltagon.audio-capabilities/v1"
    assert capabilities["name"] == display_name()
    assert all(url.startswith("/") and not url.startswith("//") for url in capabilities["urls"].values())
    assert str(tmp_path) not in response.text
    transcription = capabilities["transcriptions"]
    assert transcription["engines"] == [{"id": "family", "state": "configured"}]
    assert transcription["models"] == ["whisper-1"]
    assert set(transcription["response_formats"]) == {"text", "json"}
    assert transcription["limits"]["audio_bytes"] == 12 * 1024 * 1024
    assert transcription["limits"]["duration_s"] == 30
    speech = capabilities["speech"]
    assert speech["engine"] == {"id": "tone-double", "state": "cold"}
    assert speech["voices"] == ["default"]
    assert {"en", "en-GB", "es", "es-ES"} <= set(speech["languages"])
    assert speech["limits"]["queue"] == 2
    assert speech["audio"]["sample_rate_hz"] == voice.sample_rate
    assert voice.health()["state"] == "cold"
    assert not received

    schema = client.get("/openapi.json").json()["paths"]
    form = schema[capabilities["urls"]["transcriptions"]]["post"]["requestBody"]["content"]["multipart/form-data"]
    assert set(form["schema"]["required"]) == {"file", "model"}
    assert "audio/wav" in schema[capabilities["urls"]["speech"]]["post"]["responses"]["200"]["content"]

    token = (tmp_path / "mcp-token").read_text().strip()
    agent = client.post("/api/agent/call", json={"name": "audio_capabilities", "arguments": {}},
                        headers={"Authorization": f"Bearer {token}"})
    assert agent.status_code == 200
    assert agent.json() == capabilities


def test_transcriptions_accept_generic_mime_and_return_json_or_text(audio_service):
    client, received, _ = audio_service
    endpoint = audio_compat.TRANSCRIPTIONS_PATH
    upload = {"file": ("voice.WAV", RECORDING, "application/octet-stream")}
    json_result = client.post(endpoint, data={"model": "whisper-1"}, files=upload)
    assert json_result.status_code == 200
    assert json_result.json() == {"text": "Transcripción sintética."}
    assert received[0][2]["language"] == "auto"
    assert received[0][0].suffix == ".wav" and not received[0][0].exists()
    assert received[0][1] == RECORDING

    text_result = client.post(
        endpoint, files=upload,
        data={"model": "whisper-1", "language": "ES", "prompt": "Mérida", "response_format": "text"},
    )
    assert text_result.status_code == 200
    assert text_result.headers["content-type"] == "text/plain; charset=utf-8"
    assert text_result.text == "Transcripción sintética."
    assert received[1][2]["language"] == "es"
    assert received[1][2]["initial_prompt"] == "Mérida"


@pytest.mark.parametrize(("data", "filename", "status", "code", "param"), [
    ({}, "voice.wav", 400, "invalid_arguments", "model"),
    ({"model": "other"}, "voice.wav", 400, "invalid_arguments", "model"),
    ({"model": "whisper-1", "response_format": "srt"}, "voice.wav", 400, "invalid_arguments", "response_format"),
    ({"model": "whisper-1", "language": "es-ES"}, "voice.wav", 400, "invalid_arguments", "language"),
    ({"model": "whisper-1", "path": "sensitive.wav"}, "voice.wav", 400, "invalid_arguments", "path"),
    ({"model": "whisper-1"}, "voice.bin", 422, "invalid_audio", None),
])
def test_transcription_rejects_unsupported_requests(audio_service, data, filename, status, code, param):
    client, received, _ = audio_service
    result = client.post(audio_compat.TRANSCRIPTIONS_PATH, data=data,
                         files={"file": (filename, RECORDING, "application/octet-stream")})
    assert result.status_code == status
    assert result.json()["error"]["code"] == code
    assert result.json()["error"]["param"] == param
    assert not received


def test_transcription_handles_malformed_or_oversized_multipart(audio_service, monkeypatch):
    client, received, _ = audio_service
    endpoint = audio_compat.TRANSCRIPTIONS_PATH
    monkeypatch.setattr(audio_compat, "MAX_AUDIO_BYTES", 15)
    monkeypatch.setattr(audio_compat, "MAX_MULTIPART_BYTES", 1024)

    wrong_type = client.post(endpoint, json={"model": "whisper-1"})
    assert wrong_type.status_code == 415
    malformed = client.post(endpoint, content=b"wrong",
                            headers={"Content-Type": "multipart/form-data; boundary=safe"})
    assert malformed.status_code == 400
    assert malformed.json()["error"]["code"] == "invalid_multipart"

    over_file_limit = client.post(endpoint, data={"model": "whisper-1"}, files={"file": ("test.wav", b"0" * 16)})
    assert over_file_limit.status_code == 413
    assert over_file_limit.json()["error"]["code"] == "audio_too_large"

    chunks = iter([b'--safe\r\nContent-Disposition: form-data; name="file"; filename="sample.wav"\r\n\r\n',
                   b"0" * 1200, b"\r\n--safe--\r\n"])
    over_body_limit = client.post(endpoint, content=chunks,
                                  headers={"Content-Type": "multipart/form-data; boundary=safe"})
    assert over_body_limit.request.headers.get("transfer-encoding") == "chunked"
    assert over_body_limit.status_code == 413
    assert not received


def test_speech_returns_wav_and_reuses_native_phrase_cache(audio_service):
    client, _, _ = audio_service
    result = client.post(audio_compat.SPEECH_PATH, json={**SPEECH, "model": "tone-double", "speed": 1.25})
    assert result.status_code == 200
    assert result.headers["content-type"] == "audio/wav"
    assert result.headers["cache-control"] == "no-store"
    with wave.open(BytesIO(result.content), "rb") as wav:
        assert wav.getnframes() > 0
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, ToneVoiceEngine.sample_rate)

    native = client.post("/api/voice/speak", json={
        "text": SPEECH["input"], "lang": SPEECH["language"], "speed": 1.25, "wait": True,
    }).json()
    assert native["cached"] and native["state"] == "succeeded"
    assert client.get(native["audio_url"]).content == result.content


@pytest.mark.parametrize(("override", "param"), [
    ({"model": "other"}, "model"),
    ({"voice": "unknown"}, "voice"),
    ({"language": "fr"}, "language"),
    ({"response_format": "mp3"}, "response_format"),
    ({"speed": 3.0}, "speed"),
    ({"input": "a" * 20_001}, "input"),
])
def test_speech_rejects_unadvertised_settings_without_starting_engine(audio_service, override, param):
    client, _, voice = audio_service
    result = client.post(audio_compat.SPEECH_PATH, json={**SPEECH, **override})
    assert result.status_code == 400
    assert result.json()["error"]["param"] == param
    assert voice.health()["state"] == "cold"


def test_disabled_backends_report_unavailability(tmp_path):
    voice = ResidentVoice(tmp_path / "voice")
    app = create_app(port=PORT, data_dir=tmp_path, resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        capabilities = client.get(audio_compat.CAPABILITIES_PATH).json()
        assert capabilities["speech"]["engine"] == {"id": None, "state": "disabled"}
        assert not capabilities["speech"]["voices"]
        assert capabilities["transcriptions"]["engines"][0]["state"] == "disabled"
        synthesis = client.post(audio_compat.SPEECH_PATH, json=SPEECH)
        assert synthesis.status_code == 503
        assert synthesis.json()["error"]["code"] == "voice_disabled"
        transcription = client.post(audio_compat.TRANSCRIPTIONS_PATH, data={"model": "whisper-1"},
                                    files={"file": ("test.wav", RECORDING)})
        assert transcription.status_code == 503
        assert transcription.json()["error"]["code"] == "transcription_unavailable"


def test_timed_out_speech_cancels_its_own_job(tmp_path, monkeypatch):
    class RecordingVoice(ResidentVoice):
        job = None

        def submit(self, *args, **kwargs):
            self.job = super().submit(*args, **kwargs)
            return self.job

    voice = RecordingVoice(tmp_path / "voice", factory=lambda: ToneVoiceEngine(rtf=20),
                           engine_id=ToneVoiceEngine.engine_id, sample_rate=ToneVoiceEngine.sample_rate)
    monkeypatch.setattr(audio_compat, "WAIT_S", 0.02)
    app = create_app(port=PORT, data_dir=tmp_path, resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.post(audio_compat.SPEECH_PATH, json=SPEECH)
        assert response.status_code == 504
        assert response.json()["error"]["code"] == "voice_timeout"
        assert voice.view(voice.job, wait_s=1)["state"] == "cancelled"
