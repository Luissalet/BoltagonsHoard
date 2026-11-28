import json
import sys
import wave
from io import BytesIO
from threading import Event, current_thread
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import hub_client, qwen_voice
from boltagon_hoard.hub_client import HubClient
from boltagon_hoard.main import create_app
from boltagon_hoard.qwen_voice import QwenConfig, QwenVoiceEngine, WARM_TEXT, cuda_ordinal
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import VoiceReference, VoiceSettings

GPU_UUID = "GPU-00112233-4455-6677-8899-aabbccddeeff"


@pytest.fixture
def profile(tmp_path, monkeypatch):
    model = tmp_path / "model"
    tokenizer = model / "speech_tokenizer"
    tokenizer.mkdir(parents=True)
    (model / "model.safetensors").write_bytes(b"model double")
    (tokenizer / "model.safetensors").write_bytes(b"tokenizer double")
    reference = tmp_path / "voice.wav"
    reference.write_bytes(b"audio double")
    env = {
        "QWEN_MODEL_DIR": str(model),
        "QWEN_REFERENCE_WAV": str(reference),
        "QWEN_REFERENCE_TEXT": "Texto de ejemplo.",
        "QWEN_GPU": "2",
        "QWEN_VRAM_MB": "4096",
        "CACHE_DIR": str(tmp_path / "voice-cache"),
        "PRELOAD": "0",
    }
    for name, value in env.items():
        monkeypatch.setenv("CYRANO_TTS_" + name, value)
    monkeypatch.delenv("CYRANO_TTS_ENGINE", raising=False)
    monkeypatch.delenv("CYRANO_TTS_PREWARM", raising=False)
    monkeypatch.delenv("CYRANO_TTS_CUDA_DEVICE_UUID", raising=False)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    return QwenConfig.from_env()


def test_selection_and_voice_cache_are_shared_but_outputs_have_engine_namespaces(profile, tmp_path, monkeypatch):
    monkeypatch.setenv("CYRANO_TTS_PREWARM", "0")
    monkeypatch.setitem(sys.modules, "torch", None)
    hub = SimpleNamespace(available=True)
    qwen = ResidentVoice.from_env(tmp_path, hub_client=hub)
    opts = VoiceSettings("default", "es-ES", 1.0)
    try:
        qwen.start()
        assert qwen.health()["state"] == "cold"
        assert qwen.sample_rate == 24_000
        monkeypatch.setenv("CYRANO_TTS_ENGINE", "voxcpm2")
        monkeypatch.setenv("CYRANO_TTS_VOX_MODEL_DIR", str(profile.model_dir))
        monkeypatch.setenv("CYRANO_TTS_VOX_REFERENCE_WAV", str(profile.reference_wav))
        monkeypatch.setenv("CYRANO_TTS_VOX_REFERENCE_TEXT", profile.reference_text)
        vox = ResidentVoice.from_env(tmp_path, hub_client=hub)
        try:
            assert vox.cache.folder == qwen.cache.folder
            assert vox.engine_id == "voxcpm2"
            assert vox.sample_rate == 48_000
            assert vox.cache.path("Hola", opts) != qwen.cache.path("Hola", opts)
        finally:
            vox.close()
    finally:
        qwen.close()


@pytest.mark.parametrize(("gpu", "mask", "ordinal"), [(2, "2", 0), (1, "0,1", 1), (1, "1", 0), (2, None, 2)])
def test_configured_gpu_is_mapped_to_cuda_ordinal(gpu, mask, ordinal):
    assert cuda_ordinal(gpu, mask) == ordinal


@pytest.mark.parametrize("expected", [None, "aabbccdd-1122-3344-5566-778899aabbcc"])
def test_uuid_mask_requires_matching_expected_gpu(expected, monkeypatch):
    if expected is None:
        monkeypatch.delenv("CYRANO_TTS_EXPECTED_GPU_UUID", raising=False)
    else:
        monkeypatch.setenv("CYRANO_TTS_EXPECTED_GPU_UUID", expected)
    with pytest.raises(RuntimeError, match="matching expected GPU UUID"):
        cuda_ordinal(2, GPU_UUID)


def test_voice_only_uuid_uses_the_matching_hub_slot_and_local_ordinal_zero(profile, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1")
    monkeypatch.setenv("CYRANO_TTS_CUDA_DEVICE_UUID", GPU_UUID)
    monkeypatch.setenv("CYRANO_TTS_EXPECTED_GPU_UUID", GPU_UUID[4:])
    calls = []

    def probe(args, **options):
        calls.append(args)
        return SimpleNamespace(stdout=f"0, {GPU_UUID}\n", stderr="")

    monkeypatch.setattr(qwen_voice, "run_hidden", probe)
    config = QwenConfig.from_env()
    assert config.gpu == 0
    assert calls[0][1:3] == [f"--id={GPU_UUID}", "--query-gpu=index,uuid"]
    assert cuda_ordinal(config.gpu, qwen_voice.qwen_cuda_mask()) == 0


@pytest.mark.parametrize("rows", ["", "1, GPU-mismatch", f"0, {GPU_UUID}\n1, {GPU_UUID}"])
def test_uuid_lease_probe_refuses_missing_mismatched_or_multiple_devices(profile, rows, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", GPU_UUID)
    monkeypatch.setenv("CYRANO_TTS_EXPECTED_GPU_UUID", GPU_UUID)
    monkeypatch.setattr(qwen_voice, "run_hidden", lambda *args, **kwargs: SimpleNamespace(stdout=rows, stderr=""))
    with pytest.raises(RuntimeError, match="Hub lease index"):
        QwenConfig.from_env()


@pytest.mark.parametrize("mask", ["0", "1", "2,2", "", "GPU-uuid"])
def test_mask_mismatch_fails_before_reservation_or_torch(profile, mask, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", mask)
    hub = SimpleNamespace(available=True, reserve=lambda **kwargs: pytest.fail("GPU admission reached"))
    voice = QwenVoiceEngine(profile, hub_client=hub)
    with pytest.raises(RuntimeError, match="CUDA_VISIBLE_DEVICES"):
        voice.load(Event())


def test_default_prewarm_executes_one_request_and_shared_routes_serve_qwen_pcm(profile, tmp_path, monkeypatch):
    from boltagon_hoard import voice as voice_module

    class InferenceDouble(QwenVoiceEngine):
        """Run the adapter against the in-memory module doubles in this test."""

        def __init__(self, python, *, config, hub_client, **_):
            super().__init__(config, hub_client=hub_client)

        def process_status(self):
            return {"state": "ready", "pid": None}

    monkeypatch.setattr(voice_module, "ProcessVoiceEngine", InferenceDouble)
    np = pytest.importorskip("numpy")
    warm_started = Event()
    warm_allowed = Event()
    calls, events, threads = [], [], []
    source = np.tile(np.array([0.0, 0.25, 0.5, -0.25], dtype="float32"), 3_000)

    def infer(**kwargs):
        calls.append(kwargs)
        threads.append(current_thread())
        if kwargs["text"] == WARM_TEXT:
            warm_started.set()
            if not warm_allowed.wait(4):
                raise RuntimeError("Test warm-up was never released")
        yield source, 24_000, {}
        yield source, 24_000, {}

    def load(path, **kwargs):
        threads.append(current_thread())
        events.append(("load", path, kwargs))
        return SimpleNamespace(generate_voice_clone_streaming=infer)

    def admit(**kwargs):
        events.append(("lease", kwargs))
        return SimpleNamespace(acquire=lambda: SimpleNamespace(
            via="hub", gpu=2, state="granted", release=lambda: events.append(("release",)),
        ))

    cuda = SimpleNamespace(
        device_count=lambda: 1, set_device=lambda ordinal: events.append(("device", ordinal)),
        is_initialized=lambda: True, empty_cache=lambda: events.append(("empty",)),
    )
    monkeypatch.setattr(hub_client, "lease", admit)
    hub = HubClient("http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda, bfloat16="bf16"))
    monkeypatch.setitem(sys.modules, "faster_qwen3_tts", SimpleNamespace(
        FasterQwen3TTS=SimpleNamespace(from_pretrained=load),
    ))

    class Recognizer:
        enabled, gpu = True, None

        def recognize(self, content, *, language, prompt, hotwords, **_):
            assert content.startswith(b"RIFF") and language == "en" and not prompt and not hotwords
            return next(expected), language, 1.0

        def close(self):
            pass

    expected = iter(("First stop.", "Second stop."))
    folder = tmp_path / "app"
    app = create_app(port=59446, data_dir=folder, hub_client=hub,
                     transcriber=lambda *args, **kwargs: None, resident_stt=Recognizer())
    with TestClient(app, base_url="http://127.0.0.1:59446") as client:
        assert warm_started.wait(2)
        assert client.get("/api/voice/status").json()["state"] == "loading"
        warm_allowed.set()
        call = {
            "name": "voice_speak",
            "arguments": {"text": "First stop. Second stop.", "lang": "en-GB", "wait": True},
        }
        token = (folder / "mcp-token").read_text(encoding="ascii").strip()
        reply = client.post("/api/agent/call", json=call, headers={"Authorization": f"Bearer {token}"})
        assert reply.status_code == 200, reply.text
        job = reply.json()
        assert job["engine_id"] == "qwen3-tts" and job["version"] == "cyrano.voice/v0"
        assert job["state"] == "succeeded" and job["cached"] is False
        from_cache = client.post("/api/voice/speak", json={"text": " First  stop.  Second stop. ", "lang": "en-GB", "wait": True})
        assert from_cache.json()["cached"] and from_cache.json()["path"] == job["path"]
        for changed, expected in (
            ({"voice": "second-voice"}, "voice_unknown"),
            ({"engine": "voxcpm2"}, "voice_engine_unavailable"),
        ):
            denied = client.post("/api/voice/speak", json={"text": "Same conversation.", **changed})
            assert denied.json()["detail"]["code"] == expected

        frames = [json.loads(line) for line in client.get(job["stream_url"]).iter_lines()]
        assert frames[0]["type"] == "start" and frames[0]["sample_rate"] == 24_000
        assert sum(frame.get("frames", 0) for frame in frames) == 48_000
        with wave.open(BytesIO(client.get(job["audio_url"]).content), "rb") as audio:
            assert (audio.getframerate(), audio.getnframes()) == (24_000, 48_000)
        assert client.get("/api/voice/status").json()["state"] == "ready"

    assert [call["text"] for call in calls] == [WARM_TEXT, "First stop.", "Second stop."]
    assert [call["language"] for call in calls] == ["Spanish", "English", "English"]
    assert all(call["ref_text"] == profile.reference_text and call["chunk_size"] == 4 for call in calls)
    assert len(set(threads)) == 1
    assert events[0][1]["gpu"] == 2 and events[0][1]["vram_mb"] == 4096
    assert events[0][1]["hub_url"] == hub.url and events[0][1]["autostart"] is False
    assert events[1] == ("device", 0)
    assert events[2] == ("load", str(profile.model_dir), {
        "device": "cuda:0", "dtype": "bf16", "attn_implementation": "sdpa", "local_files_only": True,
    })
    assert events[-2:] == [("empty",), ("release",)]


def test_profile_generation_removes_its_prompt_after_decoding(profile, tmp_path, monkeypatch):
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    reference = VoiceReference("synthetic", tmp_path / "profile.wav", "Synthetic reference.", tmp_path / "cache")
    profile_key = (str(reference.wav), reference.transcript, False, True)
    prompts = {default_key: object()}

    def infer(**kwargs):
        assert kwargs["language"] == "English"
        assert kwargs["ref_audio"] == str(reference.wav)
        assert kwargs["ref_text"] == reference.transcript
        prompts[profile_key] = object()
        yield [0.1], 24_000, {}

    engine = QwenVoiceEngine(profile)
    engine._model = SimpleNamespace(generate_voice_clone_streaming=infer, _voice_prompt_cache=prompts)
    monkeypatch.setattr("boltagon_hoard.qwen_voice.pcm16le", lambda samples: b"\x34\x12")
    assert engine.synthesize("Hello.", VoiceSettings("profile:synthetic", "en", 1.0, reference), Event()) == b"\x34\x12"
    assert set(prompts) == {default_key}


def test_prompt_and_tokenizer_changes_invalidate_cached_audio(profile):
    first = profile.cache_revision()
    different_words = QwenConfig(profile.model_dir, profile.reference_wav, "Texto nuevo.")
    assert different_words.cache_revision() != first
    (profile.model_dir / "speech_tokenizer/model.safetensors").write_bytes(b"new tokenizer")
    assert profile.cache_revision() != first
