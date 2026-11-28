import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import VERSION, hub_client, voice as voice_service, voice_engine
from boltagon_hoard.main import create_app
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import VoiceLeaseUnavailable, VoiceSettings, VoiceStopped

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


def isolated_client(folder, *, voice=None, hub=hub_client.NO_HUB):
    # The typed dictation endpoint exercises the app without a live recognizer.
    app = create_app(port=59446, data_dir=folder, transcriber=lambda *args, **kwargs: None,
                     resident_voice=voice, hub_client=hub)
    return TestClient(app, base_url="http://127.0.0.1:59446")


def test_reservation_timeout_becomes_retryable_admission_error():
    class Queue:
        def acquire(self):
            raise voice_engine.LeaseTimeout("Test reservation timeout")

    hub = SimpleNamespace(reserve=lambda **kwargs: Queue())
    with pytest.raises(VoiceLeaseUnavailable, match="GPU2 lease timed out"):
        voice_engine.reserve_voice_gpu(8192, gpu=2, hub_client=hub)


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
    hub = hub_client.HubClient("http://127.0.0.1:9")
    with isolated_client(tmp_path / "app", hub=hub) as client:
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


@pytest.mark.parametrize("engine_id,lang,raw_clause,spoken_clause", [
    ("qwen3-tts", "es-ES", "Confirma 25 €.", "Confirma veinticinco euros."),
    ("voxcpm2", "en-US", "The amount is $25.", "The amount is twenty-five dollars."),
])
def test_speech_is_normalized_once_before_chunking_and_cache(
    tmp_path, monkeypatch, engine_id, lang, raw_clause, spoken_clause,
):
    normalized = []
    rendered = []
    original = voice_service.prepare_for_synthesis

    def normalize(text, *, language, dictionary=None):
        normalized.append((text, language))
        return original(text, language=language, dictionary=dictionary)

    def synthesize(text, settings, stop):
        rendered.append(text)
        return bytes(1600)

    monkeypatch.setattr(voice_service, "prepare_for_synthesis", normalize)
    engine = EngineDouble(synthesize=synthesize)
    voice = ResidentVoice(tmp_path, factory=lambda: engine, engine_id=engine_id)
    settings = VoiceSettings("default", lang, 1.0)
    raw = " ".join([raw_clause] * 9)
    spoken = " ".join([spoken_clause] * 9)
    try:
        first = voice.view(voice.submit(raw, settings), wait_s=2)
        assert first["state"] == "succeeded"
        assert rendered == [spoken_clause]
        assert normalized == [(raw, lang)]
        assert voice.get(first["job_id"]).text == spoken
        assert len(voice.get(first["job_id"]).clips) == 9

        second = voice.view(voice.submit(spoken, settings), wait_s=2)
        assert second["cached"] and first["path"] == second["path"]
        assert normalized == [(raw, lang), (spoken, lang)]
        assert rendered == [spoken_clause]
    finally:
        voice.close()


def test_legacy_debug_flag_cannot_bypass_required_preparation(tmp_path, monkeypatch):
    monkeypatch.setenv("CYRANO_TTS_ENGINE", "tone-double")
    monkeypatch.setenv("CYRANO_TTS_NORMALIZE", "0")
    voice = ResidentVoice.from_env(tmp_path)
    try:
        job = voice.submit("ID A١٢. Emoji 2️⃣.", VoiceSettings("default", "en", 1.0))
        assert job.text == "ID A one two. Emoji 2️⃣."
        first = voice.view(job, wait_s=2)
        assert first["state"] == "succeeded" and not first["cached"]
        assert "figures" in voice.cache.namespace
        equivalent = voice.submit(job.text, job.settings)
        second = voice.view(equivalent, wait_s=2)
        assert second["cached"] and second["path"] == first["path"]
    finally:
        voice.close()


def test_warmup_and_preload_use_the_same_normalizer(tmp_path):
    spoken = []

    def synthesize(text, settings, stop):
        spoken.append(text)
        return bytes(1600)

    voice = ResidentVoice(
        tmp_path, factory=lambda: EngineDouble(synthesize=synthesize), prewarm=True,
        warmup="Calienta 2 veces.", preload=(("Confirma 25 €.", "es-ES"),),
    )
    try:
        voice.start()
        first = voice.view(voice.submit("Confirma veinticinco euros.", ES), wait_s=2)
        assert first["cached"]
        assert spoken == ["Calienta dos veces.", "Confirma veinticinco euros."]
        assert not voice.cache.path(spoken[0], ES).exists()
        assert voice.cache.path(spoken[1], ES).exists()
    finally:
        voice.close()


@pytest.mark.parametrize("enabled", [False, True])
def test_vox_warmup_is_opt_in_and_does_not_enter_cache(tmp_path, monkeypatch, enabled):
    from boltagon_hoard import voice as voice_module, vox_voice

    events = []

    def load(stop):
        events.append("load")

    def synthesize(text, settings, stop):
        events.append(text)
        return b"\x00\x04\x00\xfc" * 2400

    class ConfigDouble:
        def cache_revision(self):
            return "test"

    class VoxDouble(EngineDouble):
        engine_id = "voxcpm2"
        sample_rate = vox_voice.VoxVoiceEngine.sample_rate

        def __init__(self, python, *, config, hub_client, **_):
            assert hub_client is hub
            super().__init__(load=load, synthesize=synthesize)

        def stream_pcm(self, text, settings, stop):
            yield self.synthesize(text, settings, stop)

        def process_status(self):
            return {"state": "ready", "pid": None}
    monkeypatch.setenv("CYRANO_TTS_ENGINE", "voxcpm2")
    monkeypatch.setenv("CYRANO_TTS_PREWARM", str(int(enabled)))
    monkeypatch.setattr(vox_voice.VoxConfig, "from_env", ConfigDouble)
    monkeypatch.setattr(voice_module, "ProcessVoiceEngine", VoxDouble)
    hub = SimpleNamespace(available=True)
    voice = ResidentVoice.from_env(tmp_path, hub_client=hub,
                                   cache_transcriber=lambda *_: "Confirma un euro.")
    try:
        voice.start()
        if not enabled:
            assert voice.health()["state"] == "cold"
        completed = voice.view(voice.submit("Confirma 1 €.", ES), wait_s=2)
        assert completed["state"] == "succeeded", completed
        expected = ["load", "Vale."] if enabled else ["load"]
        assert events == [*expected, "Confirma un euro."]
        assert not voice.cache.path("Vale.", ES).exists()
    finally:
        voice.close()


def test_bad_pronunciation_file_fails_before_inference_and_can_be_repaired(tmp_path, monkeypatch):
    lexicon = tmp_path / "lexicon.json"
    lexicon.write_text("{missing}", encoding="utf-8")
    monkeypatch.setenv("CYRANO_SPEECH_PRONUNCIATIONS", str(lexicon))
    loads = []
    engine = EngineDouble(load=lambda stop: loads.append(stop))
    voice = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="lexicon-double")
    with isolated_client(tmp_path / "app", voice=voice) as client:
        failed = client.post("/api/voice/speak", json={"text": "Confirma 25 €.", "wait": True})
        assert failed.status_code == 503
        error = failed.json()["detail"]
        assert error["code"] == "voice_normalization_failed"
        assert error["details"]["cause"]["code"] == "speech_rules_unavailable"
        assert not loads
        lexicon.write_text('{"es": {}, "en": {}}', encoding="utf-8")
        success = client.post("/api/voice/speak", json={"text": "Confirma 25 €.", "wait": True})
        assert success.status_code == 200 and len(loads) == 1
