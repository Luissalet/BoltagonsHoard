"""Exercise the versioned request and resident model adapters without loading weights."""
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard.main import create_app
from boltagon_hoard.qwen_voice import QwenConfig, QwenVoiceEngine
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import ToneVoiceEngine, VoiceSettings, VoiceStyleUnavailable
from boltagon_hoard.vox_voice import VoxConfig, VoxVoiceEngine

PORT = 64853
STYLE = "calm and unhurried"
TEXT = "Quedan 2 euros."


class Recorder(ToneVoiceEngine):
    def __init__(self):
        super().__init__()
        self.requests = []

    def synthesize(self, text, settings, stop):
        self.requests.append((text, settings))
        return super().synthesize(text, settings, stop)


def test_style_stays_out_of_spoken_text_and_uses_distinct_cache(tmp_path):
    engine = Recorder()
    resident = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="voxcpm2")
    app = create_app(PORT, data_dir=tmp_path, resident_voice=resident)
    base = {"text": TEXT, "wait": True}
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        results = [client.post("/api/voice/speak", json=base | extra).raise_for_status().json()
                   for extra in ({}, {"style": STYLE}, {"style": "quiet and cheerful"}, {"style": STYLE})]
    assert results[0]["path"] != results[1]["path"] != results[2]["path"]
    assert results[3]["cached"] and results[3]["path"] == results[1]["path"]
    assert [settings.style for _, settings in engine.requests] == [None, STYLE, "quiet and cheerful"]
    assert [text for text, _ in engine.requests] == ["Quedan dos euros."] * 3


def test_demo_has_one_inference_no_profile_no_conversation_and_an_explicit_label(tmp_path):
    engine = Recorder()
    resident = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="voxcpm2")
    app = create_app(PORT, data_dir=tmp_path, resident_voice=resident)
    body = {"text": "Buenos días. Ya está listo.", "wait": True, "demo_description": "A clear light narrator"}
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        for fields in (
            {"conversation_id": "private-voice-demo"}, {"voice": "profile:mock"},
            {"style": STYLE}, {"demo_description": "(nested)"},
        ):
            assert client.post("/api/voice/speak", json=body | fields).status_code == 422
        assert not engine.requests
        reply = client.post("/api/voice/speak", json=body).raise_for_status().json()
        assert reply["demo"] and client.get(reply["audio_url"]).content.startswith(b"RIFF")
        assert len(engine.requests) == 1
        text, settings = engine.requests[0]
        assert text == body["text"] and settings.reference is None and settings.style is None
        assert settings.demo_description == body["demo_description"]
        assert not (tmp_path / "voice-conversations.json").exists()
        assert not (tmp_path / "voice-profiles").exists()


def test_unsupported_engine_rejects_directions_instead_of_speaking_them(tmp_path):
    engine = Recorder()
    resident = ResidentVoice(tmp_path / "cache", factory=lambda: engine, engine_id="tone-double")
    app = create_app(PORT, data_dir=tmp_path, resident_voice=resident)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        for field, code in (("style", "voice_style_unavailable"), ("demo_description", "voice_demo_unavailable")):
            rejected = client.post("/api/voice/speak", json={"text": TEXT, field: STYLE, "wait": True})
            assert rejected.status_code == 422
            assert rejected.json()["detail"]["code"] == code
    assert not engine.requests


def test_qwen_base_runtime_receives_explicit_instruction_only_when_requested(tmp_path):
    received = []

    def generate(*, instruct=None, **kwargs):
        received.append((instruct, kwargs))
        yield [0.1] * 960, 24_000, {}

    engine = QwenVoiceEngine(QwenConfig(tmp_path, tmp_path / "synthetic.wav", "Reference"))
    engine._model = SimpleNamespace(generate_voice_clone_streaming=generate)
    styled = VoiceSettings("default", "es-ES", 1.0, style=STYLE)
    assert engine.synthesize(TEXT, styled, Event())
    assert engine.synthesize(TEXT, VoiceSettings("default", "es-ES", 1.0), Event())
    assert [value for value, _ in received] == [STYLE, None]
    assert all(kwargs["text"] == TEXT and kwargs["xvec_only"] is False for _, kwargs in received)

    def legacy(*, text, **kwargs):
        yield [0.1] * 960, 24_000, {}

    engine._model = SimpleNamespace(generate_voice_clone_streaming=legacy)
    with pytest.raises(VoiceStyleUnavailable):
        engine.synthesize(TEXT, styled, Event())


def test_vox_uses_leading_parentheses_and_distinct_prompt_modes(tmp_path):
    continuation = object()
    reference_only = object()
    builds, calls = [], []

    def prepare(**kwargs):
        builds.append(kwargs)
        return reference_only

    class Tensor:
        def detach(self):
            return self

        cpu = detach
        float = detach

        def numpy(self):
            return [0.1] * 1920

    def generate(**kwargs):
        calls.append(kwargs)
        yield Tensor(), None, None

    wav = tmp_path / "synthetic.wav"
    engine = VoxVoiceEngine(VoxConfig(tmp_path, wav, "Reference"))
    engine._model = SimpleNamespace(tts_model=SimpleNamespace(
        build_prompt_cache=prepare, generate_with_prompt_cache_streaming=generate,
    ))
    engine._prompt = continuation
    for options in ({}, {"style": STYLE}, {"style": "cheerful"}, {"demo_description": "A clear light narrator"}):
        settings = VoiceSettings("default", "es-ES", 1.0, **options)
        assert engine.synthesize(TEXT, settings, Event())

    assert builds == [{"reference_wav_path": str(wav)}]
    assert [call["target_text"] for call in calls] == [
        TEXT, f"({STYLE}){TEXT}", f"(cheerful){TEXT}", f"(A clear light narrator){TEXT}",
    ]
    assert [call["prompt_cache"] for call in calls] == [continuation, reference_only, reference_only, None]

@pytest.mark.parametrize("engine_id,options", [
    ("voxcpm2", {"style": STYLE}),
    ("voxcpm2", {"demo_description": "A calm narrator"}),
    ("qwen3-tts", {"style": STYLE}),
])
def test_worker_preserves_direction_and_seed_without_changing_text(engine_id, options):
    from boltagon_hoard.voice_worker import synthesis_blocks

    seen = []

    class Adapter:
        sample_rate = 24_000

        def pcm_chunks(self, text, stop, *, seed, settings):
            seen.append((text, seed, settings))
            yield bytes(1920)

        def stream_pcm(self, text, settings, stop):
            seen.append((text, settings.seed, settings))
            yield bytes(1920)

    settings = VoiceSettings("default", "es-ES", 1.0, seed=17, **options)
    payload = {"text": TEXT, "engine_stream": True}
    assert b"".join(synthesis_blocks(Adapter(), engine_id, payload, settings, Event()))
    assert seen == [(TEXT, 17, settings)]
