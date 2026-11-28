import base64
import io
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from boltagon_hoard.main import create_app
from boltagon_hoard.voice import PhraseCache, ResidentVoice
from boltagon_hoard.voice_engine import VoiceSettings
from boltagon_hoard.voice_provenance import (
    VERSION, WATERMARK, add_wav_metadata, detect_pcm, detect_wav, mark_pcm, period_frames, provenance,
)
from test_voice_profiles import ORIGIN, PORT, RecordingDouble, create, headers_for, make_app


def wav_bytes(pcm, rate=8_000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(pcm)
    return buffer.getvalue()


def test_pcm_mark_spans_packets_and_survives_lossless_rewrap():
    rate = 8_000
    frames = period_frames(rate)
    pcm = b"\x00\x00\xff\x7f\x00\x80\xff\xff" * frames
    split = 17 * 2
    marked = mark_pcm(pcm[:split], sample_rate=rate) + mark_pcm(pcm[split:], 17, sample_rate=rate)
    assert marked == mark_pcm(pcm, sample_rate=rate)
    assert len(marked) == len(pcm)
    delta = np.frombuffer(marked, dtype="<i2").astype(int) - np.frombuffer(pcm, dtype="<i2")
    assert max(abs(delta)) < 700
    assert not detect_pcm(pcm, sample_rate=rate)
    assert detect_wav(wav_bytes(marked[26:-18])) == {"version": VERSION, "detected": True, "metadata": None}
    assert not detect_pcm(marked[:(frames - 1) * 2], sample_rate=rate)


def test_metadata_alone_does_not_confirm_waveform(tmp_path):
    path = tmp_path / "declared.wav"
    path.write_bytes(wav_bytes(bytes(period_frames(8_000) * 4)))
    add_wav_metadata(path)
    assert detect_wav(path.read_bytes()) == {"version": VERSION, "detected": False, "metadata": provenance()}
    with pytest.raises(ValueError, match="Incomplete"):
        detect_wav(path.read_bytes()[:-1])


def test_detects_quiet_mark_across_a_loud_transition():
    rate = 24_000
    frames = period_frames(rate)
    loud = np.random.default_rng(4143).integers(-20_000, 20_001, frames, dtype="<i2").tobytes()
    pcm = (bytes(4 * frames * 2) + loud * 4) * 3
    assert not detect_pcm(pcm, sample_rate=rate)
    assert detect_pcm(mark_pcm(pcm, sample_rate=rate), sample_rate=rate)


RATE = 24_000


@pytest.fixture(params=["tone", "harmonics", "noisy_tone"])
def transport_audio(request):
    t = np.arange(RATE * 3) / RATE
    envelope = 0.28 + 0.72 * np.sin(2 * np.pi * 3 * t) ** 2

    def tone(frequency):
        return np.sin(2 * np.pi * frequency * t) * envelope

    noise = np.random.default_rng(4143).normal(0, 400, len(t))
    signals = {
        "tone": 10500 * tone(203),
        "harmonics": 8500 * tone(157) + 3200 * tone(314) + 1100 * tone(628),
        "noisy_tone": 5400 * tone(260) + noise,
    }
    plain = np.rint(signals[request.param]).astype("<i2")
    marked = np.frombuffer(mark_pcm(plain.tobytes(), sample_rate=RATE), dtype="<i2")
    return plain, marked


def assert_transport_detection(samples, expected):
    assert detect_wav(wav_bytes(samples.tobytes(), RATE)) == {
        "version": VERSION, "detected": expected, "metadata": None,
    }


def test_watermark_after_crop_and_gain_without_metadata(transport_audio):
    for samples, expected in zip(transport_audio, (False, True)):
        assert_transport_detection(samples, expected)
        assert_transport_detection(samples[3288:-6504], expected)  # Crop 137 ms and 271 ms.
        for gain in (0.5, 0.9, 1.25, 2.0):
            scaled = np.rint(samples.astype(float) * gain)
            assert np.max(np.abs(scaled)) < 32767
            assert_transport_detection(scaled.astype("<i2"), expected)


@pytest.mark.parametrize(("suffix", "options"), [
    ("flac", ("-c:a", "flac")),
    ("mp3", ("-c:a", "libmp3lame", "-b:a", "96k")),
    ("m4a", ("-c:a", "aac", "-b:a", "96k")),
])
def test_watermark_after_codec_round_trip(transport_audio, suffix, options, tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is required for the codec round-trip")

    def transcode(*args, source=None):
        return subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
            input=source, capture_output=True, check=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        ).stdout

    for samples, expected in zip(transport_audio, (False, True)):
        encoded = tmp_path / f"{expected}.{suffix}"
        transcode("-f", "wav", "-i", "pipe:0", "-map_metadata", "-1", "-threads", "1", *options, str(encoded),
                  source=wav_bytes(samples.tobytes(), RATE))
        pcm = transcode("-i", str(encoded), "-map_metadata", "-1", "-ac", "1", "-ar", str(RATE),
                        "-f", "s16le", "pipe:1")
        assert_transport_detection(np.frombuffer(pcm, dtype="<i2"), expected)


def test_hyde_profile_marks_new_and_cached_wav_and_stream(tmp_path):
    app, resident, engine = make_app(tmp_path)
    bare = wav_bytes(bytes(period_frames(8_000) * 4))
    with TestClient(app, base_url=ORIGIN) as client:
        profile = create(client, allowed_apps=["hyde"])
        grant = next(row for row in profile["grants"] if row["app_id"] == "hyde")
        profile_id = grant["profile_id"]
        cache_dir = tmp_path / "voice-profiles" / profile_id / "cache"
        cache_dir.mkdir(exist_ok=True)
        args = {"text": "Hola. [[pause:20ms]] Otra frase.", "conversation_id": "hyde-test-profile",
                "require_watermark": True, "wait": True}
        old = PhraseCache(cache_dir, resident.cache.namespace, resident.sample_rate)
        settings = VoiceSettings("profile:" + profile_id, "es-ES", 1.0)
        old.path(resident._speech_text(args["text"], settings), settings).write_bytes(bare)
        headers = {"Authorization": "Bearer " + (tmp_path / "mcp-token").read_text().strip()}

        def tool(name, arguments):
            return client.post("/api/agent/call", headers=headers, json={"name": name, "arguments": arguments})

        denied = client.post("/api/voice/speak", json=args)
        assert denied.status_code == 422 and denied.json()["detail"]["code"] == "voice_profile_required"
        rejected = tool("voice_speak", {**args, "profile": {**grant, "app_id": "vitruvius"}})
        assert rejected.status_code == 403
        reply = tool("voice_speak", {**args, "profile": grant})
        assert reply.status_code == 200, reply.text
        job = reply.json()
        assert not job["cached"] and job["provenance"] == provenance() and job["path"] is None
        assert len(engine.observed) == 2
        assert client.get(job["audio_url"]).status_code == 403
        auth = headers_for(grant)
        rendered = client.get(job["audio_url"], headers=auth)
        assert rendered.headers["X-Voice-Generated"] == "true"
        assert rendered.headers["X-Voice-Watermark"] == WATERMARK
        assert len(rendered.content) == job["bytes"]
        check = {"version": VERSION, "data_base64": base64.b64encode(rendered.content).decode()}
        expected = {"version": VERSION, "detected": True, "metadata": provenance()}
        assert client.post("/api/voice/provenance/detect", json=check).json() == expected
        assert tool("voice_detect_provenance", check).json() == expected
        assert client.post("/api/voice/provenance/detect", json={"data_base64": "%%%%"}).status_code == 422
        assert client.post("/api/voice/provenance/detect", json={"path": str(cache_dir)}).status_code == 422

        repeated = client.post("/api/voice/speak", json={**args, "profile": grant}).json()
        assert repeated["cached"] and len(engine.observed) == 2
        with wave.open(io.BytesIO(rendered.content)) as wav:
            original = wav.readframes(wav.getnframes())
        for current in (job, repeated):
            events = [json.loads(line) for line in client.get(current["stream_url"], headers=auth).text.splitlines()]
            assert events[0]["provenance"] == events[-1]["provenance"] == provenance()
            assert b"".join(base64.b64decode(row["data_base64"]) for row in events[1:-1]) == original
        assert client.get(repeated["audio_url"], headers=auth).content == rendered.content

        result_path = resident.get(job["job_id"]).result.path
        result_path.write_bytes(bare)
        assert client.get(job["audio_url"], headers=auth).status_code == 503
        assert client.get(job["stream_url"], headers=auth).status_code == 503
        repaired = client.post("/api/voice/speak", json={**args, "profile": grant}).json()
        assert not repaired["cached"]
        assert detect_wav(client.get(repaired["audio_url"], headers=auth).content) == expected

        plain = client.post("/api/voice/speak", json={"text": "Voz normal.", "wait": True}).json()
        assert "provenance" not in plain
        assert detect_wav(client.get(plain["audio_url"]).content)["detected"] is False


@pytest.mark.parametrize("check_takes", [False, True])
def test_profile_cache_reuses_complete_wav_after_long_leading_pause(tmp_path, check_takes):
    engine = RecordingDouble()
    resident = ResidentVoice(tmp_path / "voice-cache", factory=lambda: engine, engine_id=engine.engine_id,
                             check_takes=check_takes, cache_transcriber=lambda *_: engine.observed[-1][0])
    app = create_app(PORT, data_dir=tmp_path, resident_voice=resident)
    with TestClient(app, base_url=ORIGIN) as client:
        record = create(client, allowed_apps=["hyde"])
        grant = next(row for row in record["grants"] if row["app_id"] == "hyde")
        args = {"profile": grant, "require_watermark": True, "wait": True,
                "conversation_id": "hyde-leading-pause", "text": "[[pause:1500ms]] Prueba de voz propia."}
        access = headers_for(grant)
        original = client.post("/api/voice/speak", json=args).raise_for_status().json()
        assert original["state"] == "succeeded" and not original["cached"] and not original["quality_warnings"]
        first_wav = client.get(original["audio_url"], headers=access).raise_for_status().content
        with wave.open(io.BytesIO(first_wav)) as wav:
            lead = round(wav.getframerate() * 1.5)
            pcm = wav.readframes(wav.getnframes())
            assert pcm[:2 * lead] == bytes(2 * lead)
        assert detect_wav(first_wav)["detected"]
        stream = client.get(original["stream_url"], headers=access).raise_for_status()
        events = [json.loads(line) for line in stream.iter_lines()]
        assert b"".join(base64.b64decode(event["data_base64"]) for event in events if event["type"] == "audio") == pcm
        cached_path = resident.get(original["job_id"]).result.path
        written = cached_path.stat().st_mtime_ns

        repeated = client.post("/api/voice/speak", json=args).raise_for_status().json()
        assert repeated["state"] == "succeeded" and repeated["cached"]
        assert len(engine.observed) == 1
        assert resident.get(repeated["job_id"]).result.path == cached_path
        assert cached_path.stat().st_mtime_ns == written
        assert client.get(repeated["audio_url"], headers=access).raise_for_status().content == first_wav
