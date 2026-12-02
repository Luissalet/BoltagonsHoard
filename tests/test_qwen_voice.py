import hashlib
import json
import os
import sys
import time
import wave
from io import BytesIO
from pathlib import Path
from threading import Event, Lock, Semaphore, current_thread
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


def _prompt_engine(profile, monkeypatch, prompts, calls):
    def infer(**kwargs):
        calls.append(kwargs["ref_audio"])
        prompts.setdefault((kwargs["ref_audio"], kwargs["ref_text"], False, True), object())
        yield [0.1], 24_000, {}

    engine = QwenVoiceEngine(profile)
    engine._model = SimpleNamespace(generate_voice_clone_streaming=infer, _voice_prompt_cache=prompts)
    monkeypatch.setattr("boltagon_hoard.qwen_voice.pcm16le", lambda samples: b"\x34\x12")
    return engine


def _copy_key(reference):
    """The model reads a personal reference from a copy named by the content it had when the reply began."""
    signature = hashlib.sha256(reference.wav.read_bytes()).hexdigest()
    return str(reference.cache_dir / "prompt" / f"{signature}.wav"), reference.transcript, False, True


def _speak(engine, reference):
    profile_id = "default" if reference is None else "profile:" + reference.profile_id
    return engine.synthesize("Hello.", VoiceSettings(profile_id, "en", 1.0, reference), Event())


def test_personal_prompt_stays_resident_for_its_profile_and_only_one_is_kept(profile, tmp_path, monkeypatch):
    """Whole contract of the resident prompt: reused by the same profile, kept across the default voice, replaced
    by another profile, dropped when its reference changes or vanishes, when it expires and when the engine
    closes. The default prompt is never dropped."""
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    refs = {}
    for name in ("a", "b"):
        (tmp_path / f"{name}.wav").write_bytes(b"synthetic " + name.encode())
        refs[name] = VoiceReference(name, tmp_path / f"{name}.wav", f"Synthetic {name}.", tmp_path / "cache")
    key = {name: _copy_key(ref) for name, ref in refs.items()}
    prompts, calls = {default_key: object()}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)

    _speak(engine, refs["a"])
    first = prompts[key["a"]]
    assert set(prompts) == {default_key, key["a"]}  # resident after the reply
    assert Path(key["a"][0]).read_bytes() == b"synthetic a"  # the model read a copy of that content
    _speak(engine, None)
    _speak(engine, refs["a"])
    assert prompts[key["a"]] is first  # the same profile reuses its prepared prompt
    _speak(engine, refs["b"])
    assert set(prompts) == {default_key, key["b"]}  # one personal prompt at a time
    assert not Path(key["a"][0]).exists()  # and one copy
    refs["b"].wav.write_bytes(b"re-recorded reference")  # a new recording of the same profile
    _speak(engine, refs["b"])
    rerecorded = _copy_key(refs["b"])
    assert set(prompts) == {default_key, rerecorded} and not Path(key["b"][0]).exists()
    refs["b"].wav.write_bytes(b"another recording, longer")
    _speak(engine, None)  # the default voice never reads the personal file: the change is noticed by the profile
    _speak(engine, refs["b"])
    assert rerecorded not in prompts  # changed under the resident prompt: dropped at its next use
    assert set(prompts) == {default_key, _copy_key(refs["b"])}
    engine.close()
    assert set(prompts) == {default_key}
    assert not list((tmp_path / "cache" / "prompt").iterdir())  # no copy outlives the resident prompt


@pytest.mark.parametrize("ending", ["expired", "deleted"])
def test_idle_engine_drops_the_personal_prompt_on_its_own(profile, tmp_path, monkeypatch, ending):
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_SECONDS", 0.2 if ending == "expired" else 60)
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 0.02)
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts, calls = {default_key: object()}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    _speak(engine, reference)
    assert len(prompts) == 2
    if ending == "deleted":
        wav.unlink()  # the profile was deleted or replaced: no one speaks, the prompt still goes
    deadline = time.monotonic() + 3
    while len(prompts) == 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert set(prompts) == {default_key}
    assert engine._sweeper is None or not engine._sweeper[0].is_alive() or engine._personal is None
    while list((tmp_path / "cache" / "prompt").glob("*.wav")) and time.monotonic() < deadline:
        time.sleep(0.02)  # the prompt is dropped and its copy removed under one lock this test does not take
    assert not list((tmp_path / "cache" / "prompt").glob("*.wav"))


def test_a_replaced_reference_with_the_same_size_and_time_is_not_reused(profile, tmp_path, monkeypatch):
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic voice A")
    stamp = wav.stat()
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts, calls = {default_key: object()}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    first = _copy_key(reference)
    _speak(engine, reference)
    wav.write_bytes(b"synthetic voice B")  # same length, other content
    os.utime(wav, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))  # and the same date
    _speak(engine, reference)
    assert set(prompts) == {default_key, _copy_key(reference)} and first not in prompts


def test_a_deleted_profile_leaves_memory_while_the_default_voice_keeps_speaking(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 0.02)
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts, calls = {default_key: object()}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    _speak(engine, reference)
    with engine._personal_lock:
        engine._speaking[default_key] = 1  # a default-voice reply is in progress the whole time
    wav.unlink()
    deadline = time.monotonic() + 3
    while len(prompts) == 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert set(prompts) == {default_key}


def test_close_ends_the_sweeper_at_once(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 30)
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts, calls = {default_key: object()}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    _speak(engine, reference)
    sweeper = engine._sweeper[0]
    assert sweeper is not None and sweeper.is_alive()
    engine.close()
    sweeper.join(1)
    assert not sweeper.is_alive() and set(prompts) == {default_key}


def test_a_reference_that_changes_while_speaking_is_never_kept(profile, tmp_path, monkeypatch):
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts = {default_key: object()}

    def infer(**kwargs):
        prompts[(kwargs["ref_audio"], kwargs["ref_text"], False, True)] = object()
        wav.write_bytes(b"replaced while speaking")
        yield [0.1], 24_000, {}

    engine = QwenVoiceEngine(profile)
    engine._model = SimpleNamespace(generate_voice_clone_streaming=infer, _voice_prompt_cache=prompts)
    monkeypatch.setattr("boltagon_hoard.qwen_voice.pcm16le", lambda samples: b"\x34\x12")
    _speak(engine, reference)
    assert set(prompts) == {default_key}


def test_prompt_and_tokenizer_changes_invalidate_cached_audio(profile):
    first = profile.cache_revision()
    different_words = QwenConfig(profile.model_dir, profile.reference_wav, "Texto nuevo.")
    assert different_words.cache_revision() != first
    (profile.model_dir / "speech_tokenizer/model.safetensors").write_bytes(b"new tokenizer")
    assert profile.cache_revision() != first


def test_a_prompt_is_built_from_the_content_it_was_checked_against(profile, tmp_path, monkeypatch):
    """The reference is replaced and put back while the model prepares its prompt (same length and date): the
    resident prompt still holds the content that was checked, never what the file held for a moment."""
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic voice A")
    stamp = wav.stat()
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts = {default_key: b"default"}

    def infer(**kwargs):
        key = (kwargs["ref_audio"], kwargs["ref_text"], False, True)
        if key not in prompts:
            wav.write_bytes(b"synthetic voice B")  # swapped just before the model reads the reference
            os.utime(wav, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            prompts[key] = Path(kwargs["ref_audio"]).read_bytes()
            wav.write_bytes(b"synthetic voice A")  # and put back right after
            os.utime(wav, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        yield [0.1], 24_000, {}

    engine = QwenVoiceEngine(profile)
    engine._model = SimpleNamespace(generate_voice_clone_streaming=infer, _voice_prompt_cache=prompts)
    monkeypatch.setattr("boltagon_hoard.qwen_voice.pcm16le", lambda samples: b"\x34\x12")
    _speak(engine, reference)
    _speak(engine, reference)
    assert wav.read_bytes() == b"synthetic voice A"
    assert [value for key, value in prompts.items() if key != default_key] == [b"synthetic voice A"]


class _GatedLock:
    """A lock that holds chosen threads before they take it."""

    def __init__(self):
        self.inner, self.gate, self.waiting, self.held = Lock(), Event(), Event(), set()

    def __enter__(self):
        if current_thread() in self.held:
            self.waiting.set()
            self.gate.wait(5)
        self.inner.acquire()

    def __exit__(self, *_):
        self.inner.release()


def test_a_late_sweeper_of_a_closed_engine_never_disarms_the_reopened_one(profile, tmp_path, monkeypatch):
    """The sweeper of a closed engine wakes, but finishes only after the same engine has been reopened and has
    spoken again: the new resident prompt still expires on its own."""
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 0.03)
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts, calls = {default_key: object()}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    model = engine._model
    cuda = SimpleNamespace(device_count=lambda: 1, set_device=lambda _: None, is_initialized=lambda: False)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda, bfloat16=object()))
    monkeypatch.setitem(sys.modules, "faster_qwen3_tts", SimpleNamespace(
        FasterQwen3TTS=SimpleNamespace(from_pretrained=lambda *a, **k: model)))
    monkeypatch.setattr(qwen_voice, "check_voice_gpu_uuid", lambda *a: None)

    _speak(engine, reference)
    old = engine._sweeper[0] if isinstance(engine._sweeper, tuple) else engine._sweeper
    gated = _GatedLock()
    gated.held.add(old)
    engine._personal_lock = gated
    engine.close()
    assert gated.waiting.wait(2)  # the old sweeper woke and is about to finish
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_SECONDS", 0.12)
    engine.load_reserved(Event())
    _speak(engine, reference)
    gated.gate.set()
    old.join(2)
    deadline = time.monotonic() + 2
    while len(prompts) == 2 and time.monotonic() < deadline:
        time.sleep(0.03)
    assert set(prompts) == {default_key}
    engine.close()


def _reading_engine(profile, monkeypatch, prompts):
    def infer(**kwargs):
        key = (kwargs["ref_audio"], kwargs["ref_text"], False, True)
        if key not in prompts:
            prompts[key] = Path(kwargs["ref_audio"]).read_bytes()  # the model reads the file it was given
        yield [0.1], 24_000, {}

    engine = QwenVoiceEngine(profile)
    engine._model = SimpleNamespace(generate_voice_clone_streaming=infer, _voice_prompt_cache=prompts)
    monkeypatch.setattr("boltagon_hoard.qwen_voice.pcm16le", lambda samples: b"\x34\x12")
    return engine


def test_the_first_reply_after_expiry_reads_a_copy_that_exists(profile, tmp_path, monkeypatch):
    """The resident prompt has expired but the sweeper has not passed yet: the next reply of the same profile drops
    it and its copy first, then writes its own copy, so the model never gets a path that was just removed."""
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_SECONDS", 0.05)
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 30)
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts = {default_key: b"default"}
    engine = _reading_engine(profile, monkeypatch, prompts)
    _speak(engine, reference)
    time.sleep(0.1)
    _speak(engine, reference)
    assert prompts[_copy_key(reference)] == b"synthetic personal"
    assert Path(_copy_key(reference)[0]).read_bytes() == b"synthetic personal"
    engine.close()


def test_a_copy_that_cannot_be_written_leaves_no_partial_file(profile, tmp_path, monkeypatch):
    default_key = (str(profile.reference_wav), profile.reference_text, False, True)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts = {default_key: b"default"}
    engine = _reading_engine(profile, monkeypatch, prompts)

    def refuse(*_):
        raise PermissionError("held open by another process")

    monkeypatch.setattr(qwen_voice.os, "replace", refuse)
    _speak(engine, reference)
    assert set(prompts) == {default_key}  # read from the reference itself, used once, not kept
    assert not [path for path in (tmp_path / "cache").rglob("*") if path.is_file()]
    engine.close()


def test_publication_after_eviction_does_not_inherit_the_exiting_sweeper(profile, tmp_path, monkeypatch):
    """Publish B after the last unlock of A's eviction, before A's thread returns."""
    clock = [0]
    monkeypatch.setattr(qwen_voice, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic A")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    engine = _reading_engine(profile, monkeypatch, {})
    ticks = Semaphore(0)
    closed, wait = engine._closed, engine._closed.wait
    evicted, resume = Event(), Event()
    old = None

    def next_check(_):
        ticks.acquire(timeout=5)
        return wait(0)

    class PauseAfterEviction(_GatedLock):
        def __exit__(self, *args):
            super().__exit__(*args)
            if current_thread() is old and not evicted.is_set() and engine._personal is None:  # after the eviction
                evicted.set()
                resume.wait(5)

    monkeypatch.setattr(closed, "wait", next_check)
    engine._personal_lock = PauseAfterEviction()
    try:
        _speak(engine, reference)
        old = engine._sweeper[0]
        clock[0] += qwen_voice.PERSONAL_PROMPT_SECONDS + 1
        ticks.release()
        assert evicted.wait(3)
        assert not engine._model._voice_prompt_cache

        wav.write_bytes(b"synthetic B")
        key_b = _copy_key(reference)
        _speak(engine, reference)
        resume.set()
        old.join(3)

        assert not old.is_alive()
        assert engine._sweeper is not None and engine._sweeper[0] is not old
        new = engine._sweeper[0]
        assert key_b in engine._model._voice_prompt_cache
        clock[0] += qwen_voice.PERSONAL_PROMPT_SECONDS + 1
        ticks.release()
        new.join(3)
        assert not new.is_alive()
        assert not engine._model._voice_prompt_cache
        assert not Path(key_b[0]).exists()
    finally:
        resume.set()
        engine.close()
        ticks.release(2)


def _hold_copy_unlinks(monkeypatch, paths):
    """Model Windows denying deletion until the open handles are released."""
    blocked, released, removed = Event(), Event(), Event()
    unlink = Path.unlink

    def guarded_unlink(path, missing_ok=False):
        if path in paths and not released.is_set():
            blocked.set()
            raise PermissionError("test handle denies deletion")
        unlink(path, missing_ok=missing_ok)
        if path in paths and all(not item.exists() for item in paths):
            removed.set()

    monkeypatch.setattr(Path, "unlink", guarded_unlink)
    return blocked, released, removed


def test_sweeper_retries_a_blocked_unlink_after_eviction(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 0.02)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts = {}
    engine = _reading_engine(profile, monkeypatch, prompts)
    copy = Path(_copy_key(reference)[0])
    blocked, released, removed = _hold_copy_unlinks(monkeypatch, {copy})
    try:
        _speak(engine, reference)
        wav.unlink()
        assert blocked.wait(3)
        assert not prompts and copy.is_file()
        released.set()
        assert removed.wait(3)
        assert not copy.exists()
    finally:
        released.set()
        engine.close()


def test_failed_copy_materialization_retries_the_partial_and_wrong_destination(profile, tmp_path, monkeypatch):
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 0.02)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    copy = Path(_copy_key(reference)[0])
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"wrong cached bytes")
    partial = copy.with_name(f"{copy.stem}.{os.getpid()}.partial")
    blocked, released, removed = _hold_copy_unlinks(monkeypatch, {copy, partial})

    def refuse_replace(*_):
        raise PermissionError("test handle denies replacement")

    monkeypatch.setattr(qwen_voice.os, "replace", refuse_replace)
    prompts = {}
    engine = _reading_engine(profile, monkeypatch, prompts)
    try:
        _speak(engine, reference)
        assert blocked.is_set() and partial.is_file() and copy.is_file()
        assert not prompts  # one-shot synthesis from the original WAV
        released.set()
        assert removed.wait(3)
    finally:
        released.set()
        engine.close()


@pytest.mark.parametrize("reuse", [False, True])
def test_opening_a_profile_copy_recovers_crash_leftovers_in_that_profile(profile, tmp_path, monkeypatch, reuse):
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    key = _copy_key(reference)
    copy = Path(key[0])
    copy.parent.mkdir(parents=True)
    stale = copy.parent / ("0" * 64 + ".wav")
    partial = copy.with_name(f"{copy.stem}.12345.partial")
    other_file = copy.parent / "unrelated.wav"
    other_profile = tmp_path / "other" / "cache" / "prompt" / stale.name
    other_profile.parent.mkdir(parents=True)
    for path in (stale, partial, other_file, other_profile):
        path.write_bytes(b"test")
    if reuse:
        copy.write_bytes(wav.read_bytes())

    prompts = {}
    engine = _reading_engine(profile, monkeypatch, prompts)
    try:
        _speak(engine, reference)
        assert prompts[key] == copy.read_bytes() == wav.read_bytes()
        assert set(copy.parent.iterdir()) == {copy, other_file}
        assert other_profile.is_file()
    finally:
        engine.close()


def test_reconciling_profile_copies_leaves_an_in_flight_siblings_wav_intact(profile, tmp_path, monkeypatch):
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic A")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    key_a = _copy_key(reference)
    prompts = {}
    engine = _reading_engine(profile, monkeypatch, prompts)
    active = engine.stream_pcm("A", VoiceSettings("p", "es-ES", 1.0, reference=reference), Event())
    try:
        assert next(active)
        wav.write_bytes(b"synthetic B")
        key_b = _copy_key(reference)
        _speak(engine, reference)
        assert Path(key_a[0]).read_bytes() == b"synthetic A"
        assert Path(key_b[0]).read_bytes() == b"synthetic B"
        active.close()
        assert not Path(key_a[0]).exists()
        assert set(prompts) == {key_b}
    finally:
        active.close()
        engine.close()


def test_a_slow_personal_file_never_holds_up_the_default_voice(profile, tmp_path, monkeypatch):
    """The sweeper checks the resident reference while a reply in the default voice starts: reading that file can
    be slow (a busy disk), and the default reply must not wait for it."""
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_SECONDS", 60)
    monkeypatch.setattr(qwen_voice, "PERSONAL_PROMPT_CHECK_SECONDS", 0.02)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    prompts, calls = {}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    _speak(engine, reference)
    reading, release = Event(), Event()
    original = QwenVoiceEngine._signature

    def slow(path):
        if Path(path) == wav:
            reading.set()
            release.wait(5)
        return original(path)

    engine._signature = slow
    try:
        assert reading.wait(5)  # the sweeper is reading the personal file
        done = Event()
        from threading import Thread
        Thread(target=lambda: (_speak(engine, None), done.set()), daemon=True).start()
        assert done.wait(2), "the default voice waited for a personal file to be read"
    finally:
        release.set()
        engine.close()


def test_a_reply_that_fails_before_its_prompt_leaves_no_copy(profile, tmp_path, monkeypatch):
    """The model fails while reading the reference, before a prompt exists: nothing is resident, so no copy of the
    personal file may stay on disk as if it could be reused."""
    def failing(**kwargs):
        Path(kwargs["ref_audio"]).read_bytes()
        raise RuntimeError("synthetic decoder failure")
        yield  # pragma: no cover

    engine = QwenVoiceEngine(profile)
    prompts = {}
    engine._model = SimpleNamespace(generate_voice_clone_streaming=failing, _voice_prompt_cache=prompts)
    wav = tmp_path / "personal.wav"
    wav.write_bytes(b"synthetic personal")
    reference = VoiceReference("p", wav, "Synthetic personal.", tmp_path / "cache")
    with pytest.raises(RuntimeError):
        _speak(engine, reference)
    assert prompts == {}
    folder = tmp_path / "cache" / "prompt"
    assert not folder.exists() or not list(folder.iterdir())
    engine.close()


@pytest.mark.parametrize("left", ["published", "partial"])
def test_a_new_load_clears_copies_left_in_profiles_that_are_not_used_again(profile, tmp_path, monkeypatch, left):
    """A voice process died after publishing a profile's copy (or while writing it), or Windows kept the last close
    from deleting it. That profile may never be used again: the next load's first personal reply, in another
    profile, clears it."""
    root = tmp_path / "profiles"
    refs = {}
    for name in ("a", "b"):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "reference.wav").write_bytes(b"synthetic " + name.encode())
        refs[name] = VoiceReference(name, folder / "reference.wav", f"Synthetic {name}.", folder / "cache")
    prompt_a = root / "a" / "cache" / "prompt"
    prompt_a.mkdir(parents=True)
    signature = hashlib.sha256(b"synthetic a").hexdigest()
    leftover = prompt_a / (f"{signature}.wav" if left == "published" else f"{signature}.4242.partial")
    leftover.write_bytes(b"synthetic a")
    unrelated = prompt_a / "notes.txt"
    unrelated.write_bytes(b"not a copy")
    prompts, calls = {}, []
    engine = _prompt_engine(profile, monkeypatch, prompts, calls)
    _speak(engine, None)
    assert leftover.exists()  # the default voice never touches profile folders
    _speak(engine, refs["b"])
    engine.close()
    assert not leftover.exists()
    assert unrelated.exists()  # only files named like a copy are removed
