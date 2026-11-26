import json

import httpx
import pytest

from cyrano_hoard import VERSION
from cyrano_hoard.client import DictationClient, DictationError


def test_python_client_encodes_audio_and_translates_errors():
    def route(request):
        if request.url.path == "/api/health":
            return httpx.Response(200, json={"service": "cyrano-hoard", "dictation_version": VERSION})
        payload = json.loads(request.content)
        assert payload == {"version": VERSION, "audio": {"mime_type": "audio/wav", "data_base64": "UklGRg=="}}
        return httpx.Response(503, json={"detail": {"code": "transcription_unavailable", "message": "Unavailable"}})

    with DictationClient(transport=httpx.MockTransport(route)) as client:
        assert client.health()["dictation_version"] == VERSION
        with pytest.raises(DictationError) as error:
            client.understand_audio(b"RIFF", mime_type="audio/wav")
        assert error.value.code == "transcription_unavailable" and error.value.status == 503


def test_session_client_constructs_routes_and_undo():
    calls = []

    def route(request):
        calls.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        return httpx.Response(200, json={"session_id": "test"})

    with DictationClient(transport=httpx.MockTransport(route)) as client:
        client.open_session()
        client.read_session("test")
        client.session_text("test", "Hola", revision=0)
        client.fix_fields("test", fields={"concept": "Ahorro"})
        client.cancel_session("test")
        client.undo_session("test", "token")
    base = "/api/dictation/sessions"
    assert calls == [
        ("POST", base, {"version": VERSION}),
        ("GET", base + "/test", None),
        ("POST", base + "/test/turn", {"revision": 0, "version": VERSION, "text": "Hola"}),
        ("PATCH", base + "/test/fields", {"fields": {"concept": "Ahorro"}}),
        ("DELETE", base + "/test", None),
        ("POST", base + "/test/undo", {"undo_token": "token"}),
    ]
