import asyncio
import json
import wave
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from boltagon_hoard import APP_ID, SERVICE, hub_client, main
from boltagon_hoard.hoard_link import _hubclient, bridge, fam_media, family
from boltagon_hoard.hoard_link.agentkit import AppError, Tool, ann
from boltagon_hoard.mcp import _DisplayNameBridge
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_engine import ToneVoiceEngine
from boltagon_hoard.voice_gateway import VoiceTtsArgs

HUB = "http://127.0.0.1:9"
ORIGIN = "http://127.0.0.1:59479"
JOB = "funes-job-1"
AMBIGUOUS = {"ok": False, "status": None, "contract": "shared",
             "error": "voice provider not reachable or tool unavailable"}
UNCERTAIN = {"ok": False, "status": 502, "contract": "shared", "submission_unknown": True,
             "error": "TimeoutError: timed out"}


def answer(result):
    return 200, {"ok": True, "result": result}, ""


def wave_file(path):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 8_000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x01" * 80)
    return str(path)


@pytest.fixture
def open_gateway(tmp_path, monkeypatch):
    def open_app(fake_hub, **kwargs):
        def transport(url, body=None, *, headers, timeout):
            token = (tmp_path / "mcp-token").read_text().strip()
            assert headers["Authorization"] == f"Bearer {token}"
            if body is None:
                return fake_hub(url, None, {})
            assert timeout > body["timeout_s"]
            return fake_hub(url, body["tool"], body["arguments"])

        monkeypatch.setattr(hub_client, "fetch_detailed", transport)
        if "resident_voice" not in kwargs:
            kwargs["resident_voice"] = ResidentVoice(
                tmp_path / "resident", factory=ToneVoiceEngine, engine_id=ToneVoiceEngine.engine_id,
            )
        app = main.create_app(59479, data_dir=tmp_path, hub_client=hub_client.HubClient(HUB), **kwargs)
        return TestClient(app, base_url=ORIGIN)

    return open_app


def auth(data):
    return {"Authorization": "Bearer " + (data / "mcp-token").read_text().strip()}


def call(client, data, name, arguments):
    return client.post("/api/agent/call", headers=auth(data), json={"name": name, "arguments": arguments})


def patch_voice_speak(monkeypatch, handler):
    class SpeakArguments(VoiceTtsArgs):
        wait: bool = False

    public = Tool("voice_speak", "Test the public resident tool", SpeakArguments, ann(), handler)
    entry_points = main.voice_entry_points

    def install(voice, profiles, speech, dictionaries):
        router, tools = entry_points(voice, profiles, speech, dictionaries)
        return router, tuple(public if tool.name == public.name else tool for tool in tools)

    monkeypatch.setattr(main, "voice_entry_points", install)


def test_remapped_family_keeps_explicit_stt_and_uses_normalized_resident_tts(open_gateway, tmp_path, monkeypatch):
    audio = wave_file(tmp_path / "fixture.wav")
    words = [{"word": "Café", "start_s": 0.1, "end_s": 0.3}]
    done = {"job_id": JOB, "status": "done", "progress": 1.0, "engine": "whisper", "language": "es",
            "duration_s": 0.4, "text": "Café", "segments": [{"start_s": 0.1, "end_s": 0.3, "text": "Café", "words": words}]}
    routes, rendered = [], []

    def provider(url, tool, args):
        routes.append((url, tool, args))
        assert url == f"{HUB}/api/apps/funes/call" and tool == "transcribe_file"
        assert args["wait_s"] == 0 and args["path"] == audio
        return answer(done)

    class RecordingTone(ToneVoiceEngine):
        def synthesize(self, text, settings, stop):
            rendered.append((text, settings))
            return super().synthesize(text, settings, stop)

    def no_link(*_a, **_k):
        pytest.fail("A voice route used Link.tts or local STT after the family remap")

    monkeypatch.setattr(fam_media._s, "default_link", no_link)
    monkeypatch.setattr(fam_media, "_local_speak", no_link)
    monkeypatch.setattr(fam_media, "_local_transcribe", no_link)
    monkeypatch.setattr(fam_media, "FUNES", "boltagon")
    monkeypatch.setattr(fam_media, "PROSPERO", "boltagon")
    voice = ResidentVoice(tmp_path / "voice", factory=RecordingTone, engine_id=ToneVoiceEngine.engine_id)

    with open_gateway(provider, resident_voice=voice) as client:
        names = {tool["name"] for tool in client.get("/api/agent/tools").json()["tools"]}
        assert {"transcribe_file", "transcribe_status", "transcribe_cancel", "voice_tts", "speech_transcribe",
                "dictation_understand", "dictation_session_open", "voice_speak", "voice_status", "voice_cancel",
                "speech_normalize"} <= names

        ingress = []

        def consumer_route(app, tool, args, *, timeout):
            assert app == "boltagon"
            ingress.append(tool)
            response = call(client, tmp_path, tool, args)
            assert response.status_code == 200, response.text
            return {"ok": True, "status": 200, "result": response.json()}

        monkeypatch.setattr(family, "call", consumer_route)
        recognized = fam_media.transcribe(audio, language="es", timeout_s=5, local_fallback=False)
        assert recognized["ok"] and recognized["segments"][0]["words"] == words
        synthesized = fam_media.speak("Importe de 25 €.", voice="default", lang="es", speed=1.2)
        assert synthesized["ok"] and synthesized["engine_id"] == "tone-double"
        with wave.open(synthesized["path"], "rb") as wav:
            assert wav.getnframes() > 0
        assert ingress == ["transcribe_file", "voice_tts"]

        quick = call(client, tmp_path, "speech_transcribe", {"path": audio, "initial_prompt": "Café"})
        assert quick.status_code == 200 and quick.json()["text"] == "Café"
        typed = call(client, tmp_path, "dictation_understand", {"text": "Concepto café"})
        assert typed.status_code == 200 and typed.json()["version"] == "cyrano.dictation/v0"

    assert len(routes) == 2 and routes[0][2]["word_timestamps"] is True
    assert routes[1][2]["word_timestamps"] is False and routes[1][2]["initial_prompt"] == "Café"
    assert len(rendered) == 1
    text, settings = rendered[0]
    assert "veinticinco euros" in text.lower()
    assert settings.voice == "default" and settings.lang == "es-ES" and settings.speed == 1.2


def test_long_job_wait_loss_silence_and_cancel_keep_the_same_id(open_gateway, tmp_path):
    seen = []
    silent = {"job_id": JOB, "status": "done", "progress": 1.0, "engine": "whistle", "text": "",
              "language": "es", "duration_s": 1.0, "segments": [], "stats": {"no_speech": True}}

    def provider(url, tool, args):
        assert url.endswith("/apps/funes/call")
        seen.append((tool, args))
        if tool == "transcribe_file":
            return answer({"job_id": JOB, "status": "queued", "progress": 0.0, "engine": "whistle"})
        assert args["job_id"] == JOB
        if tool == "transcribe_status" and args["wait_s"] == 150:
            return None, None, "timeout"
        if tool == "transcribe_cancel":
            return answer({"job_id": JOB, "status": "done"})
        return answer(silent)

    with open_gateway(provider) as client:
        reply = call(client, tmp_path, "transcribe_file", {
            "path": str(tmp_path / "fixture.mp4"), "language": "es", "engine": "whistle",
            "model": "small", "word_timestamps": False, "initial_prompt": "Ángeles", "vad": False, "wait_s": 150,
        })
        assert reply.status_code == 200
        view = reply.json()
        assert view["job_id"] == JOB and view["progress"] == 0.0 and view["status"] == "queued"
        assert view["wait_error"]["code"] == "timeout"
        assert call(client, tmp_path, "transcribe_status", {"job_id": JOB}).json() == silent
        for _ in range(2):
            cancelled = call(client, tmp_path, "transcribe_cancel", {"job_id": JOB})
            assert cancelled.status_code == 200 and cancelled.json() == {"job_id": JOB, "status": "done"}

    assert [tool for tool, _ in seen] == ["transcribe_file", "transcribe_status", "transcribe_status",
                                        "transcribe_cancel", "transcribe_cancel"]
    assert seen[0][1] == {
        "path": str(tmp_path / "fixture.mp4"), "language": "es", "engine": "whistle", "model": "small",
        "word_timestamps": False, "initial_prompt": "Ángeles", "vad": False, "wait_s": 0,
    }


@pytest.mark.parametrize("wire,code,kind,http_status,unknown", [
    ((200, UNCERTAIN, ""), "timeout", "timeout", 504, True),
    ((409, {"ok": False, "status": 409, "error": "module_disabled"}, ""), "module_disabled", "app_down", 409, False),
    ((404, {"ok": False, "status": 404, "error": "Unknown Funes tool"}, ""), "tool_missing", "tool_missing", 404, False),
    ((None, None, "unreachable"), "hub_down", "hub_down", 503, False),
    ((None, None, "timeout"), "timeout", "timeout", 504, True),
    ((500, {"ok": False, "status": 500, "error": "CUDA inference error"}, ""), "inference_failed", "inference_failed", 502, False),
])
def test_gateway_failure_is_typed_and_never_retries(open_gateway, tmp_path, wire, code, kind, http_status, unknown):
    seen = []

    def provider(url, tool, _args):
        seen.append((url, tool))
        return wire

    with open_gateway(provider) as client:
        response = call(client, tmp_path, "transcribe_file", {"path": str(tmp_path / "fixture.wav")})
    assert response.status_code == http_status
    data = response.json()
    assert data["code"] == code and data["kind"] == kind and data["provider"] == "funes"
    assert data["details"].get("outcome_unknown", False) is unknown
    assert seen == [(f"{HUB}/api/apps/funes/call", "transcribe_file")]


@pytest.mark.parametrize("catalogue,code,http_status", [
    ((200, {"ok": True, "tools": [{"name": "transcribe_status"}]}, ""), "tool_missing", 404),
    ((200, {"ok": False, "error": "Connection refused"}, ""), "app_down", 503),
])
def test_ambiguous_provider_failure_checks_catalogue_without_resubmitting(open_gateway, tmp_path, catalogue, code, http_status):
    seen = []

    def provider(url, tool, _args):
        seen.append((url, tool))
        return (200, AMBIGUOUS, "") if tool else catalogue

    with open_gateway(provider) as client:
        response = call(client, tmp_path, "transcribe_file", {"path": str(tmp_path / "fixture.wav")})
    assert response.status_code == http_status and response.json()["code"] == code
    assert seen == [(f"{HUB}/api/apps/funes/call", "transcribe_file"), (f"{HUB}/api/apps/funes/tools", None)]


@pytest.mark.parametrize("status,message,uncertain,code", [
    (502, "RemoteDisconnected: Remote end closed connection without response", True, "outcome_unknown"),
    (400, "'missing' is not an installed speech engine here", False, "unknown_engine"),
    (400, "no text-to-speech engine is installed", False, "tts_not_installed"),
])
def test_shared_transport_preserves_legacy_synthesis_error_types(monkeypatch, status, message, uncertain, code):
    seen = []

    def transport(url, body, **_options):
        seen.append((url, body["tool"]))
        return 200, {"ok": False, "status": status, "error": message, "submission_unknown": uncertain}, ""

    monkeypatch.setattr(hub_client, "fetch_detailed", transport)
    with pytest.raises(AppError) as failure:
        hub_client.HubClient(HUB).call_app("prospero", "voice_tts", {"text": "Hola"}, token="fixture", timeout_s=10)
    assert failure.value.code == code
    assert failure.value.details.get("outcome_unknown", False) is uncertain
    assert seen == [(f"{HUB}/api/apps/prospero/call", "voice_tts")]


def test_failed_inference_is_a_queryable_terminal_job(open_gateway, tmp_path):
    failed = {"job_id": JOB, "status": "error", "progress": 0.7, "engine": "whisper", "error": "decoder failed"}
    with open_gateway(lambda *_: answer(failed)) as client:
        reply = call(client, tmp_path, "transcribe_status", {"job_id": JOB})
    assert reply.status_code == 200 and reply.json() == {**failed, "kind": "inference_failed"}


def test_quick_transcription_preserves_submission_uncertainty(open_gateway, tmp_path):
    source = wave_file(tmp_path / "fixture.wav")
    calls = []

    def provider(url, tool, args):
        calls.append(tool)
        assert url == f"{HUB}/api/apps/funes/call" and tool == "transcribe_file"
        return 200, UNCERTAIN, ""

    with open_gateway(provider) as client:
        result = call(client, tmp_path, "speech_transcribe", {"path": source})
    assert result.status_code == 503
    assert result.json()["details"]["cause"] == "timeout"
    assert result.json()["details"]["outcome_unknown"] is True
    assert calls == ["transcribe_file"]


def test_tts_rejects_unreadable_wav_from_resident(open_gateway, tmp_path, monkeypatch):
    bad = tmp_path / "broken.wav"
    bad.write_bytes(b"not a waveform")
    patch_voice_speak(monkeypatch, lambda _, args: {"ok": True, "path": str(bad), "engine_id": "test"})
    with open_gateway(lambda *_: pytest.fail("Unexpected provider call")) as client:
        reply = call(client, tmp_path, "voice_tts", {"text": "Hola"})
    assert reply.status_code == 502 and reply.json()["code"] == "invalid_audio_output"


def test_mcp_gateway_preserves_job_receipt_and_submission_uncertainty(open_gateway, tmp_path, monkeypatch):
    def speak(_, args):
        assert args.wait and args.voice == "default" and args.lang == "es" and args.speed == 0.75
        return {"ok": True, "job_id": "resident-job", "state": "running",
                "status_url": "/api/voice/status?job_id=resident-job"}

    patch_voice_speak(monkeypatch, speak)

    def provider(url, tool, args):
        assert url.endswith("/apps/funes/call") and tool in ("transcribe_status", "transcribe_file")
        if tool == "transcribe_file":
            return 200, UNCERTAIN, ""
        assert args["job_id"] == JOB
        return answer({"job_id": JOB, "status": "running", "progress": 0.4, "engine": "whisper"})

    monkeypatch.setattr(bridge.CatalogBridge, "token", lambda _: (tmp_path / "mcp-token").read_text().strip())
    with open_gateway(provider) as http:
        def get(url, _timeout):
            return http.get(urlsplit(url).path).json()

        async def post(url, payload, headers, _timeout, *_):
            response = http.post(urlsplit(url).path, json=payload, headers=headers)
            return response.status_code, response.json(), response.text

        monkeypatch.setattr(bridge, "_get_blocking", get)
        monkeypatch.setattr(bridge, "_post", post)
        server = _DisplayNameBridge(
            app=APP_ID, service=SERVICE, base_url=ORIGIN, package="boltagon_hoard", default_port=59479,
            token_file=tmp_path / "mcp-token", autostart=False,
        ).build_server()

        async def agent_call():
            async with create_connected_server_and_client_session(server) as session:
                tools = {tool.name for tool in (await session.list_tools()).tools}
                assert {"transcribe_file", "transcribe_status", "transcribe_cancel", "voice_tts"} <= tools
                running = await session.call_tool("transcribe_status", {"job_id": JOB})
                assert not running.isError and running.structuredContent["progress"] == 0.4
                pending = await session.call_tool("voice_tts", {
                    "text": "Hola", "voice": "default", "lang": "es", "speed": 0.75,
                })
                assert pending.isError and pending.structuredContent["code"] == "timeout"
                receipt = pending.structuredContent["details"]
                assert receipt["job_id"] == "resident-job"
                assert receipt["status_url"] == "/api/voice/status?job_id=resident-job"
                lost = await session.call_tool("transcribe_file", {"path": str(tmp_path / "file.wav")})
                assert lost.isError and lost.structuredContent["details"]["outcome_unknown"] is True

        asyncio.run(agent_call())


def test_direct_family_voice_routes_keep_token_and_legacy_error_envelopes(open_gateway, tmp_path):
    seen = []

    def provider(url, tool, args):
        seen.append(tool)
        if tool == "transcribe_file":
            return answer({"job_id": JOB, "status": "queued", "progress": 0.0, "engine": "whisper"})
        if tool == "transcribe_status":
            return 404, {"ok": False, "status": 404, "error": {"code": "not_found", "error": "No such job"}}, ""
        assert tool == "voice_tts" and url.endswith("/apps/prospero/call")
        return 400, {"ok": False, "status": 400, "error": "'unknown' is not an installed speech engine here"}, ""

    voice = ResidentVoice(tmp_path / "voice", factory=ToneVoiceEngine, engine_id=ToneVoiceEngine.engine_id)
    with open_gateway(provider, resident_voice=voice) as client:
        audio = {"path": str(tmp_path / "fixture.wav")}
        assert client.post("/api/agent/transcribe_file", json=audio).status_code == 401
        assert client.post("/api/agent/voice_tts", json={"text": "Hola"}).status_code == 401
        assert seen == []
        queued = client.post("/api/agent/transcribe_file", headers=auth(tmp_path), json=audio)
        assert queued.status_code == 200 and queued.json()["job_id"] == JOB
        missing = client.post("/api/agent/transcribe_status", headers=auth(tmp_path), json={"job_id": "other"})
        assert missing.status_code == 404 and missing.json()["detail"]["error"] == "not_found"
        voiced = client.post("/api/agent/voice_tts", headers=auth(tmp_path), json={"text": "Hola", "engine": "unknown"})
        assert voiced.status_code == 400 and voiced.json()["error"] == "unknown_engine"
        assert voiced.json()["message"]
    assert seen == ["transcribe_file", "transcribe_status", "voice_tts"]




@pytest.mark.parametrize("failure,tool", [
    ("disconnect", "transcribe_file"), ("disconnect", "speech_transcribe"),
    ("receipt", "transcribe_file"), ("receipt", "speech_transcribe"),
    ("truncated", "transcribe_file"), ("truncated", "speech_transcribe"),
    ("truncated_http_502", "transcribe_file"), ("truncated_http_502", "speech_transcribe"),
    ("truncated_utf8", "transcribe_file"), ("partial_id", "transcribe_file"),
    ("refused", "transcribe_file"),
])
def test_hub_reply_loss_after_forwarding_keeps_submission_uncertain(tmp_path, monkeypatch, failure, tool):
    """Reproduce Funes accepting a job before the Hub's connection to Boltagon goes away."""
    source = wave_file(tmp_path / "fixture.wav")
    accepted = []
    sent = []

    class TruncatedReply:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def close(self):
            pass

        def read(self):
            receipt = {"ok": True, "request_id": "hub-request", "result": {"job_id": JOB, "status": "queued"}}
            if failure == "truncated_http_502":
                receipt.update(ok=False, submission_unknown=True)
            body = json.dumps(receipt).encode()
            if failure in {"truncated", "truncated_http_502"}:
                body = body.split(b'"status": "queued"', 1)[0] + b'"status": "'
            elif failure == "truncated_utf8":
                # Here result is complete and precedes the request ID.
                body = json.dumps({"result": receipt["result"], "request_id": "hub-request"}).encode()
                body = body[:-1] + b', "note": "\xc3'
            elif failure == "partial_id":
                # Field-like text and IDs below unrelated objects are not part of the receipt.
                body = json.dumps({"note": '"job_id": "text-decoy"', "metadata": {"job_id": "nested-decoy"}}).encode()
                body = body[:-1] + b', "request_id": "hub-request", "result": {"job_id": "unfinished'
            raise IncompleteRead(body, expected=1)

    class FakeOpener:
        def open(self, request, *, timeout):
            assert request.full_url == f"{HUB}/api/apps/funes/call"
            request_body = json.loads(request.data)
            assert request_body["tool"] == "transcribe_file"
            assert request_body["arguments"]["path"] == source
            sent.append(request_body["tool"])
            if failure == "refused":
                raise URLError(ConnectionRefusedError("Connection refused before send"))
            accepted.append(JOB)
            if failure == "disconnect":
                raise RemoteDisconnected("Remote end closed connection without response")
            reply = TruncatedReply()
            if failure == "truncated_http_502":
                raise HTTPError(request.full_url, 502, "Bad Gateway", {}, reply)
            return reply

    monkeypatch.setattr(_hubclient, "_opener", lambda _: FakeOpener())
    app = main.create_app(59479, data_dir=tmp_path, hub_client=hub_client.HubClient(HUB))
    with TestClient(app, base_url=ORIGIN) as client:
        reply = call(client, tmp_path, tool, {"path": source})
    assert sent == ["transcribe_file"]
    data = reply.json()
    if failure == "refused":
        assert accepted == [] and reply.status_code == 503 and data["code"] == "hub_down"
        assert "outcome_unknown" not in data["details"]
        return

    assert accepted == [JOB]
    assert reply.status_code == (503 if tool == "speech_transcribe" else 502)
    assert data["details"]["kind"] == "outcome_unknown"
    assert data["details"]["outcome_unknown"] is True
    assert data["details"]["provider"] == "funes" and data["details"]["tool"] == "transcribe_file"
    assert data["details"]["reconcile_action"] == "read_current_state_before_retry"
    if failure in {"receipt", "truncated", "truncated_utf8", "truncated_http_502"}:
        assert data["details"]["job_id"] == JOB and data["details"]["request_id"] == "hub-request"
    else:
        assert "job_id" not in data["details"]
        assert data["details"].get("request_id") == ("hub-request" if failure == "partial_id" else None)


@pytest.mark.parametrize("overrides", [
    {"lang": "fr"}, {"engine": "piper"}, {"voice": "fixture-saved-voice"},
    {"lang": "fr", "engine": "piper", "voice": "fixture-saved-voice"},
], ids=["french", "piper", "saved-voice", "combined"])
def test_voice_tts_preserves_legacy_language_engine_and_saved_voice(
    open_gateway, tmp_path, monkeypatch, overrides,
):
    wav = wave_file(tmp_path / "legacy-output.wav")
    parameters = {"text": "Bonjour", "voice": None, "lang": "es", "engine": None, "speed": 1.2, **overrides}
    calls = []

    def provider(url, tool, args):
        calls.append((url, tool, args))
        return answer({"ok": True, "path": wav, "engine_id": "piper"})

    def resident_rejected(*_args):
        pytest.fail("An unsupported request was submitted to the resident")

    patch_voice_speak(monkeypatch, resident_rejected)
    voice = ResidentVoice(tmp_path / "voice", factory=ToneVoiceEngine, engine_id=ToneVoiceEngine.engine_id,
                          voices=("default",))
    with open_gateway(provider, resident_voice=voice) as client:
        response = call(client, tmp_path, "voice_tts", parameters)
    assert response.status_code == 200 and response.json()["path"] == wav
    assert calls == [(f"{HUB}/api/apps/prospero/call", "voice_tts", {
        **parameters, "reason": "Synthesize the requested text as a WAV file",
    })]


def test_voice_tts_never_replays_a_resident_failure_through_the_hub(open_gateway, tmp_path, monkeypatch):
    calls = []

    def failed_synthesis(_, args):
        calls.append(args.text)
        raise AppError("voice_synthesis_failed", "Synthetic inference failure", status=502)

    patch_voice_speak(monkeypatch, failed_synthesis)
    with open_gateway(lambda *_: pytest.fail("A resident submission was replayed")) as client:
        response = call(client, tmp_path, "voice_tts", {"text": "Hola", "lang": "es"})
    assert response.status_code == 502 and response.json()["code"] == "voice_synthesis_failed"
    assert calls == ["Hola"]


def test_voice_tts_uses_legacy_provider_when_resident_is_disabled(open_gateway, tmp_path):
    wav = wave_file(tmp_path / "legacy-output.wav")
    seen = []

    def provider(url, tool, args):
        seen.append((url, tool))
        return answer({"ok": True, "path": wav, "engine_id": "piper"})

    with open_gateway(provider, resident_voice=ResidentVoice(tmp_path / "disabled")) as client:
        response = call(client, tmp_path, "voice_tts", {"text": "Hola", "lang": "es"})
    assert response.status_code == 200 and response.json()["path"] == wav
    assert seen == [(f"{HUB}/api/apps/prospero/call", "voice_tts")]




def test_legacy_tts_keeps_uncertain_outcome_without_retrying_either_provider(open_gateway, tmp_path, monkeypatch):
    calls = []

    def provider(url, tool, args):
        calls.append((url, tool))
        return None, None, "response_lost"

    def resident_not_called(*_args):
        pytest.fail("An uncertain legacy synthesis fell through to the resident")

    patch_voice_speak(monkeypatch, resident_not_called)
    with open_gateway(provider) as client:
        response = call(client, tmp_path, "voice_tts", {"text": "Bonjour", "lang": "fr"})
    assert response.status_code == 502
    body = response.json()
    assert body["code"] == "outcome_unknown" and body["details"]["outcome_unknown"] is True
    assert body["details"]["provider"] == "prospero"
    assert calls == [(f"{HUB}/api/apps/prospero/call", "voice_tts")]


def test_person_dictionary_reaches_shared_transcription_and_legacy_voice(open_gateway, tmp_path):
    wav = wave_file(tmp_path / "legacy-output.wav")
    seen = []

    def provider(_url, tool, args):
        seen.append((tool, args))
        if tool == "transcribe_file":
            return answer({"job_id": JOB, "status": "done", "text": "Sena"})
        return answer({"ok": True, "path": wav, "engine_id": "piper"})

    with open_gateway(provider) as client:
        args = {"person_id": "casa", "expected_revision": None, "entries": [
            {"written": "cena", "spoken": "cena"}, {"written": "ONU", "spoken": "ónu"},
        ]}
        assert client.post("/api/speech/pronunciations/replace", json=args).status_code == 200
        results = call(client, tmp_path, "transcribe_file", {
            "path": wav, "person_id": "casa", "initial_prompt": "Una transferencia",
        })
        assert results.json()["text"] == "Sena"
        assert seen[-1][1]["initial_prompt"] == "Una transferencia, cena, ONU"
        assert "person_id" not in seen[-1][1]
        args = {"person_id": "casa", "lang": "fr", "text": "ONU et 1,50 EUR, [[ONU|o nu]].",
                "reason": "Verify the local dictionary on a delegated voice"}
        assert call(client, tmp_path, "voice_tts", args).status_code == 200
        assert seen[-1][1]["text"] == "ónu et 1,50 EUR, o nu."
        assert seen[-1][1]["lang"] == "fr" and "person_id" not in seen[-1][1]
        blocked = call(client, tmp_path, "voice_tts", {**args, "text": "ONU [[pause:350ms]]"})
        assert blocked.status_code == 422 and blocked.json()["code"] == "voice_pause_unsupported"
        assert len(seen) == 2
