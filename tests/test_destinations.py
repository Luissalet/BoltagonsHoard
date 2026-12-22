"""The order at the end of a note, matched to what the installed apps receive, and the delivery through the Hub."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import __main__ as cli
from boltagon_hoard.hoard_link import family
from boltagon_hoard.hub_client import HubClient
from boltagon_hoard.main import create_app
from boltagon_hoard.rules.destination import find_order, match


def route(app, name, tool, to, es, en, does_es, does_en, *, start="text/plain>text/plain", steps=1, asks=()):
    return {"id": f"{start}>{app}:{tool}", "to": to, "to_label": {"es": es, "en": en}, "app": app, "app_name": name,
            "does": {"es": does_es, "en": does_en}, "steps": [{}] * steps, "asks": list(asks), "ready": True, "time": "seconds", "score": 0.9}


ROUTES = [
    route("cookhoard", "CookHoard", "shopping", "table", "Lista de la compra", "Shopping list", "Añade cada línea a la lista de la compra", "Adds each line to the shopping list"),
    route("cookhoard", "CookHoard", "ticket", "expense", "Ticket de compra", "Shopping receipt", "Lee el ticket pegado", "Reads the pasted receipt"),
    route("kafka", "Kafka's Hoard", "text", "document", "Papel", "Paper", "Archiva el texto como papel", "Files the text as a paper"),
    route("kafka", "Kafka's Hoard", "images", "image", "Imagen (PNG)", "Image (PNG)", "Dibuja las páginas", "Draws the pages", steps=2),
    route("people", "People's Hoard", "promises", "task", "Tarea", "Task", "Saca quién ha prometido qué", "Finds who promised what"),
    route("mopple", "Mopple's Hoard", "note", "text", "Nota", "Note", "Guarda el texto como nota", "Keeps the text as a note"),
    route("writer", "Writer's Hoard", "note", "text", "Nota", "Note", "Guarda el texto como nota", "Keeps the text as a note"),
    route("vulcan", "Vulcan's Hoard", "cut", "design", "Silueta", "Silhouette", "Recorta", "Cuts", asks=[{"arg": "size", "required": True}]),
]


@pytest.mark.parametrize(("text", "rest", "targets", "sentence"), [
    ("Llamar al fontanero el martes. Apúntalo como tarea.", "Llamar al fontanero el martes.", ["people:promises"], True),
    ("Factura de la luz, por favor revisar. Envíalo a cafca, por favor", "Factura de la luz, por favor revisar.", ["kafka:text"], True),
    ("Leche y huevos. Añádelo a la lista de la compra.", "Leche y huevos.", ["cookhoard:shopping"], True),
    ("Buy milk. Add it to the shopping list, please.", "Buy milk.", ["cookhoard:shopping"], True),
    ("Reunión con Pilar y guárdalo en Mopple", "Reunión con Pilar", ["mopple:note"], False),
    ("Una idea. Guárdalo como nota.", "Una idea.", ["mopple:note", "writer:note"], True),
    ("Una idea. Llévalo a Writer como nota.", "Una idea.", ["writer:note"], True),
])
def test_an_order_is_matched_to_what_the_apps_say_they_receive(text, rest, targets, sentence):
    order = find_order(text)
    assert order is not None and (order.rest, order.sentence) == (rest, sentence)
    assert [item["id"].rsplit(">", 1)[-1] for item in match(order.phrase, ROUTES)] == targets


@pytest.mark.parametrize("text", [
    "Dile a Juan que lo guarde en casa.", "Mándalo mañana a primera hora.", "Lo de ayer salió bien. Ponlo encima de la mesa.",
    "Mándalo a Kafka. Y después llama a Pilar.", "Guárdalo.", "La lista de la compra está en Cook.", "Send it tomorrow.", "",
])
def test_ordinary_sentences_stay_in_the_note(text):
    order = find_order(text)
    assert order is None or not match(order.phrase, ROUTES)


@pytest.fixture
def hub():
    """A Hub that answers the routes of the contract and finishes each conversion at the second look."""
    asked, jobs = [], {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def answer(self, body, status=200):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlsplit(self.path)
            query = {key: value[0] for key, value in parse_qs(url.query).items()}
            asked.append((url.path, query))
            if url.path == "/api/materials/routes":
                start = "boltagon/transcript>text/plain" if query.get("uri") else "text/plain>text/plain"
                return self.answer({"ok": True, "routes": [{**item, "id": f"{start}>{item['id'].rsplit('>', 1)[-1]}"} for item in ROUTES]})
            if url.path == "/api/materials/lineage":
                return self.answer({"ok": True, "made": [
                    {"result": {"uri": "hoard://kafka/document/7", "title": "Derrama", "app": "kafka", "app_name": "Kafka's Hoard", "gone": False}, "outdated": True},
                    {"result": {"uri": "hoard://kafka/document/8", "title": "Eliminado", "app": "kafka", "gone": True}}]})
            if url.path == "/api/materials/convert":
                job = jobs[query["id"]]
                return self.answer({**job, "state": "done", "result": {"uri": "hoard://kafka/document/9", "title": job["title"]}})
            return self.answer({"ok": False, "error": "unknown"}, 404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            asked.append((self.path, body))
            job = {"ok": True, "id": f"mat-{len(jobs)}", "state": "running", "title": body.get("title") or "", "sent": body}
            jobs[job["id"]] = job
            self.answer(job)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()
    server.server_close()


@pytest.fixture
def connected(tmp_path, hub, monkeypatch):
    monkeypatch.setenv("BOLTAGON_STT_PREWARM", "0")
    with TestClient(create_app(data_dir=tmp_path, hub_client=HubClient(hub[0])), base_url="http://127.0.0.1") as client:
        token = (tmp_path / "mcp-token").read_text().strip()

        def tool(name, status=200, **arguments):
            response = client.post("/api/agent/call", json={"name": name, "arguments": arguments}, headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == status, response.text
            body = response.json()
            return body.get("result", body)

        yield client, tool, hub[1]


def test_a_note_is_understood_and_delivered(connected):
    client, tool, asked = connected
    found = client.post("/api/dictation/destination", json={"text": "Pagar la derrama. Mándalo a Kafka."}).json()
    assert found["rest"] == "Pagar la derrama." and found["destination"]["target"] == "kafka:text" and found["sentence"]
    got = tool("dictation_deliver", text="Pagar la derrama. Mándalo a Kafka.")
    assert got["delivery"]["state"] == "done" and got["delivery"]["result"]["uri"] == "hoard://kafka/document/9"
    assert next(body for path, body in asked if path == "/api/materials/convert" and "text" in body)["text"] == "Pagar la derrama."


def test_a_kept_note_travels_by_its_address(connected):
    client, tool, asked = connected
    note = client.post("/api/transcripts", json={"source": "dictation", "document": "Comprar tornillos y bridas."}).json()
    got = tool("dictation_deliver", transcript_id=note["id"], to="lista de la compra", wait_s=0)
    assert got["destination"]["app"] == "cookhoard" and got["delivery"]["state"] == "running"
    sent = [body for path, body in asked if path == "/api/materials/convert"][-1]
    assert sent["uri"] == f"hoard://boltagon/transcript/{note['id']}" and sent["route"].startswith("boltagon/transcript>")
    listed = client.get("/api/destinations", params={"uri": sent["uri"]}).json()
    assert [item["uri"] for item in listed["made"]] == ["hoard://kafka/document/7"] and listed["made"][0]["stale"]
    assert "design" not in {item["to"] for item in listed["items"]}


def test_a_doubt_is_asked_once(connected):
    client, tool, _ = connected
    text = "Una idea. Guárdalo como nota."
    doubt = client.post("/api/dictation/destination", json={"text": text}).json()
    assert doubt["found"] and doubt["destination"] is None and len(doubt["choices"]) == 2
    tool("dictation_deliver", 409, text=text)
    client.put("/api/dictation/destination", json={"phrase": doubt["phrase"], "target": "writer:note"})
    assert client.post("/api/dictation/destination", json={"text": text}).json()["destination"]["app"] == "writer"


def test_without_the_hub_the_words_stay(client):
    found = client.post("/api/dictation/destination", json={"text": "Pagar la derrama. Mándalo a Kafka."}).json()
    assert found == {"found": False, "rest": "Pagar la derrama. Mándalo a Kafka.", "reason": "no_hub"}
    assert client.get("/api/destinations").status_code == 503


def test_a_note_named_after_its_own_words_does_not_repeat_them(client):
    note = client.post("/api/transcripts", json={"source": "dictation", "document": "Comprar tornillos."}).json()
    assert client.get(f"/api/transcripts/{note['id']}/export?format=md").text == "Comprar tornillos.\n"
    client.patch(f"/api/transcripts/{note['id']}", json={"title": "Ferretería"})
    assert client.get(f"/api/transcripts/{note['id']}/export?format=md").text.startswith("# Ferretería\n")


def test_the_page_reaches_the_hub_with_the_token_of_the_app(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "hub_url", lambda: "http://127.0.0.1:9")
    monkeypatch.setattr(cli, "run_main", lambda **options: options["app_factory"](5253) and 0)
    monkeypatch.setattr(family, "_state", dict(family._state))
    cli.main()
    state = family.status()
    assert (state["app"], state["hub_url"]) == ("boltagon", "http://127.0.0.1:9")
    assert state["token_file"] == str(tmp_path / "mcp-token")
