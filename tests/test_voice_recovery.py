import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from cyrano_hoard import VERSION, voice_engine
from cyrano_hoard.main import create_app
from cyrano_hoard.voice import ResidentVoice
from cyrano_hoard.voice_engine import VoiceLeaseUnavailable, VoiceSettings, VoiceStopped

ES = VoiceSettings("default", "es-ES", 1.0)


class EngineDouble:
    def __init__(self, load=None, synthesize=None):
        self.on_load = load
        self.on_synthesize = synthesize
        self.closed = False

    def load(self, stop):
        if self.on_load:
            self.on_load(stop)

    def synthesize(self, text, settings, stop):
        if self.on_synthesize:
            return self.on_synthesize(text, settings, stop)
        return bytes(1600)

    def close(self):
        self.closed = True


def isolated_client(folder, *, voice=None):
    # The typed dictation endpoint exercises the app without a live recognizer.
    app = create_app(port=59446, data_dir=folder, transcriber=lambda *args, **kwargs: None, resident_voice=voice)
    return TestClient(app, base_url="http://127.0.0.1:59446")


def test_reservation_timeout_becomes_retryable_admission_error(monkeypatch):
    class Queue:
        def acquire(self):
            raise voice_engine.LeaseTimeout("Test reservation timeout")

    monkeypatch.setattr(voice_engine, "lease", lambda **kwargs: Queue())
    with pytest.raises(VoiceLeaseUnavailable, match="GPU2 lease timed out"):
        voice_engine.reserve_voice_gpu(8192, gpu=2)


def test_next_uncached_job_retries_denied_reservation_and_restores_health(tmp_path):
    def denied(stop):
        raise VoiceLeaseUnavailable("Synthetic admission denied")

    rejected, accepted = EngineDouble(load=denied), EngineDouble()
    engines = iter((rejected, accepted))
    voice = ResidentVoice(tmp_path / "cache", factory=lambda: next(engines), engine_id="recovery-double")
    with isolated_client(tmp_path / "app", voice=voice) as client:
        first = client.post("/api/voice/speak", json={"text": "Hola.", "wait": True})
        assert first.status_code == 503
        failed = first.json()["detail"]
        assert failed["code"] == "voice_lease_unavailable"
        assert failed["details"]["cause"]["code"] == "gpu_reservation_busy"
        assert rejected.closed
        health = client.get("/api/voice/status").json()
        assert health["state"] == "error"
        assert health["error"]["code"] == "voice_lease_unavailable"

        retry = client.post("/api/voice/speak", json={"text": "Hola.", "wait": True})
        assert retry.json()["state"] == "succeeded"
        health = client.get("/api/voice/status").json()
        assert health["state"] == "ready" and health["error"] is None
        assert not accepted.closed
    assert accepted.closed


def test_load_failure_reports_cause_through_agent_and_health(tmp_path):
    def missing(stop):
        raise ModuleNotFoundError("fake runtime is missing", name="fake_voice_runtime")

    engine = EngineDouble(load=missing)
    voice = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="broken-double")
    folder = tmp_path / "app"
    with isolated_client(folder, voice=voice) as client:
        token = (folder / "mcp-token").read_text(encoding="ascii").strip()
        answer = client.post(
            "/api/agent/call",
            headers={"Authorization": f"Bearer {token}"},
            json={"name": "voice_speak", "arguments": {"text": "Hello.", "lang": "en", "wait": True}},
        )
        assert answer.status_code == 503
        body = answer.json()
        assert body["code"] == "voice_load_failed"
        assert body["details"]["cause"] == {"code": "runtime_missing", "exception": "ModuleNotFoundError"}
        health = client.get("/api/voice/status").json()
        assert health["error"]["cause"] == body["details"]["cause"]
        assert engine.closed


@pytest.mark.parametrize("bad_setting", ["engine", "queue", "weights"])
def test_bad_voice_configuration_preserves_dictation(tmp_path, monkeypatch, bad_setting):
    engine = {"engine": "invalid", "queue": "tone-double", "weights": "voxcpm2"}[bad_setting]
    monkeypatch.setenv("CYRANO_TTS_ENGINE", engine)
    if bad_setting == "queue":
        monkeypatch.setenv("CYRANO_TTS_QUEUE_LIMIT", "not-a-number")
    elif bad_setting == "weights":
        monkeypatch.setenv("CYRANO_TTS_VOX_MODEL_DIR", str(tmp_path / "missing"))
        monkeypatch.setenv("CYRANO_TTS_VOX_REFERENCE_WAV", str(tmp_path / "reference.wav"))
        monkeypatch.setenv("CYRANO_TTS_VOX_REFERENCE_TEXT", "Hola.")
    with isolated_client(tmp_path / "app") as client:
        status = client.get("/api/voice/status").json()
        assert status["state"] == "error" and status["error"]["code"] == "voice_config_invalid"
        assert status["error"]["cause"]["code"] == ("assets_missing" if bad_setting == "weights" else "invalid_settings")
        assert client.post("/api/voice/speak", json={"text": "Hola."}).status_code == 503
        typed = client.post("/api/dictation/understand", json={"version": VERSION, "text": "Hola."})
        assert typed.status_code == 200, typed.text


def test_cooperative_cancel_of_active_job_keeps_next_job_and_engine(tmp_path):
    entered = Event()
    acknowledged = Event()

    def synthesize(text, settings, stop):
        if text == "Cancélame.":
            entered.set()
            assert stop.wait(3)
            acknowledged.set()
            raise VoiceStopped()
        return bytes(1600)

    engine = EngineDouble(synthesize=synthesize)
    voice = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="cancel-double")
    with isolated_client(tmp_path / "app", voice=voice) as client:
        first = client.post("/api/voice/speak", json={"text": "Cancélame."}).json()
        assert entered.wait(2)
        job = voice.get(first["job_id"])
        second = voice.submit("Continúa.", ES)
        assert voice.view(job)["undo_token"] == job.id
        result = client.delete(f"/api/voice/jobs/{job.id}")
        assert result.status_code == 200
        receipt = result.json()
        assert receipt["cancelling"] or receipt["state"] == "cancelled"
        assert acknowledged.wait(2)
        final = voice.view(job, wait_s=2)
        assert final["state"] == "cancelled" and final["undo_token"] is None
        assert not voice.cache.path(job.text, ES).exists()
        assert voice.view(second, wait_s=2)["state"] == "succeeded"
        stream = client.get(first["stream_url"])
        lines = [json.loads(line) for line in stream.iter_lines()]
        assert [line["type"] for line in lines] == ["end"] and lines[0]["state"] == "cancelled"
        assert not engine.closed
    assert engine.closed


def test_cancelling_a_job_during_load_keeps_the_loaded_engine(tmp_path):
    loading, ready = Event(), Event()
    spoken = []

    def load(stop):
        loading.set()
        assert ready.wait(3)
        assert not stop.is_set()

    def synthesize(text, settings, stop):
        spoken.append(text)
        return bytes(1600)

    engine = EngineDouble(load=load, synthesize=synthesize)
    voice = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="load-double")
    try:
        pending = voice.submit("Discard.", ES)
        assert loading.wait(1)
        assert voice.cancel(pending.id)["cancelling"]
        next_job = voice.submit("Continue.", ES)
        ready.set()
        assert voice.view(pending, wait_s=2)["state"] == "cancelled"
        assert voice.view(next_job, wait_s=2)["state"] == "succeeded"
        assert spoken == ["Continue."]
    finally:
        ready.set()
        voice.close()
