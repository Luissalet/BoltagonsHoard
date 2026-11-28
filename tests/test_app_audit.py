from contextlib import ExitStack

from fastapi.testclient import TestClient

from boltagon_hoard import hub_audit, hub_client, main
from boltagon_hoard.hoard_link import family


def test_audit_and_health_are_bound_to_each_app_even_with_no_hub(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_EVENTS", "1")
    calls = []

    def global_family(*_args, **_kwargs):
        raise AssertionError("An app used process-global family configuration")

    def send(url, event, *, timeout, headers):
        calls.append((url, headers["Authorization"], event))
        return 200, {"ok": True}

    class InlineThread:
        def __init__(self, *, target, args, kwargs, **_options):
            self.run = lambda: target(*args, **kwargs)

        def start(self):
            self.run()

    monkeypatch.setattr(family, "configure", global_family)
    monkeypatch.setattr(family, "health_block", global_family)
    monkeypatch.setattr(family, "record_call", global_family)
    monkeypatch.setattr(hub_audit, "fetch", send)
    monkeypatch.setattr(hub_audit, "Thread", InlineThread)

    with ExitStack() as stack:
        def open_app(name, port, hub):
            folder = tmp_path / name
            app = main.create_app(port, data_dir=folder, hub_client=hub)
            client = stack.enter_context(TestClient(app, base_url=f"http://127.0.0.1:{port}"))
            return client, "Bearer " + (folder / "mcp-token").read_text().strip()

        offline, token_a = open_app("a", 59482, hub_client.NO_HUB)
        assert offline.get("/api/health").json()["hoard_link"]["events"] is False
        b, token_b = open_app("b", 59483, hub_client.HubClient("http://127.0.0.1:9"))
        c, token_c = open_app("c", 59484, hub_client.HubClient("http://127.0.0.1:10"))

        for client, token, url in ((offline, token_a, None), (b, token_b, "http://127.0.0.1:9"),
                                   (c, token_c, "http://127.0.0.1:10"), (offline, token_a, None)):
            health = client.get("/api/health").json()["hoard_link"]
            assert health["events"] is (url is not None)
            assert health["hub"] == (url or "no_hub")
            reply = client.post("/api/agent/call", headers={"Authorization": token}, json={
                "name": "dictation_understand", "arguments": {"text": "Concepto cena"},
                "caller": "fixture", "session": "session-fixture",
            })
            assert reply.status_code == 200

    assert [(url, token) for url, token, _ in calls] == [
        ("http://127.0.0.1:9/api/events", token_b), ("http://127.0.0.1:10/api/events", token_c),
    ]
    for _, _, event in calls:
        assert event["type"] == "agent.call" and event["source"] == "boltagon"
        assert event["data"]["tool"] == "dictation_understand" and event["data"]["ok"] is True
        assert event["data"]["caller"] == "fixture" and event["data"]["session"] == "session-fixture"
        assert "text" not in event["data"]
