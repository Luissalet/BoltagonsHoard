"""The list of what is there to listen to: adding from any app, what fits, being ready in time, places, marks and conversations."""

import json
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import listening_list, main
from boltagon_hoard.hub_client import HubClient
from boltagon_hoard.reading_voices import catalogue
from boltagon_hoard.talk import check, passages
from tests.test_transcripts import BASE_URL, BurstSpeech, recording

PAGE = "# El faro\n\nEl faro se encendió en 1890 con aceite de oliva. Lo pagaron 12 familias del puerto.\n\n## La avería\n\n" + \
       "La lámpara falló durante tres inviernos seguidos y nadie avisó al ministerio. " * 6 + "\n\nHoy lo cuida Berta Solís, que vive en la torre."


class Hub:
    """The few routes of the Hub this needs, with things that can change."""

    def __init__(self, tmp_path):
        self.things = {"hoard://links/link/1": {"title": "El faro", "type": "page", "revision": "r1", "formats": ["text/markdown", "link/url"], "text": PAGE},
                       "hoard://baird/recording/3": {"title": "Reunión", "type": "audio", "revision": "a1", "formats": ["audio/wav", "text/srt"], "path": str(tmp_path / "reunion.wav")},
                       "hoard://phidias/model/9": {"title": "Pieza", "type": "mesh", "revision": "m1", "formats": ["mesh/stl"]}}
        (tmp_path / "reunion.wav").write_bytes(recording((1, 3), 6))
        self.calls, self.notices, self.answers, self.asked = [], [], [], []
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body, status=200):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                url = urlsplit(self.path)
                query = {key: value[0] for key, value in parse_qs(url.query).items()}
                thing = hub.things.get(query.get("uri"))
                if url.path in ("/api/things", "/api/find"):
                    rows = [{"uri": uri, "app": uri.split("/")[2], "app_name": f"{uri.split('/')[2].title()}'s Hoard", "title": row["title"], "type": row["type"]}
                            for uri, row in hub.things.items() if row["type"] in query["type"].split(",") and query.get("q", "").lower() in row["title"].lower()]
                    return self.reply({"ok": True, "things": rows})
                if thing is None:
                    return self.reply({"ok": False, "reason": "not_found"}, 404)
                if url.path == "/api/things/one":
                    return self.reply({"ok": True, "uri": query["uri"], **{key: value for key, value in thing.items() if key not in ("text", "path")}})
                if url.path == "/api/things/preview":
                    return self.reply({"ok": True, "blocks": [{"as": "audio", "seconds": 6, "chapters": [{"at": 0, "title": "Orden"}, {"at": 3, "title": "Cierre"}],
                                                              "lines": [{"at": 1, "to": 2, "who": "Ana", "text": "Empezamos."}, {"at": 3, "to": 4, "text": "Lo dejamos aquí."}]}]})
                kind = next((item for item in query["type"].split(",") if item in thing["formats"]), None)
                if kind is None:
                    return self.reply({"ok": False, "reason": "no_format"}, 406)
                self.reply({"ok": True, "type": kind, "title": thing["title"], "revision": thing["revision"], **{key: thing[key] for key in ("text", "path") if key in thing}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/link/chat":
                    hub.asked.append(body["messages"][-1]["content"])
                    return self.reply({"ok": True, "text": json.dumps(hub.answers.pop(0), ensure_ascii=False)} if hub.answers else {"ok": False, "error": "no model"})
                if self.path == "/api/notify":
                    hub.notices.append(body)
                    return self.reply({"ok": True})
                if self.path.endswith("/call"):
                    hub.calls.append((self.path.split("/")[3], body["tool"], body["arguments"]))
                    return self.reply({"ok": True, "result": {"id": "h7"}})
                self.reply({"ok": True})

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def hub(tmp_path):
    made = Hub(tmp_path)
    yield made
    made.server.shutdown()


@pytest.fixture
def client(tmp_path, monkeypatch, hub):
    monkeypatch.setenv("BOLTAGON_READING_ENGINE", "tone-double")
    monkeypatch.setenv("HOARD_HUB_URL", hub.url)
    monkeypatch.setenv("HOARD_COPILOT", "0")
    monkeypatch.setattr(listening_list, "host_stats", lambda: {"cpu_pct": hub.__dict__.get("load", 5)})
    app = main.create_app(data_dir=tmp_path / "data", resident_stt=BurstSpeech(), hub_client=HubClient(hub.url))
    with TestClient(app, base_url=BASE_URL) as made:
        yield made


def until(client, reading_id, *states):
    for _ in range(400):
        view = client.get(f"/api/listening/{reading_id}").json()
        if view["state"] in states:
            return view
        time.sleep(0.05)
    raise AssertionError(f"still {view['state']}: {view['error']}")


def test_things_of_any_app_go_on_the_list_and_are_prepared_alone(client, hub):
    added = client.post("/api/listening/queue", json={"uri": "hoard://links/link/1"}).json()
    page = added["reading"]
    assert not added["existing"] and page["source"]["uri"] == "hoard://links/link/1" and page["queued"] and page["length_ms"] > 10_000
    assert until(client, page["id"], "done")["chapters_count"] == 2
    assert client.post("/api/listening/queue", json={"uri": "hoard://links/link/1"}).json()["existing"]
    hub.things["hoard://links/link/1"].update(text=PAGE.replace("Berta", "Marta"), revision="r2")
    again = client.post("/api/listening/queue", json={"uri": "hoard://links/link/1"}).json()
    assert again["existing"] and again["reading"]["id"] == page["id"] and again["reading"]["source"]["revision"] == "r2"
    assert "Marta Solís" in client.get(f"/api/listening/{page['id']}").json()["lines"][-1]["text"]

    sound = client.post("/api/listening/queue", json={"things": [{"uri": "hoard://baird/recording/3", "first": True}, {"uri": "hoard://phidias/model/9"}]}).json()
    assert sound["failed"][0]["code"] == "nothing_to_hear" and sound["added"][0]["place"] == 1
    view = client.get(f"/api/listening/{sound['added'][0]['reading']['id']}").json()
    assert view["kind"] == "sound" and view["state"] == "done" and [line["text"] for line in view["lines"]] == ["Empezamos.", "Lo dejamos aquí."]
    assert view["lines"][0]["speaker"] == "Ana" and [chapter["title"] for chapter in view["chapters"]] == ["Orden", "Cierre"]
    assert client.get(f"/api/listening/{view['id']}/audio").headers["content-type"] == "audio/mp4"
    assert [item["id"] for item in client.get("/api/listening/queue").json()["items"]] == [view["id"], page["id"]]


def test_what_fits_follows_the_order_and_ends_at_a_chapter(client):
    ids = [client.post("/api/listening/queue", json={"text": f"# Uno {n}\n\nBreve.", "when": "now"}).json()["reading"]["id"] for n in range(3)]
    for reading_id in ids:
        until(client, reading_id, "done")
    path = client.get("/api/listening/queue").json()
    assert [item["id"] for item in path["items"]] == ids
    set_length(client, ids[0], 30 * 60_000, [12, 9, 9])
    set_length(client, ids[1], 20 * 60_000)
    set_length(client, ids[2], 8 * 60_000)
    chosen = client.get("/api/listening/queue/fit", params={"minutes": 25}).json()
    assert [(item["id"], item.get("until_ms")) for item in chosen["items"]] == [(ids[1], None)] and chosen["free_ms"] == 5 * 60_000
    chosen = client.get("/api/listening/queue/fit", params={"minutes": 45, "rate": 1.25}).json()
    assert [item["id"] for item in chosen["items"]] == ids[:2] and chosen["ms"] == 40 * 60_000
    client.post("/api/listening/queue/arrange", json={"order": [ids[1], ids[2]]})
    chosen = client.get("/api/listening/queue/fit", params={"minutes": 40.5}).json()
    assert [(item["id"], item.get("until_ms")) for item in chosen["items"]] == [(ids[1], None), (ids[2], None), (ids[0], 12 * 60_000)]
    heard = client.post(f"/api/listening/{ids[1]}/place", json={"finished": True}).json()
    after = client.get("/api/listening/queue").json()
    assert heard["finished"] and [item["id"] for item in after["items"]] == [ids[2], ids[0]] and [item["id"] for item in after["heard"]] == [ids[1]]
    back = client.post(f"/api/listening/queue/{ids[1]}?first=true").json()
    assert back["items"][0]["id"] == ids[1] and not back["items"][0]["finished"]


def set_length(client, reading_id, ms, minutes=()):
    library = client.app.state.upcoming.library
    result = json.loads(library._row(reading_id)["result"])
    at, chapters = 0, []
    for number, length in enumerate(minutes):
        chapters.append({"title": f"Parte {number}", "start_ms": at, "end_ms": (at := at + length * 60_000)})
    result.update(duration_ms=ms, chapters=chapters or result["chapters"])
    library._update(reading_id, result=json.dumps(result))


def test_it_waits_for_a_quiet_machine_unless_there_is_no_time_left(client, hub):
    hub.load = 95
    waiting = client.post("/api/listening/queue", json={"text": "Una frase para el camino. " * 40, "title": "Largo"}).json()["reading"]
    time.sleep(6)
    seen = client.get("/api/listening/queue").json()
    assert seen["items"][0]["state"] == "waiting" and seen["forecast"]["waiting_for_quiet"] and not hub.notices
    soon = (datetime.now() + timedelta(seconds=5)).isoformat(timespec="minutes")
    late = client.post("/api/listening/queue/arrange", json={"ready_by": (datetime.now() + timedelta(minutes=1)).isoformat(timespec="minutes")}).json()
    assert late["settings"]["ready_by"] >= soon
    assert until(client, waiting["id"], "done")["duration_ms"] > 0
    assert client.post("/api/listening/queue/arrange", json={"ready_by": "mañana"}).status_code == 422
    assert client.post("/api/listening/queue/arrange", json={"ready_by": None}).json()["settings"]["ready_by"] is None


def test_the_newest_place_stays_and_a_mark_goes_to_its_source(client, hub):
    page = client.post("/api/listening/queue", json={"uri": "hoard://links/link/1", "when": "now"}).json()["reading"]
    view = until(client, page["id"], "done")
    where = f"/api/listening/{page['id']}"
    assert client.post(f"{where}/place", json={"at": 2.5, "device": "Móvil"}).json()["place_by"] == "Móvil"
    older = client.post(f"{where}/place", json={"at": 0.5}, headers={"X-Hoard-Did-At": "2026-01-01T10:00:00Z"}).json()
    assert older["kept"] == "newer" and older["position_ms"] == 2500
    second = view["lines"][2]
    headers = {"X-Hoard-Once": "abc"}
    mark = client.post(f"{where}/marks", json={"at": second["start_ms"] / 1000 + 0.4, "note": "Comprobar"}, headers=headers).json()
    assert mark["quote"] == view["lines"][1]["text"] and mark["line"] == 1        # touched just after it ended
    assert client.post(f"{where}/marks", json={"at": 1, "note": "otra"}, headers=headers).json()["quote"] == mark["quote"]
    note = client.post("/api/listening/queue", json={"text": "# Nota\n\nUna idea suelta que merece la pena guardar.", "when": "now"}).json()["reading"]
    until(client, note["id"], "done")
    client.post(f"/api/listening/{note['id']}/marks", json={"line": 1})
    for _ in range(200):
        if len(hub.calls) >= 2:
            break
        time.sleep(0.05)
    assert hub.calls[0] == ("links", "add_highlight", {"id": "1", "text": mark["quote"], "note": "Comprobar"})
    app, tool, sent = hub.calls[1]
    assert (app, tool) == ("mopple", "mopple_keep") and sent["quote"]["uri"] == f"hoard://boltagon/reading/{note['id']}"
    kept = client.get(where).json()["marks"]
    assert len(kept) == 1 and kept[0]["state"] == "kept" and kept[0]["kept"]["uri"] == "hoard://links/highlight/h7"
    assert client.delete(f"/api/listening/marks/{mark['id']}").json()["ok"] and not client.get(where).json()["marks"]


TURNS = {"title": "Un faro pagado a escote", "turns": [
    {"who": "A", "text": "¡Hola a todos! Qué interesante.", "refs": [1]},
    {"who": "A", "text": "El faro se encendió en 1890 y lo pagaron 12 familias del puerto.", "refs": [1]},
    {"who": "B", "text": "Totalmente. ¿Y por qué nadie avisó al ministerio en tres inviernos?", "refs": [2]},
    {"who": "A", "text": "Costó 40.000 pesetas de la época.", "refs": [1]},
    {"who": "A", "text": "Lo dijo el ingeniero Aurelio Costa en su informe.", "refs": [2]},
    {"who": "A", "text": "El texto no lo explica: solo dice que la lámpara falló y que nadie avisó.", "refs": [2]},
    {"who": "B", "text": "Hoy lo cuida Berta Solís.", "refs": [9]},
    {"who": "B", "text": "Entonces depende de una sola persona, Berta Solís, que vive en la torre.", "refs": [3]},
]}


def test_a_conversation_keeps_to_the_text_and_has_two_voices(client, hub):
    hub.answers = [TURNS]
    added = client.post("/api/listening/queue", json={"text": PAGE, "style": "talk", "title": "El faro"}).json()["reading"]
    assert added["kind"] == "talk" and added["voice_b"] != added["voice"]
    view = until(client, added["id"], "done")
    assert [line["text"] for line in view["lines"]] == [
        "El faro se encendió en 1890 y lo pagaron 12 familias del puerto.", "¿Y por qué nadie avisó al ministerio en tres inviernos?",
        "El texto no lo explica: solo dice que la lámpara falló y que nadie avisó.", "Entonces depende de una sola persona, Berta Solís, que vive en la torre."]
    assert [line["speaker"] for line in view["lines"]] == ["a", "b", "a", "b"] and view["chapters"][0]["title"] == "Un faro pagado a escote"
    assert view["lines"][3]["refs"][0]["quote"] == "Hoy lo cuida Berta Solís, que vive en la torre."
    voices = catalogue()
    assert voices[view["voice"]].gender != voices[view["voice_b"]].gender
    mark = client.post(f"/api/listening/{added['id']}/marks", json={"line": 3}).json()
    assert mark["quote"] == "Hoy lo cuida Berta Solís, que vive en la torre."
    assert "[3] Hoy lo cuida Berta Solís" in hub.asked[0]


def test_without_a_model_the_conversation_waits_and_the_rest_goes_on(client, hub):
    talk = client.post("/api/listening/queue", json={"text": PAGE, "style": "talk"}).json()["reading"]
    plain = client.post("/api/listening/queue", json={"text": "Una nota corta para leer."}).json()["reading"]
    until(client, plain["id"], "done")
    waiting = client.get(f"/api/listening/{talk['id']}").json()
    assert waiting["state"] == "waiting" and waiting["error"]["code"] == "model_unavailable"
    assert client.post("/api/listening/queue", json={"text": "Muy corto.", "style": "talk"}).json()["detail"]["code"] == "too_short"
    hub.answers = [TURNS]
    client.app.state.upcoming._model_after = 0
    assert until(client, talk["id"], "done")["error"] is None


def test_a_turn_is_held_to_its_passage():
    given = {item.number: item for item in passages(PAGE, "El faro", "es-ES")}
    whole = PAGE
    assert check({"who": "A", "text": "Se encendió en 1890.", "refs": [3]}, given, whole)[0]["refs"][-1]["n"] == 1     # the figure says where it comes from
    assert check({"who": "A", "text": "Se encendió en 1902.", "refs": [1]}, given, whole) == (None, "figure")
    assert check({"who": "A", "text": "Exacto, (se ríe) totalmente.", "refs": [1]}, given, whole) == (None, "filler")
    assert check({"who": "A", "text": "No avisó nadie al ministerio.", "refs": [2]}, given, whole)[0]["lines"] == ["No avisó nadie al ministerio."]
    assert check({"who": "B", "text": "Eso lo negó después Aurelio Costa.", "refs": [1]}, given, whole) == (None, "name")
