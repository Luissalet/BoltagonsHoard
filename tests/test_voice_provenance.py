import base64
import io
import json
import wave

import pytest
from fastapi.testclient import TestClient

from cyrano_hoard.voice import PhraseCache
from cyrano_hoard.voice_engine import VoiceSettings
from cyrano_hoard.voice_provenance import (
    MARK_FRAMES, VERSION, WATERMARK, add_wav_metadata, detect_pcm, detect_wav, mark_pcm, provenance,
)
from test_voice_profiles import ORIGIN, create, headers_for, make_app


def wav_bytes(pcm):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 8_000, 0, "NONE", ""))
        wav.writeframes(pcm)
    return buffer.getvalue()


def test_pcm_mark_spans_packets_and_survives_lossless_rewrap():
    pcm = (b"\x00\x00\xff\x7f\x00\x80\xff\xff" * MARK_FRAMES)
    split = 17 * 2
    marked = mark_pcm(pcm[:split]) + mark_pcm(pcm[split:], 17)
    assert marked == mark_pcm(pcm)
    assert len(marked) == len(pcm) and marked[1::2] == pcm[1::2]
    assert all((left ^ right) <= 1 for left, right in zip(pcm[::2], marked[::2]))
    assert not detect_pcm(pcm)
    assert detect_wav(wav_bytes(marked[26:-18])) == {"version": VERSION, "detected": True, "metadata": None}
    assert not detect_pcm(marked[:(MARK_FRAMES - 1) * 2])


def test_metadata_alone_does_not_confirm_waveform(tmp_path):
    path = tmp_path / "declared.wav"
    path.write_bytes(wav_bytes(bytes(MARK_FRAMES * 4)))
    add_wav_metadata(path)
    assert detect_wav(path.read_bytes()) == {"version": VERSION, "detected": False, "metadata": provenance()}
    with pytest.raises(ValueError, match="Incomplete"):
        detect_wav(path.read_bytes()[:-1])


def test_hyde_profile_marks_new_and_cached_wav_and_stream(tmp_path):
    app, resident, engine = make_app(tmp_path)
    bare = wav_bytes(bytes(MARK_FRAMES * 4))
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
