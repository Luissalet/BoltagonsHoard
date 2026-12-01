from subprocess import TimeoutExpired
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace

import pytest

from fastapi.testclient import TestClient

from boltagon_hoard import qwen_voice
from boltagon_hoard.contract import VERSION
from boltagon_hoard.hoard_link import _hubclient
from boltagon_hoard.hoard_link import lease as lease_factory
from boltagon_hoard.hub_client import HubClient
from boltagon_hoard.main import create_app
from boltagon_hoard.qwen_voice import QwenConfig
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import VoiceLeaseUnavailable, VoiceWorkerUnavailable, reserve_voice_gpu
from boltagon_hoard.voice_process import ProcessVoiceEngine


class ChildDouble:
    pid = 12345
    stdout = None

    def __init__(self):
        self.exited = Event()
        self.killed = False

    def poll(self):
        return 1 if self.exited.is_set() else None

    def wait(self, timeout=None):
        if not self.exited.wait(timeout):
            raise TimeoutExpired("synthetic child", timeout)
        return self.poll()

    def kill(self):
        self.killed = True
        self.exited.set()


def test_reaped_lease_invalidates_resident_child(monkeypatch, tmp_path):
    held = lease_factory(4096, gpu=2, autostart=False)
    monkeypatch.setattr(_hubclient, "hub_up", lambda url: True)
    monkeypatch.setattr(held, "_renew_every", lambda: 0.01)
    replies = []
    allow_renewal = Event()

    def post(path, body, timeout=10):
        replies.append(path)
        if path.endswith("/request"):
            return 200, {"lease_id": "fake-lease", "state": "granted", "gpu": 2}
        if path.endswith("/renew"):
            assert allow_renewal.wait(5)
            return 404, {"lease_id": "fake-lease"}
        return 200, {"ok": True}

    monkeypatch.setattr(held, "_post", post)
    config = QwenConfig(tmp_path, tmp_path / "fake.wav", "Synthetic reference")
    child = ProcessVoiceEngine(
        tmp_path / "unused-python", engine_id="qwen3-tts", sample_rate=24000,
        config=config, gpu=2, hub_client=HubClient("http://127.0.0.1:1"),
        load_timeout=1, call_timeout=1,
    )
    assert held.acquire() is held
    renewer = held._thread
    process = ChildDouble()
    child._held = held
    child._process = process
    child._child_pid = process.pid
    resident = ResidentVoice(tmp_path / "cache", factory=lambda: child, engine_id="qwen3-tts")
    resident._engine = child
    watcher = Thread(target=child._watch, daemon=True)
    watcher.start()
    try:
        assert resident.health()["loaded"]
        allow_renewal.set()
        renewer.join(3)
        assert not renewer.is_alive()
        assert replies == ["/api/lease/request", "/api/lease/renew"]
        assert not resident.health()["loaded"], "A reaped reservation left the voice child ready"
        watcher.join(3)
        assert not watcher.is_alive()
        assert process.killed
        assert resident.health()["child"]["pid"] is None
        child._replies.put({"ok": True, "request_id": 1})
        with pytest.raises(VoiceWorkerUnavailable, match="worker_lease_lost"):
            child._receive(None, monotonic() + 1, request_id=1)
    finally:
        allow_renewal.set()
        process.exited.set()
        watcher.join(3)


def test_failed_wait_releases_known_queued_lease(monkeypatch):
    held = lease_factory(4096, gpu=2, autostart=False, timeout_s=2)
    monkeypatch.setattr(_hubclient, "hub_up", lambda url: True)
    monkeypatch.setitem(held._fallback.__func__.__globals__, "gpu_free_mb", lambda: [])
    released = []

    def post(path, body, timeout=10):
        if path.endswith("/release"):
            released.append(body["lease_id"])
            return 200, {"ok": True}
        if body.get("lease_id"):
            return None, None
        return 200, {"lease_id": "fake-queued", "state": "queued", "gpu": 2}

    monkeypatch.setattr(held, "_post", post)
    hub = SimpleNamespace(reserve=lambda **options: held)
    with pytest.raises(VoiceLeaseUnavailable):
        reserve_voice_gpu(4096, gpu=2, hub_client=hub)
    assert released == ["fake-queued"]


@pytest.mark.parametrize("reason", ["different", "missing", "inventory"])
def test_bad_expected_gpu_uuid_is_reported_as_voice_configuration(monkeypatch, tmp_path, reason):
    monkeypatch.setenv("BOLTAGON_TTS_ENGINE", "qwen3-tts")
    monkeypatch.setenv("BOLTAGON_TTS_QWEN_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("BOLTAGON_TTS_QWEN_REFERENCE_WAV", str(tmp_path / "fake.wav"))
    monkeypatch.setenv("BOLTAGON_TTS_QWEN_REFERENCE_TEXT", "Synthetic reference")
    gpu = "GPU-12345678-1234-1234-1234-123456789abc"
    monkeypatch.setenv("BOLTAGON_TTS_CUDA_DEVICE_UUID", gpu)
    expected = {"different": "GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "missing": "", "inventory": gpu}
    monkeypatch.setenv("BOLTAGON_TTS_EXPECTED_GPU_UUID", expected[reason])

    def inventory(*args, **kwargs):
        assert reason == "inventory"
        raise FileNotFoundError("Synthetic inventory unavailable")

    monkeypatch.setattr(qwen_voice, "run_hidden", inventory)
    hub = HubClient("http://127.0.0.1:1")
    app = create_app(port=59446, data_dir=tmp_path, transcriber=lambda *args: None, hub_client=hub)
    client = TestClient(app, base_url="http://127.0.0.1:59446")
    health = client.get("/api/voice/status").json()
    assert health["state"] == "error"
    assert health["error"]["code"] == "voice_config_invalid"
    assert health["error"]["cause"]["code"] == "invalid_settings"
    assert client.post("/api/dictation/understand", json={"version": VERSION, "text": "Hola."}).status_code == 200


def test_idle_worker_drops_last_personal_reference(monkeypatch):
    from io import BytesIO
    from tempfile import TemporaryFile
    from weakref import ref

    from boltagon_hoard import voice_engine, voice_worker

    received = []
    observed_idle = []
    queue_state = {}
    original_reference = voice_engine.VoiceReference

    def track_reference(**fields):
        reference = original_reference(**fields)
        received.append(ref(reference))
        return reference

    class Requests:
        def get(self):
            if received:
                observed_idle.append(received[0]() is not None)
                return {"op": "close"}, voice_worker.Event()
            stop = voice_worker.Event()
            queue_state["stops"][1] = stop
            return {
                "op": "synthesize", "request_id": 1, "engine_stream": True,
                "settings": {
                    "voice": "profile:fake", "lang": "es-ES", "speed": 1.0,
                    "reference": {
                        "profile_id": "fake", "wav": "fake.wav", "transcript": "Synthetic reference",
                        "cache_dir": "fake-cache",
                    },
                },
            }, stop

    def fake_thread(*, args, **kwargs):
        queue_state["stops"] = args[2]
        return SimpleNamespace(start=lambda: None)

    def synthetic_blocks(*args):
        yield bytes(2)

    monkeypatch.setattr(voice_engine, "VoiceReference", track_reference)
    monkeypatch.setattr(voice_worker, "join_voice_job", lambda *args: None)
    monkeypatch.setattr(voice_worker, "hide_windows_helpers", lambda: None)
    monkeypatch.setattr(voice_worker, "import_module", lambda name: None)
    monkeypatch.setattr(voice_worker, "os", SimpleNamespace(
        fdopen=lambda *args, **kwargs: BytesIO(), dup=lambda fd: fd, dup2=lambda *args: None, getpid=lambda: 1,
    ))
    monkeypatch.setattr(voice_worker, "read_message", lambda *args: {"op": "load", "engine": "qwen3-tts"})
    monkeypatch.setattr(voice_worker, "Queue", Requests)
    monkeypatch.setattr(voice_worker, "Thread", fake_thread)
    monkeypatch.setattr(voice_worker, "engine_from_request", lambda request: SimpleNamespace(
        sample_rate=24000, load_reserved=lambda stop: None, close=lambda: None,
    ))
    monkeypatch.setattr(voice_worker, "synthesis_blocks", synthetic_blocks)
    monkeypatch.setattr(voice_worker, "resident_memory", lambda engine: {})

    # The OS double ignores descriptor identity. A real descriptor also works under pytest capture.
    with TemporaryFile(mode="w+b") as descriptor:
        monkeypatch.setattr(voice_worker, "sys", SimpleNamespace(
            stdin=descriptor, stdout=descriptor, stderr=descriptor,
        ))
        assert voice_worker.main("unused", 1) == 0
    assert observed_idle == [False]


def test_ipc_reader_drops_queued_message_before_waiting_for_more(monkeypatch):
    from io import BytesIO
    from threading import Lock
    from weakref import ref

    from boltagon_hoard import voice_worker

    class Message(dict):
        pass

    class Requests:
        def put(self, item):
            pass

    observed_idle = []
    references = []

    def next_message(source, limit):
        if references:
            observed_idle.append(references[0]() is not None)
            return {"op": "close"}
        message = Message(op="synthesize", request_id=1, settings={"reference": "synthetic"})
        references.append(ref(message))
        return message

    monkeypatch.setattr(voice_worker, "read_message", next_message)
    voice_worker.read_requests(BytesIO(), Requests(), {}, Lock(), 4096)
    assert observed_idle == [False]
