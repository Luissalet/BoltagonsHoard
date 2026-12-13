import json
from base64 import b64decode
from io import BytesIO
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import main, visemes
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import ToneVoiceEngine


def test_spanish_and_english_ipa_shapes_and_stress():
    sequence = visemes._schedule("mβˈafɛʃiθloːku", np.arange(100))
    changes = sequence[np.r_[True, sequence[1:] != sequence[:-1]]]
    assert list(changes) == ["MBP", "A", "FV", "E", "S", "I", "T", "L", "O", "K", "U"]
    assert np.count_nonzero(sequence == "A") > np.count_nonzero(sequence == "E")


@pytest.mark.parametrize("rate", [8000, 24000, 48000])
def test_pcm_clock_skips_real_pauses_and_respects_offset(monkeypatch, rate):
    monkeypatch.setattr(visemes, "_phones", lambda *_: "ma fu")
    pcm = np.repeat([0, 2000, 50, 1800, 0], rate // 2).astype("<i2")
    marks = visemes.align("Ma fu", "es", pcm.tobytes(), rate, 123)
    assert [v["shape"] for v in marks] == ["rest", "MBP", "A", "rest", "FV", "U", "rest"]
    assert [v["frame"] for v in marks if v["shape"] == "rest"] == [123, 123 + rate, 123 + rate * 2]
    assert marks[4]["frame"] == 123 + rate * 3 // 2
    assert visemes.align("X", "en", bytes(rate), rate, 0) == [{"shape": "rest", "frame": 0}]


def test_local_phonemizer_uses_spoken_sounds_and_skips_pause_tags():
    pytest.importorskip("phonemizer")
    pytest.importorskip("espeakng_loader")
    assert visemes._phones("Foto [[pause:350ms]] mamá", "es-ES") == visemes._phones("Foto mamá", "es-ES")
    assert visemes._phones("She", "en-GB").startswith("ʃ")


@pytest.fixture
def voice_client(tmp_path):
    voice = ResidentVoice(tmp_path / "cache", factory=ToneVoiceEngine, engine_id="test",
                          sample_rate=ToneVoiceEngine.sample_rate)
    app = main.create_app(data_dir=tmp_path, resident_voice=voice)
    with TestClient(app, base_url="http://127.0.0.1:5253") as client:
        yield client


def stream(client, job):
    return [json.loads(line) for line in client.get(job["stream_url"]).text.splitlines()]


def test_lip_sync_http_cache_and_stream_never_modify_pcm(voice_client, monkeypatch):
    client = voice_client
    monkeypatch.setattr(visemes, "_phones", lambda *_: "foto mama")
    args = {"text": "Foto. [[pause:350ms]] Mamá.", "wait": True, "lip_sync": True}
    job = client.post("/api/voice/speak", json=args).json()
    assert job["visemes"] and not job["cached"]
    assert client.get(job["status_url"]).json()["job"]["visemes"] == job["visemes"]
    events = stream(client, job)
    assert events[0]["lip_sync"] and events[-1]["state"] == "succeeded"
    marks, pcm = [], bytearray()
    for packet in events[1:-1]:
        assert packet["type"] == "audio" and len(packet["visemes"]) <= 50
        start = packet["offset_frames"]
        assert start == len(pcm) // 2
        assert all(start <= v["frame"] < start + packet["frames"] for v in packet["visemes"])
        marks.extend(packet["visemes"])
        pcm.extend(b64decode(packet["data_base64"]))
    assert marks == job["visemes"]
    assert all(a["frame"] < b["frame"] and a["shape"] != b["shape"] for a, b in zip(marks, marks[1:]))
    assert any(a["shape"] == "rest" and (b["frame"] - a["frame"]) >= job["sample_rate"] * 0.35
               for a, b in zip(marks, marks[1:]))
    cached = client.post("/api/voice/speak", json=args).json()
    assert cached["cached"] and cached["visemes"] == marks
    plain = client.post("/api/voice/speak", json={**args, "lip_sync": False}).json()
    assert plain["cached"] and "visemes" not in plain
    assert all("visemes" not in line for line in stream(client, plain))
    with wave.open(BytesIO(client.get(plain["audio_url"]).content)) as f:
        assert pcm == f.readframes(f.getnframes())


def test_unavailable_phonemizer_keeps_audio(voice_client, monkeypatch):
    def missing(*_):
        raise ImportError("phonemizer")

    monkeypatch.setattr(visemes, "_phones", missing)
    job = voice_client.post("/api/voice/speak", json={"text": "Hola", "lip_sync": True, "wait": True}).json()
    assert job["state"] == "succeeded" and job["lip_sync_error"] == "alignment_unavailable"
    audio = stream(voice_client, job)[1]
    assert audio["data_base64"] and not audio["visemes"] and audio["lip_sync_error"] == job["lip_sync_error"]
