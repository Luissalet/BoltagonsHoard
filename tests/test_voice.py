import asyncio
import json
import wave
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event, current_thread
from time import monotonic, sleep

import pytest

from boltagon_hoard.voice import PRELOAD, VERSION, ResidentVoice, VoiceError
from boltagon_hoard.voice_api import voice_events
from boltagon_hoard.voice_engine import ToneVoiceEngine, VoiceSettings, VoiceStopped

ES = VoiceSettings("default", "es-ES", 1.0)


class RecordingEngine:
    def __init__(self, *, hold=False, hold_load=False, fail_load=False, fail_synth=False):
        self.may_load = Event()
        self.may_speak = Event()
        if not hold_load:
            self.may_load.set()
        if not hold:
            self.may_speak.set()
        self.loading = Event()
        self.speaking = Event()
        self.fail_load = fail_load
        self.fail_synth = fail_synth
        self.calls = []
        self.threads = []
        self.loads = 0
        self.closes = 0
        self.active = 0
        self.max_active = 0

    def load(self, stop):
        self.loads += 1
        self.threads.append(current_thread())
        self.loading.set()
        self._wait(self.may_load, stop)
        if self.fail_load:
            raise RuntimeError("synthetic load failure")

    def synthesize(self, text, settings, stop):
        self.calls.append((text, settings))
        self.threads.append(current_thread())
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.speaking.set()
        try:
            self._wait(self.may_speak, stop)
            if self.fail_synth:
                raise RuntimeError("synthetic inference failure")
            return bytes(len(text) * 200)
        finally:
            self.active -= 1

    def close(self):
        self.closes += 1
        self.threads.append(current_thread())

    @staticmethod
    def _wait(gate, stop):
        deadline = monotonic() + 5
        while not gate.is_set() and monotonic() < deadline:
            if stop.wait(0.005):
                raise VoiceStopped()
        if stop.is_set():
            raise VoiceStopped()
        assert gate.is_set()


@pytest.fixture
def make_voice(tmp_path):
    services = []

    def make(engine, **options):
        voice = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="test", **options)
        services.append(voice)
        return voice

    yield make
    for voice in services:
        voice.close()


def completed(voice, job, state="succeeded"):
    view = voice.view(job, wait_s=8)
    assert view["state"] == state, view
    return view


def wait_state(voice, state):
    deadline = monotonic() + 3
    while monotonic() < deadline:
        health = voice.health()
        if health["state"] == state:
            return health
        sleep(0.005)
    pytest.fail(f"Expected {state}, got {voice.health()}")


def test_lazy_load_uses_one_worker_for_load_synthesis_and_release(make_voice):
    engine = RecordingEngine(hold_load=True, hold=True)
    voice = make_voice(engine)
    voice.start()
    assert voice.health()["state"] == "cold"
    assert engine.loads == 0

    first = voice.submit("Hola.", ES)
    assert engine.loading.wait(1)
    assert voice.health()["state"] == "loading"
    engine.may_load.set()
    assert engine.speaking.wait(1)
    assert voice.health()["state"] == "busy"
    assert voice.health()["loaded"]
    engine.may_speak.set()
    view = completed(voice, first)
    completed(voice, voice.submit("Adiós.", ES))
    health = wait_state(voice, "ready")
    assert health["load_ms"] > 0
    assert 0 <= view["timings_ms"]["queue"] < view["timings_ms"]["first_audio"]
    assert view["timings_ms"]["first_audio"] <= view["timings_ms"]["total"]
    voice.close()
    voice.close()
    assert voice.health()["state"] == "closed"
    assert engine.loads == engine.closes == 1
    assert len(set(engine.threads)) == 1
    assert not engine.threads[0].is_alive()
    assert engine.threads[0] is not current_thread()


def test_fifo_queue_limit_and_undo_of_pending_jobs(make_voice):
    engine = RecordingEngine(hold=True)
    voice = make_voice(engine, queue_limit=2)
    first = voice.submit("First", ES)
    assert engine.speaking.wait(1)
    cancelled = voice.submit("Second", ES)
    third = voice.submit("Third", ES)
    assert voice.health()["queue_length"] == 2
    assert voice.view(cancelled)["undo_token"] == cancelled.id
    with pytest.raises(VoiceError, match="queue is full") as caught:
        voice.submit("Too many", ES)
    assert caught.value.status == 429

    assert voice.cancel(cancelled.id)["state"] == "cancelled"
    assert voice.cancel(cancelled.id)["undo_token"] is None
    fourth = voice.submit("Fourth", ES)
    assert voice.health()["queue_length"] == 2

    engine.may_speak.set()
    for job in (first, third, fourth):
        completed(voice, job)
    with pytest.raises(VoiceError) as caught:
        voice.cancel(first.id)
    assert caught.value.code == "voice_not_pending"
    assert [item[0] for item in engine.calls] == ["First", "Third", "Fourth"]
    assert voice.health()["queue_length"] == 0


def test_concurrent_submitters_preserve_admission_order(make_voice):
    engine = RecordingEngine(hold=True)
    voice = make_voice(engine, queue_limit=24)
    first = voice.submit("Prime", ES)
    assert engine.speaking.wait(1)
    with ThreadPoolExecutor(max_workers=8) as clients:
        jobs = list(clients.map(lambda index: voice.submit(f"Job {index}", ES), range(20)))
    assert voice.health()["queue_length"] == len(jobs)
    engine.may_speak.set()
    for job in jobs:
        completed(voice, job)
    ordered = sorted([first, *jobs], key=lambda job: job.submitted)
    assert [item[0] for item in engine.calls] == [job.text for job in ordered]
    assert engine.loads == engine.max_active == 1


def test_normalized_persistent_cache_and_voice_language_speed_key(make_voice):
    engine = RecordingEngine()
    voice = make_voice(engine)
    original = completed(voice, voice.submit("  cafe\u0301   con pan  ", ES))
    same = completed(voice, voice.submit("café con pan", ES))
    assert same["cached"]
    assert same["path"] == original["path"]
    assert same["timings_ms"]["generation"] == 0
    assert len(engine.calls) == 1

    for settings in (
        VoiceSettings("another", "es-ES", 1.0),
        VoiceSettings("default", "en", 1.0),
        VoiceSettings("default", "es-ES", 1.25),
    ):
        assert not completed(voice, voice.submit("café con pan", settings))["cached"]
    assert len(engine.calls) == 4
    voice.close()
    fresh_engine = RecordingEngine()
    fresh = make_voice(fresh_engine)
    cached = completed(fresh, fresh.submit("café con pan", ES))
    assert cached["path"] == original["path"]
    assert fresh.health()["state"] == "cold"
    assert not fresh_engine.calls and fresh_engine.loads == 0
    assert cached["bytes"] == Path(cached["path"]).stat().st_size


def test_phrase_cache_reuses_fragments_and_regenerates_truncated_wav(make_voice):
    engine = RecordingEngine()
    voice = make_voice(engine)
    done = completed(voice, voice.submit("First. Middle. Last.", ES))
    assert [text for text, _ in engine.calls] == ["First.", "Middle.", "Last."]
    Path(done["path"]).write_bytes(b"not a valid WAV")
    restored = completed(voice, voice.submit("First. Middle. Last.", ES))
    assert restored["bytes"] == done["bytes"]
    assert not restored["cached"]
    assert len(engine.calls) == 3
    with wave.open(restored["path"], "rb") as audio:
        assert audio.getnframes() == sum(len(text) for text, _ in engine.calls) * 100


def test_startup_load_and_preload_can_both_be_enabled(make_voice):
    engine = RecordingEngine()
    voice = make_voice(engine, prewarm=True, preload=PRELOAD)
    voice.start()
    wait_state(voice, "ready")
    assert [(text, args.lang) for text, args in engine.calls] == list(PRELOAD)
    assert engine.loads == 1
    assert completed(voice, voice.submit("Un momento.", ES))["cached"]
    assert len(engine.calls) == len(PRELOAD)


def test_load_failure_is_reported_and_releases_partial_engine(make_voice):
    engine = RecordingEngine(fail_load=True)
    voice = make_voice(engine)
    for text in ("Hello", "Hola"):
        view = completed(voice, voice.submit(text, ES), "error")
        assert view["error"]["code"] == "voice_load_failed"
    assert voice.health()["state"] == "error"
    assert not voice.health()["loaded"]
    assert engine.loads == engine.closes == 1


def test_inference_failure_keeps_the_resident_engine_for_the_next_job(make_voice):
    engine = RecordingEngine(fail_synth=True)
    voice = make_voice(engine)
    failed = completed(voice, voice.submit("Un momento.", ES), "error")
    assert failed["error"]["code"] == "voice_synthesis_failed"
    assert voice.health()["state"] == "error"
    assert voice.health()["loaded"]
    engine.fail_synth = False
    completed(voice, voice.submit("Un momento.", ES))
    assert voice.health()["state"] == "ready"
    assert voice.health()["error"] is None
    assert engine.loads == 1


@pytest.mark.parametrize("drain", [False, True])
def test_shutdown_cancels_or_drains_and_joins_worker(make_voice, drain):
    engine = RecordingEngine(hold=True)
    voice = make_voice(engine)
    first = voice.submit("Active", ES)
    assert engine.speaking.wait(1)
    pending = voice.submit("Pending", ES)
    if drain:
        engine.may_speak.set()
    voice.close(drain=drain)
    state = "succeeded" if drain else "cancelled"
    completed(voice, first, state)
    completed(voice, pending, state)
    assert engine.closes == 1
    assert not engine.threads[0].is_alive()
    assert voice.health()["queue_length"] == 0
    with pytest.raises(VoiceError) as caught:
        voice.submit("Late", ES)
    assert caught.value.code == "voice_stopping"


def test_slow_engine_starts_stream_early_and_never_starves_playback(make_voice):
    voice = make_voice(ToneVoiceEngine(rtf=1.65))
    text = " ".join(f"Step {n:02}." for n in range(12))
    job = voice.submit(text, VoiceSettings("default", "en", 1.0))

    async def consume():
        packets = []
        async for raw in voice_events(voice, job):
            packets.append((monotonic(), json.loads(raw)))
        return packets

    packets = asyncio.run(consume())
    start_at, start = packets[0]
    done_at, end = packets[-1]
    assert start["type"] == "start"
    assert start["version"] == VERSION
    assert end["type"] == "end"
    assert end["state"] == "succeeded"
    assert end["rtf"] > 1
    assert voice.health()["degraded"]
    assert voice.health()["warnings"][0]["code"] == "voice_slower_than_realtime"
    rate = start["sample_rate"]
    assert rate == ToneVoiceEngine.sample_rate
    buffered = start["buffer_frames"] / rate
    target = start["buffer_target_ms"] / 1000
    duration = end["duration_s"]
    assert 0 < buffered < target
    assert done_at - start_at > 0.2
    position = 0
    combined = bytearray()
    # The client waits for the advisory playback target while transport keeps sending PCM.
    play_at = next((when for when, packet in packets[1:-1]
                    if (packet["offset_frames"] + packet["frames"]) / rate >= target), done_at)
    for when, packet in packets[1:-1]:
        assert packet["type"] == "audio"
        assert packet["offset_frames"] == position
        assert when <= play_at + position / rate
        position += packet["frames"]
        combined.extend(b64decode(packet["data_base64"]))
    assert position == round(duration * rate)
    with wave.open(BytesIO(Path(end["path"]).read_bytes()), "rb") as audio:
        assert audio.readframes(audio.getnframes()) == combined


def test_slow_detection_uses_smaller_chunks_for_remaining_text(make_voice):
    class ShortClips(RecordingEngine):
        def synthesize(self, text, settings, stop):
            self.calls.append((text, settings))
            if stop.wait(0.06):
                raise VoiceStopped()
            return bytes(8_000 * 2 // 50)

    engine = ShortClips()
    voice = make_voice(engine)
    text = " ".join(f"word{i}" for i in range(60))
    job = voice.submit(text, ES)
    view = completed(voice, job)
    lengths = [len(chunk) for chunk, _ in engine.calls]
    assert view["rtf"] > 1
    assert lengths[0] > 80
    assert all(length <= 80 for length in lengths[1:])
    assert " ".join(chunk for chunk, _ in engine.calls) == job.text

def test_versioned_routes_and_family_mcp_tools(make_voice, tmp_path, monkeypatch):
    from urllib.parse import urlsplit

    from fastapi.testclient import TestClient
    from mcp.shared.memory import create_connected_server_and_client_session

    from boltagon_hoard.hoard_link import bridge as transport
    from boltagon_hoard.main import create_app
    from boltagon_hoard.mcp import _DisplayNameBridge

    token_file = tmp_path / "mcp-token"
    monkeypatch.delenv("CYRANO_TOKEN", raising=False)
    monkeypatch.delenv("CYRANO_TOKEN_FILE", raising=False)
    origin = "http://127.0.0.1:59446"
    engine = RecordingEngine(hold=True)
    voice = make_voice(engine)
    app = create_app(port=59446, data_dir=tmp_path, resident_voice=voice)
    bridge = _DisplayNameBridge(
        app="boltagon", service="cyrano-hoard", package="boltagon_hoard", default_port=59446,
        base_url=origin, token_file=token_file, autostart=False,
    )
    monkeypatch.setattr(bridge, "start_app", lambda: pytest.fail("MCP must not start a service"))
    with TestClient(app, base_url=origin) as client:
        assert client.get("/api/health").json()["tts"]["state"] == "cold"
        current = client.get("/boltagon-voice.js")
        legacy = client.get("/cyrano-voice.js")
        assert current.status_code == legacy.status_code == 200
        assert current.content == legacy.content

        def get(url, timeout):
            assert url == origin + "/api/agent/tools"
            return client.get(urlsplit(url).path).json()

        async def post(url, payload, headers, timeout, *_):
            assert url == origin + "/api/agent/call"
            response = await asyncio.to_thread(client.post, urlsplit(url).path, json=payload, headers=headers)
            return response.status_code, response.json(), response.text

        monkeypatch.setattr(transport, "_get_blocking", get)
        monkeypatch.setattr(transport, "_post", post)

        async def exercise():
            async with create_connected_server_and_client_session(bridge.build_server()) as session:
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert {"voice_speak", "voice_status", "voice_cancel", "audio_capabilities"} <= names

                async def call(name, args, *, error=False):
                    reply = await session.call_tool(name, {"version": VERSION, **args})
                    assert bool(reply.isError) == error
                    return reply.structuredContent

                capabilities = await session.call_tool("audio_capabilities", {})
                assert not capabilities.isError
                assert capabilities.structuredContent == client.get("/.well-known/audio-capabilities.json").json()
                assert (await call("voice_status", {}))["state"] == "cold"
                unknown = await call("voice_speak", {"text": "Hola", "engine": "other"}, error=True)
                assert unknown["code"] == "voice_engine_unavailable"
                assert unknown["details"]["message_es"]
                first = await call("voice_speak", {"text": "Hola.", "lang": "es"})
                assert await asyncio.to_thread(engine.speaking.wait, 1)
                second = await call("voice_speak", {"text": "Hello.", "lang": "en-GB"})
                assert second["undo_token"] == second["job_id"]
                assert (await call("voice_status", {"job_id": second["job_id"]}))["queue_length"] == 1
                cancelled = await call("voice_cancel", {"undo_token": second["undo_token"]})
                assert cancelled["state"] == "cancelled"
                engine.may_speak.set()
                final = await call("voice_speak", {"text": "Hola.", "lang": "es-ES", "wait": True})
                assert final["cached"] and final["state"] == "succeeded"
                return first, second, final

        first, second, final = asyncio.run(exercise())
        assert final["engine_id"] == "test"
        assert final["via"] == "boltagon"
        assert final["bytes"] == len(client.get(final["audio_url"]).content)
        stream = client.get(first["stream_url"])
        assert stream.headers["content-type"].startswith("application/x-ndjson")
        events = [json.loads(line) for line in stream.iter_lines()]
        assert events[0]["type"] == "start"
        assert events[-1]["path"] == final["path"]
        rejected = client.get(second["audio_url"])
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["code"] == "voice_cancelled"
        invalid = client.post("/api/voice/speak", json={"text": "Hello", "version": "unknown"})
        assert invalid.status_code == 422
        assert invalid.json()["detail"]["details"]["message_es"] == "Solicitud de voz no válida."
    assert engine.calls == [("Hola.", ES)]
    assert voice.health()["state"] == "closed"
    assert engine.closes == 1

def test_application_uses_qwen_by_default_and_respects_explicit_off(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from boltagon_hoard.main import create_app

    monkeypatch.delenv("CYRANO_TTS_ENGINE", raising=False)
    monkeypatch.delenv("CYRANO_TTS_PREWARM", raising=False)
    origin = "http://127.0.0.1:59446"
    with TestClient(create_app(port=59446, data_dir=tmp_path), base_url=origin) as client:
        status = client.get("/api/voice/status").json()
        assert status["engine_id"] == "qwen3-tts"
        assert status["state"] == "no_hub"
        assert client.post("/api/voice/speak", json={"text": "Hola"}).json()["detail"]["code"] == "no_hub"

    monkeypatch.setenv("CYRANO_TTS_ENGINE", "off")
    with TestClient(create_app(port=59446, data_dir=tmp_path), base_url=origin) as client:
        assert client.get("/api/voice/status").json()["state"] == "disabled"
        response = client.post("/api/voice/speak", json={"text": "Hola"})
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["code"] == "voice_disabled"
        assert detail["details"]["message_es"] == "No hay un motor de voz configurado."
        assert not (tmp_path / "voice-cache").exists()


def test_application_can_prewarm_and_preload_the_silence_double(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from boltagon_hoard.main import create_app

    cache = tmp_path / "configured-voice-cache"
    for name, value in {
        "ENGINE": "tone-double", "PREWARM": "1", "PRELOAD": "1", "DOUBLE_RTF": "0",
        "DOUBLE_DELAY_S": "0", "DOUBLE_SILENCE": "1", "CACHE_DIR": str(cache), "QUEUE_LIMIT": "3",
    }.items():
        monkeypatch.setenv("CYRANO_TTS_" + name, value)
    with TestClient(create_app(data_dir=tmp_path), base_url="http://127.0.0.1:5253") as client:
        response = client.post("/api/voice/speak", json={"text": "One moment.", "lang": "en", "wait": True})
        assert response.status_code == 200
        result = response.json()
        assert result["state"] == "succeeded" and result["cached"]
        assert Path(result["path"]).parent == cache
        health = client.get("/api/voice/status").json()
        assert health["loaded"] and health["engine_id"] == "tone-double"
        assert health["queue_limit"] == 3
        with wave.open(result["path"], "rb") as audio:
            assert audio.readframes(audio.getnframes()).strip(b"\0") == b""


@pytest.mark.parametrize("drain", [False, True])
def test_graceful_signal_reaches_voice_before_server_waits_for_streams(make_voice, tmp_path, monkeypatch, drain):
    import signal

    import uvicorn
    from fastapi.testclient import TestClient

    from boltagon_hoard.__main__ import _serve
    from boltagon_hoard.main import create_app

    monkeypatch.setenv("CYRANO_TTS_DRAIN_ON_CLOSE", "1" if drain else "0")
    engine = RecordingEngine(hold=True)
    voice = make_voice(engine)
    app = create_app(port=59446, data_dir=tmp_path, resident_voice=voice)

    def receive_signal(server):
        server.handle_exit(signal.SIGTERM, None)
        assert server.should_exit
        if drain:
            assert voice.view(pending)["state"] == "queued"
            server.handle_exit(signal.SIGINT, None)
        completed(voice, active, "cancelled")
        completed(voice, pending, "cancelled")

    monkeypatch.setattr(uvicorn.Server, "run", receive_signal)
    with TestClient(app, base_url="http://127.0.0.1:59446"):
        active = voice.submit("Active", ES)
        assert engine.speaking.wait(1)
        pending = voice.submit("Pending", ES)
        _serve(app, host="127.0.0.1", port=59446)
    assert voice.health()["state"] == "closed"
    assert engine.closes == 1
