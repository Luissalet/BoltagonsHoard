from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from boltagon_hoard.kokoro_voice import KokoroVoice, model_files
from boltagon_hoard.voice import ResidentVoice, VoiceError
from boltagon_hoard.voice_engine import VoiceInvalidAudio, VoiceSettings, VoiceStopped


@pytest.mark.parametrize("locale,voice,expected,language", [
    ("es-ES", "default", "ef_dora", "es"),
    ("es", "em_alex", "em_alex", "es"),
    ("en", "default", "af_heart", "en-us"),
    ("en-GB", "default", "bf_emma", "en-gb"),
])
def test_cpu_voice_routes_language_and_emits_pcm(tmp_path, locale, voice, expected, language):
    def create(text, **kwargs):
        assert text == "Hola"
        assert kwargs == dict(voice=expected, lang=language, speed=1.25)
        return np.array([-1.2, 0, 0.5, 1.1]), 24000

    engine = KokoroVoice(tmp_path, tmp_path)
    engine.runtime = SimpleNamespace(create=create)
    pcm = engine.synthesize("Hola", VoiceSettings(voice, locale, 1.25), Event())
    assert np.frombuffer(pcm, dtype="<i2").tolist() == [-32767, 0, 16384, 32767]


def test_cancel_during_inference_and_invalid_audio(tmp_path):
    engine = KokoroVoice(tmp_path, tmp_path)
    stop = Event()
    settings = VoiceSettings("default", "es", 1.0)

    def cancel(*args, **kwargs):
        stop.set()
        return np.ones(8), 24000

    engine.runtime = SimpleNamespace(create=cancel)
    with pytest.raises(VoiceStopped):
        engine.synthesize("Hola", settings, stop)
    stop.clear()
    for pair in [(np.ones(8), 8000), (np.array([np.nan]), 24000), (np.empty(0), 24000)]:
        engine.runtime = SimpleNamespace(create=lambda *a, **kw: pair)
        with pytest.raises(VoiceInvalidAudio):
            engine.synthesize("Hola", settings, stop)


def test_local_files_cache_identity_and_stock_voice_only(monkeypatch, tmp_path):
    monkeypatch.setenv("BOLTAGON_TTS_ENGINE", "kokoro")
    monkeypatch.setenv("BOLTAGON_TTS_PREWARM", "0")
    monkeypatch.setenv("BOLTAGON_TTS_PRELOAD", "0")
    monkeypatch.setenv("BOLTAGON_KOKORO_DIR", "")
    service = ResidentVoice.from_env(tmp_path)
    try:
        assert service.health()["error"]["code"] == "voice_config_invalid"
    finally:
        service.close()
    folder = tmp_path / "models" / "kokoro"
    folder.mkdir(parents=True)
    (folder / "kokoro-v1.0.int8.onnx").write_bytes(b"model")
    bank = folder / "voices-v1.0.bin"
    bank.write_bytes(b"first")
    revision = model_files(str(folder))[2]
    bank.write_bytes(b"other")
    assert model_files(str(folder))[2] != revision
    service = ResidentVoice.from_env(tmp_path)
    try:
        assert service.engine_id == "kokoro" and service.sample_rate == 24000
        with pytest.raises(VoiceError) as error:
            service.submit("Hola", VoiceSettings("missing", "es", 1.0))
        assert error.value.code == "voice_unknown"
    finally:
        service.close()
