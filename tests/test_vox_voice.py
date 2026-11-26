import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest

from cyrano_hoard import voice_engine, vox_voice
from cyrano_hoard.voice import ResidentVoice, VoiceError
from cyrano_hoard.voice_engine import VoiceSettings, VoiceStopped
from cyrano_hoard.vox_voice import VoxConfig, VoxVoiceEngine


@pytest.fixture
def config(tmp_path):
    model = tmp_path / "snapshot"
    model.mkdir()
    (model / "model.safetensors").write_bytes(b"fake weights")
    reference = tmp_path / "sample.wav"
    reference.write_bytes(b"fake waveform")
    return VoxConfig(model, reference, "Hola.", 6)


def test_explicit_engine_selection_starts_cold(config, monkeypatch):
    monkeypatch.setenv("CYRANO_TTS_ENGINE", "voxcpm2")
    monkeypatch.setenv("CYRANO_TTS_VOX_MODEL_DIR", str(config.model_dir))
    monkeypatch.setenv("CYRANO_TTS_VOX_REFERENCE_WAV", str(config.reference_wav))
    monkeypatch.setenv("CYRANO_TTS_VOX_REFERENCE_TEXT", config.reference_text)
    monkeypatch.setenv("CYRANO_TTS_PREWARM", "0")
    monkeypatch.setenv("CYRANO_TTS_PRELOAD", "0")
    monkeypatch.setitem(sys.modules, "torch", None)
    voice = ResidentVoice.from_env(config.model_dir.parent)
    try:
        voice.start()
        assert voice.health()["state"] == "cold"
        assert voice.health()["engine_id"] == "voxcpm2"
        assert voice.sample_rate == 48_000
        with pytest.raises(VoiceError) as wrong_voice:
            voice.submit("Hello", VoiceSettings("unconfigured-voice", "en", 1))
        assert wrong_voice.value.code == "voice_unknown"
    finally:
        voice.close()


def test_cache_namespace_includes_prompt_sample_and_inference_config(config):
    a = config.cache_revision()
    assert VoxConfig(config.model_dir, config.reference_wav, config.reference_text, 4).cache_revision() != a
    assert VoxConfig(config.model_dir, config.reference_wav, config.reference_text, 6, True).cache_revision() != a
    assert VoxConfig(config.model_dir, config.reference_wav, "Adiós.").cache_revision() != a
    config.reference_wav.write_bytes(b"new sample")
    assert config.cache_revision() != a


@pytest.mark.parametrize("mask", [None, "0", "1", "2,0"])
def test_gpu_mask_checked_before_lease_or_torch(config, monkeypatch, mask):
    if mask is None:
        monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    else:
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", mask)
    engine = VoxVoiceEngine(config, reserve=lambda _: pytest.fail("Must check CUDA mask first"))
    with pytest.raises(RuntimeError, match="CUDA_VISIBLE_DEVICES=2"):
        engine.load(Event())


def test_production_reservation_is_gpu2_only_and_releases_refusal(monkeypatch):
    options = []
    released = []
    held = SimpleNamespace(via="local", gpu=2, state="local", release=lambda: released.append(True))

    def request(**kwargs):
        options.append(kwargs)
        return SimpleNamespace(acquire=lambda: held)

    monkeypatch.setattr(voice_engine, "lease", request)
    with pytest.raises(RuntimeError, match="GPU2 lease"):
        vox_voice.reserve_gpu2(8192)
    assert options[0]["gpu"] == 2 and options[0]["autostart"] is False
    assert options[0]["vram_mb"] == 8192
    assert released == [True]


@pytest.mark.parametrize("compiled", [False, True])
def test_model_and_prompt_load_once_and_native_pcm_stays_ordered(config, monkeypatch, compiled):
    config = replace(config, compile_model=compiled)
    np = pytest.importorskip("numpy")
    events = []
    settings = VoiceSettings("default", "es-ES", 1)
    prompt = object()

    class Tensor:
        def __init__(self, samples):
            self.samples = samples

        def detach(self):
            return self

        cpu = detach
        float = detach

        def numpy(self):
            return np.array(self.samples, dtype="float32")

    def prepare(**kwargs):
        events.append(("prepare", kwargs))
        return prompt

    def synthesize(**kwargs):
        events.append(("synthesize", kwargs))
        yield Tensor([0.0, 1.0]), None, None
        yield Tensor([-1.0, 0.25]), None, None

    def load(path, **kwargs):
        events.append(("load", path, kwargs))
        step = SimpleNamespace(_torchdynamo_orig_callable=object()) if compiled else None
        return SimpleNamespace(tts_model=SimpleNamespace(
            sample_rate=48_000, build_prompt_cache=prepare, generate_with_prompt_cache_streaming=synthesize,
            base_lm=SimpleNamespace(forward_step=step),
        ))

    cuda = SimpleNamespace(
        is_available=lambda: True, device_count=lambda: 1,
        is_initialized=lambda: True, empty_cache=lambda: events.append(("empty",)),
    )
    compiler = SimpleNamespace(reset=lambda: events.append(("reset",)))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda, compiler=compiler))
    monkeypatch.setitem(sys.modules, "voxcpm", SimpleNamespace(VoxCPM=SimpleNamespace(from_pretrained=load)))
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")

    def admit(budget):
        events.append(("admit", budget))
        return SimpleNamespace(release=lambda: events.append(("release",)))

    voice = ResidentVoice(
        config.model_dir.parent / "cache", factory=lambda: VoxVoiceEngine(config, reserve=admit),
        engine_id="voxcpm2", sample_rate=48_000,
    )
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            queued = list(pool.map(lambda text: voice.submit(text, settings), ["Hola.", "Adiós."]))
        for job in queued:
            result = voice.view(job, wait_s=2)
            assert result["state"] == "succeeded", result
            with wave.open(result["path"], "rb") as audio:
                assert audio.getframerate() == 48_000
                assert np.frombuffer(audio.readframes(4), dtype="<i2").tolist() == [0, 32767, -32768, 8192]
        first = voice.view(voice.submit(" Hola. ", settings), wait_s=2)
        assert first["cached"]
    finally:
        voice.close()

    compiled_teardown = ["reset"] if compiled else []
    assert [event[0] for event in events] == [
        "admit", "load", "prepare", "synthesize", "synthesize", *compiled_teardown, "empty", "release",
    ]
    assert events[1][2] == {"load_denoiser": False, "local_files_only": True, "optimize": compiled, "device": "cuda"}
    assert events[2][1] == {"prompt_text": "Hola.", "prompt_wav_path": str(config.reference_wav),
                            "reference_wav_path": str(config.reference_wav)}
    assert all(event[1]["prompt_cache"] is prompt and event[1]["inference_timesteps"] == 6
               for event in events if event[0] == "synthesize")


def test_cancelled_load_never_acquires_resources(config):
    cancelled = Event()
    cancelled.set()
    engine = VoxVoiceEngine(config, reserve=lambda _: pytest.fail("Cancelled load reached admission"))
    with pytest.raises(VoiceStopped):
        engine.load(cancelled)
