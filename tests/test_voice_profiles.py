import asyncio
import base64
import io
import json
import math
import random
import shutil
import wave
from array import array
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from boltagon_hoard.hoard_link import bridge as transport
from boltagon_hoard.main import create_app
from boltagon_hoard.mcp import _DisplayNameBridge
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import ToneVoiceEngine, VoiceStopped
from boltagon_hoard.voice_profiles import PROFILE_VERSION

PORT = 59534
ORIGIN = f"http://127.0.0.1:{PORT}"
API = "/api/voice/profiles"
LINE = "El barco gira cerca de la luz."
CONVERSATION = "qa-conversation-1"


def clip(transcript=LINE, sound="good", rate=24_000):
    rng = random.Random(4014)
    values = array("h")
    for n in range(rate * 2):
        quiet = (n // (rate // 5)) % 4 == 0
        if sound == "clipped":
            value = 32767
        elif sound == "silence":
            value = 0
        elif sound == "noisy":
            value = rng.randint(-9000, 9000)
        else:
            value = 0 if quiet else round(5000 * math.sin(2 * math.pi * 200 * n / rate))
        values.append(value)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(values.tobytes())
    return {
        "audio": {"mime_type": "audio/wav", "data_base64": base64.b64encode(buffer.getvalue()).decode()},
        "transcript": transcript,
    }


def make_payload(**kwargs):
    return {
        "version": PROFILE_VERSION, "name": "Toma sintética",
        "consent": {"confirmed": True, "who": "Synthetic sample operator", "purpose": "Quality check", "source": "synthetic"},
        "clips": [clip(), clip("Seis cajas están listas.", rate=16_000)], "allowed_apps": ["vitruvius"],
        **kwargs,
    }


class TranscriptionDouble:
    gpu = None
    enabled = True

    def __init__(self):
        self.text = LINE
        self.calls = 0
        self.last_audio = None

    def recognize(self, content, *, language, prompt, hotwords, **_):
        assert content.startswith(b"RIFF")
        assert language == "es"
        assert prompt == hotwords == ""
        self.calls += 1
        self.last_audio = content
        return self.text, language, 2.0

    def close(self):
        pass


class RecordingDouble(ToneVoiceEngine):
    def __init__(self):
        super().__init__()
        self.observed = []

    def synthesize(self, text, settings, stop):
        reference = settings.reference
        self.observed.append((text, reference.transcript if reference else None))
        if reference:
            assert reference.wav.exists()
        return super().synthesize(text, settings, stop)


def make_app(tmp_path, engine=None, stt=None):
    engine = engine or RecordingDouble()
    voice = ResidentVoice(tmp_path / "voice-cache", factory=lambda: engine, engine_id=engine.engine_id)
    app = create_app(PORT, data_dir=tmp_path, resident_voice=voice, resident_stt=stt)
    return app, voice, engine


def create(client, **kwargs):
    response = client.post(API + "/create", json=make_payload(**kwargs))
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def delete(client, record):
    return client.post(API + "/delete", json={
        "profile_id": record["profile"]["profile_id"], "undo_token": record["undo_token"],
    })


def headers_for(grant):
    return {"X-Voice-App": grant["app_id"], "X-Voice-Key": grant["key"]}


def test_own_voice_requires_consent_and_records_the_authorized_purpose(tmp_path):
    app, _, _ = make_app(tmp_path)
    consent = {"source": "own_voice", "who": "Sample operator", "purpose": "Local narration"}
    with TestClient(app, base_url=ORIGIN) as client:
        denied = client.post(API + "/create", json=make_payload(consent={**consent, "confirmed": False}))
        assert denied.status_code == 422
        assert not (tmp_path / "voice-profiles").exists()
        person = client.post(API + "/create", json=make_payload(consent={**consent, "source": "third_party", "confirmed": True}))
        assert person.status_code == 422
        record = create(client, consent={**consent, "confirmed": True}, allowed_apps=[])
        owner, = record["grants"]
        saved = record["profile"]["consent"]
        assert saved["when"].endswith("+00:00")
        assert saved["source"] == "own_voice"
        assert saved["who"] == consent["who"] and saved["purpose"] == consent["purpose"]
        assert saved["statement"]["es"] == "Esta es mi propia voz, la grabo yo y autorizo su uso para Local narration en este equipo."
        assert saved["statement"]["en"] == "This is my own voice, I recorded it myself, and I authorise its use for Local narration on this device."
        check = client.post(API + "/test", json={"profile": {**owner, "app_id": "unknown-app"},
                                                 "conversation_id": "consent-check", "text": LINE})
        assert check.status_code == 403
        assert delete(client, record).status_code == 200


def test_profile_persists_has_per_app_grants_and_erases_wav_and_cache(tmp_path):
    app, _, engine = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        record = create(client)
        owner, allowed = record["grants"]
        profile_id = record["profile"]["profile_id"]
        path = tmp_path / "voice-profiles" / profile_id
        metadata = json.loads((path / "profile.json").read_text(encoding="utf-8"))
        assert record["version"] == PROFILE_VERSION
        assert record["profile"]["consent"]["when"].endswith("+00:00")
        assert record["profile"]["consent"]["purpose"] == "Quality check"
        assert record["profile"]["clip_count"] == 2
        assert all(key not in str(metadata) for key in (owner["key"], allowed["key"], record["undo_token"]))
        with wave.open(str(path / "reference.wav"), "rb") as reference:
            assert reference.getframerate() == 24_000
            assert reference.getnframes() == 24_000 * 4 + 6_000

    app, _, engine = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post(API + "/list", json={}).json()["profiles"] == []
        spoofed = {**allowed, "app_id": "prospero"}
        assert client.post(API + "/list", json={"grants": [spoofed]}).json()["profiles"] == []
        listing = client.post(API + "/list", json={"grants": [allowed]}).json()["profiles"][0]
        assert listing["profile_id"] == profile_id and "consent" not in listing
        assert client.post(API + "/list", json={"grants": [allowed, owner]}).json()["profiles"] == [record["profile"]]
        body = {"conversation_id": CONVERSATION, "text": "Mide 25 €.", "wait": True}
        assert client.post(API + "/test", json={**body, "profile": spoofed}).status_code == 403
        assert client.post("/api/voice/speak", json={**body, "voice": "profile:" + profile_id}).status_code == 403
        test = client.post(API + "/test", json={**body, "profile": allowed})
        assert test.status_code == 200, test.text
        job = test.json()["job"]
        assert job["state"] == "succeeded" and job["path"] is None
        assert engine.observed == [("Mide veinticinco euros.", LINE + " Seis cajas están listas.")]
        for url in (job["audio_url"], job["stream_url"], job["status_url"]):
            assert client.get(url).status_code == 403
            assert client.get(url, headers=headers_for(owner)).status_code == 403
            assert client.get(url, headers=headers_for(allowed)).status_code == 200
        audio = client.get(job["audio_url"], headers=headers_for(allowed))
        assert audio.content.startswith(b"RIFF") and audio.headers["cache-control"] == "no-store"
        cached = client.post("/api/voice/speak", json={**body, "profile": allowed}).json()
        assert cached["cached"]
        assert list((path / "cache").glob("*.wav"))
        conflict = client.post("/api/voice/speak", json=body)
        assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "voice_conversation_mismatch"
        assert client.post(API + "/delete", json={"profile_id": profile_id, "undo_token": allowed["key"]}).status_code == 403
        assert delete(client, record).json() == {"version": PROFILE_VERSION, "profile_id": profile_id, "deleted": True}
        assert not path.exists()
        assert client.get(job["audio_url"], headers=headers_for(allowed)).status_code == 404
        assert client.post(API + "/test", json={**body, "profile": allowed}).status_code == 403
        assert client.post("/api/voice/speak", json=body).status_code == 409


def test_local_file_transcription_cannot_read_profile_reference_or_cache(tmp_path):
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        record = create(client, clips=[clip()])
        grant = record["grants"][0]
        profile = tmp_path / "voice-profiles" / grant["profile_id"]
        test = client.post(API + "/test", json={"profile": grant, "conversation_id": CONVERSATION,
                                               "text": "Prueba de audio sintético.", "wait": True})
        assert test.status_code == 200, test.text
        cached, = (profile / "cache").glob("*.wav")
        reference = profile / "reference.wav"
        ordinary = tmp_path / "ordinary.wav"
        ordinary.write_bytes(reference.read_bytes())
        bearer = {"Authorization": "Bearer " + (tmp_path / "mcp-token").read_text().strip()}

        def call(name, arguments):
            return client.post("/api/agent/call", headers=bearer, json={"name": name, "arguments": arguments})

        assert client.post("/api/speech/transcribe", json={"path": str(reference)}).status_code == 401
        assert client.post("/api/speech/transcribe", headers=bearer, json={"path": str(ordinary)}).status_code == 200
        session = client.post("/api/dictation/sessions", json={}).json()["session_id"]
        previous_calls = stt.calls
        for path in (reference, cached, profile / "cache" / ".." / "reference.wav"):
            args = {"path": str(path)}
            failures = [
                client.post("/api/speech/transcribe", headers=bearer, json=args),
                call("speech_transcribe", args),
                call("dictation_audio", args),
                call("dictation_session_turn", {"session_id": session, "revision": 0, **args}),
                client.post("/api/agent/transcribe_file", headers=bearer, json=args),
                call("transcribe_file", args),
            ]
            for denied in failures:
                assert denied.status_code == 403 and "profile_private_audio" in denied.text, denied.text
        assert stt.calls == previous_calls
        legacy = {"text": "Prueba.", "voice": "profile:" + grant["profile_id"]}
        for denied in (call("voice_tts", legacy), client.post("/api/agent/voice_tts", headers=bearer, json=legacy)):
            assert denied.status_code == 403 and "profile_forbidden" in denied.text, denied.text


@pytest.mark.parametrize("directory_removed", [False, True])
def test_delete_recovers_after_late_failure_and_restart(tmp_path, monkeypatch, directory_removed):
    app, _, _ = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        record = create(client, clips=[clip()])
        grant = record["grants"][0]
        folder = tmp_path / "voice-profiles" / grant["profile_id"]
        test = {"profile": grant, "conversation_id": CONVERSATION, "text": "Prueba", "wait": True}
        assert client.post(API + "/test", json=test).status_code == 200
        assert list((folder / "cache").glob("*.wav"))
        original_rmtree = shutil.rmtree

        def fail_late(path, *args, **kwargs):
            if Path(path) != folder:
                return original_rmtree(path, *args, **kwargs)
            for child in folder.iterdir():
                if child.is_dir():
                    original_rmtree(child)
                else:
                    child.unlink()
            if directory_removed:
                folder.rmdir()
            raise PermissionError("Synthetic late deletion failure")

        with monkeypatch.context() as fault:
            fault.setattr(shutil, "rmtree", fail_late)
            failure = delete(client, record)
        assert failure.status_code == 503
        assert failure.json()["detail"]["code"] == "profile_delete_failed"
        assert not (folder / "profile.json").exists()
        assert folder.exists() is not directory_removed
        assert client.post(API + "/list", json={"grants": [grant]}).json()["profiles"] == []
        assert client.post(API + "/test", json=test).status_code == 403

    app, _, _ = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        assert delete(client, {**record, "undo_token": grant["key"]}).status_code == 403
        assert delete(client, record).status_code == 200
        assert delete(client, record).status_code == 200
        assert not list(folder.parent.iterdir())


def test_restart_keeps_voice_fixed_and_deletion_closes_conversation(tmp_path):
    app, _, _ = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        record = create(client)
        grant = record["grants"][0]
        test = {"profile": grant, "conversation_id": CONVERSATION, "text": "Una toma breve.", "wait": True}
        assert client.post(API + "/test", json=test).status_code == 200
    app, _, _ = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/voice/speak", json={"text": "Hola.", "conversation_id": CONVERSATION}).status_code == 409
        assert client.post(API + "/test", json=test).status_code == 200
        assert delete(client, record).status_code == 200
        bindings = (tmp_path / "voice-conversations.json").read_text(encoding="utf-8")
        assert record["profile"]["profile_id"] not in bindings and CONVERSATION not in bindings
    app, _, _ = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/voice/speak", json={"text": "Hola.", "conversation_id": CONVERSATION}).status_code == 409


def test_default_voice_also_pins_a_conversation(tmp_path):
    app, _, _ = make_app(tmp_path)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/voice/speak", json={"text": "Hola.", "conversation_id": CONVERSATION}).status_code == 200
        record = create(client)
        result = client.post(API + "/test", json={"profile": record["grants"][0],
                                                  "text": "Hola.", "conversation_id": CONVERSATION})
        assert result.status_code == 409 and result.json()["detail"]["code"] == "voice_conversation_mismatch"
        assert client.post("/api/voice/speak", json={"text": "Existing caller"}).status_code == 200


def test_guided_takes_reject_bad_audio_and_mismatched_transcript(tmp_path):
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        guide = client.get(API + "/guide").json()
        assert guide["script_version"] == "cyrano.voice-reading/v1"
        assert len(guide["passes"]) == 3
        for sound, error in (("silence", "profile_silence"), ("clipped", "profile_clipping"), ("noisy", "profile_noise")):
            reply = client.post(API + "/takes/check", json={"clip": clip(sound=sound)})
            assert reply.status_code == 422 and reply.json()["detail"]["code"] == error
            assert reply.json()["detail"]["details"]["quality"]["duration_s"] == 2
        assert stt.calls == 0
        reply = client.post(API + "/takes/check", json={"clip": clip("Mejor el tren nocturno.")})
        assert reply.status_code == 422 and reply.json()["detail"]["code"] == "profile_transcript_mismatch"
        stt.text = "El barco gira cerca de la luz"
        reply = client.post(API + "/takes/check", json={"clip": clip()})
        assert reply.status_code == 200 and reply.json()["word_errors"] == 0
        stt.text = "El barco gira cerca de la luna"
        long_reading = ("El barco gira cerca de la luz. " + "Hay viento sobre el agua.")
        stt.text += ". Hay viento sobre el agua."
        reply = client.post(API + "/takes/check", json={"clip": clip(long_reading)})
        assert reply.status_code == 422 and reply.json()["detail"]["details"]["word_errors"] == 1
        reply = client.post(API + "/create", json=make_payload(clips=[clip("Mejor el tren nocturno.")], guided=True))
        assert reply.status_code == 422 and reply.json()["detail"]["details"]["clip"] == 1
        reply = client.post(API + "/create", json=make_payload(consent={**make_payload()["consent"], "source": "human"}))
        assert reply.status_code == 422
        assert not (tmp_path / "voice-profiles").exists()


def test_guided_spanish_numbers_accept_equivalent_currency_format_and_reject_changes(tmp_path):
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        reading = client.get(API + "/guide").json()["passes"][1]["spoken"]
        stt.text = "El 28 de abril, a las 9 y 35, pese 3,5 kilos. En la caja quedaron 16,42 euros."
        take = {"clip": clip(reading)}
        accepted = client.post(API + "/takes/check", json=take)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["word_errors"] == 0
        for original, changed in (("16,42", "17,42"), ("28", "27")):
            correct = stt.text
            stt.text = correct.replace(original, changed)
            rejected = client.post(API + "/takes/check", json=take)
            assert rejected.status_code == 422
            assert rejected.json()["detail"]["code"] == "profile_transcript_mismatch"
            stt.text = correct


def test_guided_spanish_hours_accept_a_dot_but_keep_the_value(tmp_path):
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        take = {"clip": clip("Llegaré mañana sobre las 18:20 si no hay tráfico.")}
        stt.text = "Llegaré mañana sobre las 18.20 si no hay tráfico."
        assert client.post(API + "/takes/check", json=take).json()["word_errors"] == 0
        stt.text = "Llegaré mañana sobre las 18.25 si no hay tráfico."
        assert client.post(API + "/takes/check", json=take).json()["detail"]["code"] == "profile_transcript_mismatch"


def test_delete_cancels_active_jobs_without_leaving_references(tmp_path):
    class HeldEngine(RecordingDouble):
        started = Event()

        def synthesize(self, text, settings, stop):
            self.started.set()
            assert stop.wait(5)
            raise VoiceStopped()

    engine = HeldEngine()
    app, voice, _ = make_app(tmp_path, engine=engine)
    with TestClient(app, base_url=ORIGIN) as client:
        record = create(client)
        grant = record["grants"][0]
        body = {"profile": grant, "text": "Falta poco.", "conversation_id": CONVERSATION}
        first = client.post(API + "/test", json=body).json()["job"]
        assert engine.started.wait(2)
        second = client.post(API + "/test", json=body).json()["job"]
        running, queued = voice.get(first["job_id"]), voice.get(second["job_id"])
        assert delete(client, record).status_code == 200
        for job in (running, queued):
            assert voice.view(job)["state"] == "cancelled"
            assert job.settings.reference is None and not job.clips and not job.text
        assert not (tmp_path / "voice-profiles" / grant["profile_id"]).exists()


def test_mcp_bridge_discovers_and_calls_profile_tools(tmp_path, monkeypatch):
    monkeypatch.delenv("CYRANO_TOKEN", raising=False)
    monkeypatch.setenv("CYRANO_TOKEN_FILE", str(tmp_path / "mcp-token"))
    app, _, _ = make_app(tmp_path, stt=TranscriptionDouble())
    with TestClient(app, base_url=ORIGIN) as client:
        bridge = _DisplayNameBridge(app="cyrano", service="cyrano-hoard", package="boltagon_hoard", default_port=PORT,
                                   base_url=ORIGIN, token_file=tmp_path / "mcp-token", autostart=False)

        def get(url, timeout):
            assert url.startswith(ORIGIN)
            return client.get(urlsplit(url).path).json()

        async def post(url, payload, headers, timeout, *_):
            assert url.startswith(ORIGIN)
            response = await asyncio.to_thread(client.post, urlsplit(url).path, json=payload, headers=headers)
            return response.status_code, response.json(), response.text

        monkeypatch.setattr(transport, "_get_blocking", get)
        monkeypatch.setattr(transport, "_post", post)

        async def run():
            async with create_connected_server_and_client_session(bridge.build_server()) as session:
                names = {tool.name for tool in (await session.list_tools()).tools}
                expected = {"voice_profile_" + action for action in ("create", "list", "delete", "test", "check_take")}
                assert expected <= names

                async def call(action, args):
                    response = await session.call_tool("voice_profile_" + action, {"version": PROFILE_VERSION, **args})
                    assert not response.isError, response
                    return response.structuredContent

                checked = await call("check_take", {"clip": clip(), "preview": True})
                assert checked["word_errors"] == 0 and checked["preview_audio"]["mime_type"] == "audio/wav"
                result = await call("create", make_payload(clips=[clip()]))
                profile_id = result["profile"]["profile_id"]
                grant = result["grants"][0]
                assert (await call("list", {"grants": [grant]}))["profiles"] == [result["profile"]]
                test = await call("test", {"profile": grant, "conversation_id": CONVERSATION,
                                           "text": "Prueba local.", "wait": True})
                assert test["version"] == PROFILE_VERSION and test["job"]["state"] == "succeeded"
                assert (await call("delete", {"profile_id": profile_id, "undo_token": result["undo_token"]}))["deleted"]

        asyncio.run(run())


def pcm_clip(values, channels=1, rate=24_000, **fields):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((channels, 2, rate, 0, "NONE", ""))
        wav.writeframes(values.tobytes())
    return {"audio": {"mime_type": "audio/wav", "data_base64": base64.b64encode(audio.getvalue()).decode("ascii")},
            "transcript": LINE, **fields}


def audio_samples(data):
    with wave.open(io.BytesIO(data), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24_000)
        return array("h", wav.readframes(wav.getnframes()))


@pytest.mark.parametrize("source", ["alternating", "isolated-channel"])
def test_prepared_audio_is_checked_and_is_the_only_reference_written(tmp_path, source):
    rate = 24_000
    target = audio_samples(base64.b64decode(clip()["audio"]["data_base64"]))
    other = array("h", (round(14_000 * math.sin(2 * math.pi * 353 * n / rate)) for n in range(rate)))
    if source == "alternating":
        material = target[:rate] + other + target[rate:]
        clip_body = pcm_clip(material, cleanup={"keep": [{"start_ms": 0, "end_ms": 1000},
                                                        {"start_ms": 2000, "end_ms": 3000}]})
        excluded = rate
    else:
        other[:80] = array("h", [32767]) * 80
        material = array("h", (sample for n, value in enumerate(target) for sample in (other[n % rate], value)))
        clip_body = pcm_clip(material, channels=2, cleanup={"channel": 2})
        excluded = 0
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        check = client.post(API + "/takes/check", json={"clip": clip_body, "preview": True})
        assert check.status_code == 200, check.text
        assert check.headers["cache-control"] == "no-store"
        reply = check.json()
        preview = base64.b64decode(reply["preview_audio"]["data_base64"])
        assert stt.last_audio == preview
        assert reply["cleanup"]["excluded_frames"] == excluded
        assert reply["quality"]["duration_s"] == 2
        assert reply["word_errors"] == 0
        assert not (tmp_path / "voice-profiles").exists()
        samples = audio_samples(preview)
        assert max(map(abs, samples)) <= 5000
        assert samples[rate // 2:rate // 2 + 100] == target[rate // 2:rate // 2 + 100]
        created = create(client, clips=[clip_body], guided=False)
        assert stt.calls == 2  # Speaker selection always verifies the retained text.
        folder = tmp_path / "voice-profiles" / created["profile"]["profile_id"]
        assert (folder / "reference.wav").read_bytes() == preview
        assert set(p.name for p in folder.iterdir()) == {"reference.wav", "profile.json"}
        assert created["profile"]["takes"][0]["cleanup"] == reply["cleanup"]
        shared = client.post(API + "/list", json={"grants": [created["grants"][1]]}).json()["profiles"][0]
        assert "takes" not in shared


def test_bad_speaker_intervals_and_stereo_default_are_rejected_before_recognition(tmp_path):
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    mono = clip()
    stereo = pcm_clip(array("h", [0]) * 48_000, channels=2)
    invalid = [
        (stereo, "profile_channel_required"),
        ({**mono, "cleanup": {"keep": [{"start_ms": 0, "end_ms": 1200},
                                       {"start_ms": 1000, "end_ms": 2000}]}}, "profile_invalid_speaker_intervals"),
        ({**mono, "cleanup": {"keep": [{"start_ms": 1100, "end_ms": 2100}]}}, "profile_invalid_speaker_intervals"),
    ]
    with TestClient(app, base_url=ORIGIN) as client:
        for malformed, code in invalid:
            result = client.post(API + "/create", json=make_payload(clips=[mono, malformed]))
            assert result.status_code == 422
            assert result.json()["detail"]["code"] == code
            assert result.json()["detail"]["details"]["clip"] == 2
    assert stt.calls == 0 and not (tmp_path / "voice-profiles").exists()


def test_take_reports_noise_improvement_and_still_rejects_sustained_noise_and_clipping(tmp_path):
    rate = 24_000
    rng = random.Random(4142)
    target = audio_samples(base64.b64decode(clip()["audio"]["data_base64"]))
    noisy = array("h", (sample + rng.randint(-800, 800) for sample in target))
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        reply = client.post(API + "/takes/check", json={
            "clip": pcm_clip(noisy, cleanup={"denoise": True}),
        })
        assert reply.status_code == 200, reply.text
        analysis = reply.json()
        assert "preview_audio" not in analysis
        assert analysis["cleanup"]["denoise_applied"]
        assert analysis["quality"]["noise_dbfs"] < analysis["cleanup"]["before"]["noise_dbfs"] - 4
        assert abs(analysis["quality"]["level_dbfs"] - analysis["cleanup"]["before"]["level_dbfs"]) < 1

        for sound, code in [("noisy", "profile_noise"), ("clipped", "profile_clipping")]:
            bad = client.post(API + "/takes/check", json={
                "clip": {**clip(sound=sound), "cleanup": {"denoise": True}}, "preview": True,
            })
            assert bad.status_code == 422
            failure = bad.json()["detail"]
            assert failure["code"] == code and failure["details"]["message_es"]
            assert not failure["details"]["cleanup"]["denoise_applied"]
            assert "preview_audio" not in failure["details"]


def test_selected_track_must_match_supplied_transcript_even_in_regular_profile_creation(tmp_path):
    stt = TranscriptionDouble()
    stt.text = "Habla otra voz."
    app, _, _ = make_app(tmp_path, stt=stt)
    chosen = {**clip(), "cleanup": {"keep": [{"start_ms": 0, "end_ms": 1000}]}}
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.post(API + "/create", json=make_payload(clips=[chosen]))
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "profile_transcript_mismatch"
        assert response.json()["detail"]["details"]["clip"] == 1
    assert stt.calls == 1 and not (tmp_path / "voice-profiles").exists()


@pytest.mark.parametrize("action", ["check", "create"])
@pytest.mark.parametrize("edge", ["start", "end"])
def test_clipping_at_selected_edge_is_rejected_unless_discarded(tmp_path, action, edge):
    samples = audio_samples(base64.b64decode(clip()["audio"]["data_base64"]))
    damaged = slice(0, 80) if edge == "start" else slice(-80, None)
    samples[damaged] = array("h", [32767]) * 80
    raw = pcm_clip(samples)
    full = {"start_ms": 0, "end_ms": 2000}
    trimmed = {"start_ms": 10, "end_ms": 2000} if edge == "start" else {"start_ms": 0, "end_ms": 1990}
    stt = TranscriptionDouble()
    app, _, _ = make_app(tmp_path, stt=stt)
    with TestClient(app, base_url=ORIGIN) as client:
        def send(take):
            if action == "create":
                return client.post(API + "/create", json=make_payload(clips=[take]))
            return client.post(API + "/takes/check", json={"clip": take, "preview": True})

        for take in (raw, {**raw, "cleanup": {"keep": [full], "denoise": True}}):
            rejected = send(take)
            assert rejected.status_code == 422, rejected.text[:300]
            detail = rejected.json()["detail"]
            assert detail["code"] == "profile_clipping"
            metrics = detail["details"]
            assert metrics["quality"]["clipped_fraction"] == pytest.approx(80 / 48_000, abs=0.000001)
            assert "preview_audio" not in metrics
            if "cleanup" in metrics:
                assert metrics["cleanup"]["excluded_frames"] == 0
                assert not metrics["cleanup"]["denoise_applied"]
            if action == "create":
                assert metrics["clip"] == 1
        assert stt.calls == 0 and not (tmp_path / "voice-profiles").exists()

        accepted = send({**raw, "cleanup": {"keep": [trimmed], "denoise": True}})
        assert accepted.status_code == (201 if action == "create" else 200), accepted.text[:300]
        record = accepted.json()
        if action == "create":
            report = record["profile"]["takes"][0]
            folder = tmp_path / "voice-profiles" / record["profile"]["profile_id"]
            audio = (folder / "reference.wav").read_bytes()
            assert delete(client, record).status_code == 200
            assert not folder.exists()
        else:
            report = record
            audio = base64.b64decode(record["preview_audio"]["data_base64"])
        assert report["quality"]["clipped_fraction"] == report["cleanup"]["before"]["clipped_fraction"] == 0
        assert report["cleanup"]["excluded_frames"] == 240
        assert len(audio_samples(audio)) == 47_760
        assert max(map(abs, audio_samples(audio))) < 32760
        assert stt.calls == 1 and stt.last_audio == audio
