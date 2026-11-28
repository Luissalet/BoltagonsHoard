import base64
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import hub_client, main

AUDIO = {"mime_type": "audio/wav", "data_base64": base64.b64encode(b"synthetic").decode()}


@pytest.mark.parametrize("offline_third", [False, True], ids=["two-apps", "three-apps-with-no-hub"])
@pytest.mark.parametrize("shared_endpoint", [False, True], ids=["distinct-hubs", "shared-hub-client"])
def test_fallback_submission_status_and_cancel_keep_app_credentials(tmp_path, monkeypatch, offline_third, shared_endpoint):
    first_hub = hub_client.HubClient("http://127.0.0.1:9")
    second_hub = first_hub if shared_endpoint else hub_client.HubClient("http://127.0.0.1:10")
    expected = {}
    calls = []

    def provider(url, body, *, headers, timeout):
        app, provider_url = expected[headers["Authorization"]]
        assert url == f"{provider_url}/api/apps/funes/call"
        assert timeout > body["timeout_s"]
        tool = body["tool"]
        args = body["arguments"]
        calls.append((app, tool))
        job_id = f"job-{app}"
        if tool == "transcribe_file":
            assert args["wait_s"] == 0 and args["word_timestamps"] is False
            data = {"job_id": job_id, "status": "running"}
        elif tool == "transcribe_status":
            assert args["job_id"] == job_id and args["wait_s"] > 0
            if app == "a":
                return None, None, "timeout"
            data = {"job_id": job_id, "status": "done", "text": "Concepto cena", "language": "es"}
        else:
            assert tool == "transcribe_cancel" and args["job_id"] == job_id
            data = {"job_id": job_id, "status": "cancelled"}
        return 200, {"ok": True, "result": data}, ""

    monkeypatch.setattr(hub_client, "fetch_detailed", provider)
    with ExitStack() as stack:
        def open_app(name, port, hub):
            folder = tmp_path / name
            app = main.create_app(port, data_dir=folder, hub_client=hub)
            if hub.available:
                authorization = "Bearer " + (folder / "mcp-token").read_text().strip()
                assert authorization not in expected
                expected[authorization] = (name, hub.url)
            return stack.enter_context(TestClient(app, base_url=f"http://127.0.0.1:{port}"))

        def transcribe(client):
            return client.post("/api/speech/transcribe", json={"audio": AUDIO, "language": "es"})

        first = open_app("a", 59482, first_hub)
        assert transcribe(first).json()["detail"]["cause"] == "timeout"

        second = open_app("b", 59483, second_hub)
        if offline_third:
            monkeypatch.setenv("BOLTAGON_STT_ENABLED", "1")
            offline = open_app("offline", 59484, hub_client.NO_HUB)
            before = list(calls)
            rejected = transcribe(offline)
            assert rejected.status_code == 503 and rejected.json()["detail"]["cause"] == "no_hub"
            assert calls == before

        rejected = transcribe(first)
        assert rejected.status_code == 503 and rejected.json()["detail"]["cause"] == "timeout"
        recognized = transcribe(second)
        assert recognized.status_code == 200 and recognized.json()["text"] == "Concepto cena"

    assert calls == [
        ("a", "transcribe_file"), ("a", "transcribe_status"), ("a", "transcribe_cancel"),
        ("a", "transcribe_file"), ("a", "transcribe_status"), ("a", "transcribe_cancel"),
        ("b", "transcribe_file"), ("b", "transcribe_status"),
    ]
