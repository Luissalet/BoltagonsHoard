import asyncio
import base64
import socket
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import __main__ as cli
from boltagon_hoard import hub_client, main, resident_stt
from boltagon_hoard.hoard_link import family

PORT = 59478
ORIGIN = f"http://127.0.0.1:{PORT}"
AUDIO = {"mime_type": "audio/wav", "data_base64": base64.b64encode(b"fixture").decode()}


@pytest.fixture
def configured_stt(monkeypatch):
    monkeypatch.setenv("BOLTAGON_STT_ENABLED", "1")
    monkeypatch.setenv("BOLTAGON_STT_PREWARM", "1")
    monkeypatch.setenv("BOLTAGON_STT_GPU", "1")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)


def test_default_app_and_stt_lifecycle_never_open_a_socket(tmp_path, monkeypatch, configured_stt):
    monkeypatch.setenv("HOARD_EVENTS", "1")
    attempts = []

    class ForbiddenSocket(socket.socket):
        def __init__(self, *args, **kwargs):
            attempts.append((args, kwargs))
            raise AssertionError("Offline Boltagon attempted to open a socket")

    def forbid_model(*_args):
        pytest.fail("Offline Boltagon attempted to load a model")

    def forbid_discovery(explicit=None):
        assert explicit == "no_hub", "Offline Boltagon attempted to resolve an ambient Hub"
        return explicit

    monkeypatch.setattr(resident_stt, "load_model", forbid_model)
    monkeypatch.setattr(family, "hub_url", forbid_discovery)

    async def check():
        # The event loop owns a socket pair. Start it before guarding the app itself.
        with monkeypatch.context() as guard:
            guard.setattr(socket, "socket", ForbiddenSocket)

            resident = resident_stt.ResidentSpeech.from_env(tmp_path)
            try:
                assert resident.hub_client is hub_client.NO_HUB
                resident.warm()
                assert resident.health()["state"] == "no_hub"
                assert resident.health()["warm"] is False
                with pytest.raises(resident_stt.ResidentUnavailable, match="^no_hub$"):
                    resident.recognize(b"fixture", language="es", prompt="", hotwords="", vad=True, timeout=1)
            finally:
                resident.close()

            app = main.create_app(PORT, data_dir=tmp_path)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
                    health = (await client.get("/api/health")).json()
                    assert health["stt"]["state"] == "no_hub"
                    assert health["stt"]["warm"] is False
                    assert health["hoard_link"]["events"] is False

                    audio = await client.post("/api/speech/transcribe", json={"audio": AUDIO})
                    assert audio.status_code == 503
                    assert audio.json()["detail"]["cause"] == "no_hub"

                    token = (tmp_path / "mcp-token").read_text().strip()
                    text = await client.post("/api/agent/call", headers={"Authorization": f"Bearer {token}"}, json={
                        "name": "dictation_understand", "arguments": {"text": "Concepto cena"},
                    })
                    assert text.status_code == 200, text.text
                    assert text.json()["raw_transcript"] == "Concepto cena"

    asyncio.run(check())
    assert attempts == []


@pytest.mark.parametrize("engine_id", ["qwen3-tts", "voxcpm2"])
def test_voice_without_hub_uses_no_sockets_or_gpu_on_startup(engine_id, tmp_path, monkeypatch, configured_stt):
    from boltagon_hoard.qwen_voice import QwenConfig, QwenVoiceEngine
    from boltagon_hoard.voice import ResidentVoice, VoiceError
    from boltagon_hoard.voice_engine import VoiceHubUnavailable, VoiceSettings
    from boltagon_hoard.vox_voice import VoxConfig, VoxVoiceEngine

    config, backend = (QwenConfig, QwenVoiceEngine) if engine_id == "qwen3-tts" else (VoxConfig, VoxVoiceEngine)
    monkeypatch.setenv("CYRANO_TTS_ENGINE", engine_id)
    monkeypatch.setenv("CYRANO_TTS_PREWARM", "1")
    monkeypatch.setenv("CYRANO_TTS_PRELOAD", "1")
    monkeypatch.setenv("HOARD_EVENTS", "1")
    model_path = tmp_path / "missing-model"
    reference = tmp_path / "missing-reference.wav"
    attempts = []

    class ForbiddenSocket(socket.socket):
        def __init__(self, *args, **kwargs):
            attempts.append((args, kwargs))
            raise AssertionError("Voice synthesis without a Hub attempted to open a socket")

    def forbidden(*args, **kwargs):
        pytest.fail("Voice synthesis without a Hub tried to resolve a model or reserve a GPU")

    monkeypatch.setattr(config, "from_env", forbidden)
    monkeypatch.setattr(hub_client.HubClient, "reserve", forbidden)

    async def check():
        # Start asyncio's own local socket pair before guarding the app and tools.
        with monkeypatch.context() as guard:
            guard.setattr(socket, "socket", ForbiddenSocket)
            engine = backend(config(model_path, reference, "Referencia."))
            try:
                with pytest.raises(VoiceHubUnavailable, match="No Hub client configured"):
                    engine.load(Event())
            finally:
                engine.close()
            guard.setattr(backend, "load", forbidden)

            resident = ResidentVoice.from_env(tmp_path)
            try:
                resident.start()
                status = resident.health()
                assert status["state"] == "no_hub" and status["loaded"] is False
                assert status["queue_length"] == 0 and status["load_ms"] is None
                with pytest.raises(VoiceError) as rejected:
                    resident.submit("Confirma 25 €.", VoiceSettings("default", "es-ES", 1.0))
                assert rejected.value.code == "no_hub"
            finally:
                resident.close()

            app = main.create_app(PORT, data_dir=tmp_path)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
                    health = (await client.get("/api/health")).json()
                    voice = (await client.get("/api/voice/status")).json()
                    assert health["stt"]["state"] == voice["state"] == "no_hub"
                    assert health["tts"] == voice
                    assert voice["engine_id"] == engine_id and voice["loaded"] is False
                    assert voice["error"]["code"] == "no_hub" and "sin Hub" in voice["error"]["message_es"]

                    http_reply = await client.post("/api/voice/speak", json={"text": "Hola.", "wait": True})
                    assert http_reply.status_code == 503
                    assert http_reply.json()["detail"]["code"] == "no_hub"

                    token = (tmp_path / "mcp-token").read_text().strip()
                    headers = {"Authorization": f"Bearer {token}"}
                    status_reply = await client.post("/api/agent/call", headers=headers, json={
                        "name": "voice_status", "arguments": {},
                    })
                    assert status_reply.status_code == 200 and status_reply.json() == voice
                    denied = await client.post("/api/agent/call", headers=headers, json={
                        "name": "voice_speak", "arguments": {"text": "Hola.", "wait": True},
                    })
                    assert denied.status_code == 503 and denied.json()["code"] == "no_hub"

    asyncio.run(check())
    assert attempts == []
    assert not (tmp_path / "voice-cache").exists()


def test_only_cli_wires_the_resolved_hub_and_its_common_fallback(tmp_path, monkeypatch, configured_stt):
    monkeypatch.setenv("BOLTAGON_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BOLTAGON_STT_PREWARM", "0")
    monkeypatch.setenv("BOLTAGON_STT_MODEL", "large-v3-turbo")
    monkeypatch.setenv("BOLTAGON_STT_FALLBACK_MODEL", "small")
    resolved = "http://127.0.0.1:9"
    calls = []

    def resolve():
        calls.append("resolve")
        return resolved

    def reserve(**options):
        assert options["hub_url"] == resolved
        assert options["gpu"] == 1 and options["autostart"] is False
        calls.append("reserve")
        raise RuntimeError("test lease denied")

    def call_provider(url, body, *, headers, timeout):
        assert url == f"{resolved}/api/apps/funes/call"
        assert headers == {"Authorization": "Bearer " + (tmp_path / "mcp-token").read_text().strip()}
        tool = body["tool"]
        calls.append(tool)
        args = body["arguments"]
        if tool == "transcribe_file":
            assert args["wait_s"] == 0 and args["word_timestamps"] is False
            return 200, {"ok": True, "result": {"job_id": "fixture-job", "status": "running"}}, ""
        assert args["job_id"] == "fixture-job"
        if tool == "transcribe_status":
            return None, None, "timeout"
        assert tool == "transcribe_cancel"
        return 200, {"ok": True, "result": {"job_id": "fixture-job", "status": "cancelled"}}, ""

    def run_main(*, app_factory, **_options):
        assert calls == []
        app = app_factory(port=PORT)
        assert calls == ["resolve"]
        with TestClient(app, base_url=ORIGIN) as client:
            assert client.get("/api/health").json()["stt"]["state"] == "cold"
            audio = client.post("/api/speech/transcribe", json={"audio": AUDIO})
        assert audio.status_code == 503
        error = audio.json()["detail"]
        assert error["cause"] == error["kind"] == "timeout"
        assert error["provider"] == "funes" and error["job_id"] == "fixture-job"
        assert error["trace"]["route"] == "unavailable"
        assert error["trace"]["family_ms"] >= 0
        assert error["details"]["trace"] == error["trace"]
        assert error["details"]["job_id"] == "fixture-job"
        return 0

    monkeypatch.setattr(cli, "hub_url", resolve)
    monkeypatch.setattr(cli, "run_main", run_main)
    monkeypatch.setattr(hub_client, "lease", reserve)
    monkeypatch.setattr(hub_client, "fetch_detailed", call_provider)

    assert cli.main() == 0
    assert calls == ["resolve", "reserve", "reserve", "transcribe_file", "transcribe_status", "transcribe_cancel"]


@pytest.mark.parametrize("setting,priority", [(None, 0x8000), ("normal", 0x0020), ("inherit", None), ("wrong", None)])
def test_windows_cpu_priority_is_configurable_on_server_start(monkeypatch, setting, priority):
    from types import SimpleNamespace
    import uvicorn

    events = []
    if setting is None:
        monkeypatch.delenv("CYRANO_CPU_PRIORITY", raising=False)
    else:
        monkeypatch.setenv("CYRANO_CPU_PRIORITY", setting)

    class Server:
        def __init__(self, _config):
            pass

        def run(self):
            events.append("served")

    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cli, "_windows_set_priority", events.append)
    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr(uvicorn, "Config", lambda *_args, **_kwargs: None)
    cli._serve(object(), host="127.0.0.1", port=PORT)
    assert events == ([priority] if priority is not None else []) + ["served"]
