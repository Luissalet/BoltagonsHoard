"""The listening library and what Boltagon offers to the family, read with the tone engine."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import main
from boltagon_hoard.hoard_link import fam_materials as fm
from boltagon_hoard.listening_text import guess_language, phrases, sentences
from tests.test_transcripts import BASE_URL, BurstSpeech, recording

NOTE = """# El faro

Ana llegó tarde. El Sr. Ruiz miró el [reloj](https://ejemplo.es/r) y dijo: «¿Otra vez?». Nadie respondió.

## La escalera

- Ciento doce peldaños
- Una bombilla
"""


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_READING_ENGINE", "tone-double")
    return lambda: TestClient(main.create_app(data_dir=tmp_path, resident_stt=BurstSpeech()), base_url=BASE_URL)


def ready(client, reading_id):
    for _ in range(400):
        view = client.get(f"/api/listening/{reading_id}").json()
        if view["state"] not in ("queued", "speaking"):
            return view
        time.sleep(0.05)
    raise AssertionError("the reading did not finish")


def test_markdown_becomes_phrases_with_chapters_and_no_marks_of_format():
    lines = phrases(NOTE)
    assert [line.text for line in lines] == [
        "El faro.", "Ana llegó tarde.", "El Sr. Ruiz miró el reloj y dijo: «¿Otra vez?».", "Nadie respondió.", "La escalera.",
        "Ciento doce peldaños", "Una bombilla"]
    assert [line.mark for line in lines if line.mark] == ["El faro", "La escalera"]
    assert guess_language(NOTE) == "es-ES" and guess_language("The door was open and it was cold.") == "en-US"
    long = "palabra " * 200
    assert all(len(part) <= 420 for part in sentences(long)) and " ".join(sentences(long)).split() == long.split()


def test_a_text_is_read_kept_and_only_its_changes_are_spoken_again(app):
    with app() as client:
        made = client.post("/api/listening", json={"text": NOTE, "source": {"uri": "hoard://writers/chapter/1"}}).json()
        view = ready(client, made["id"])
        assert view["state"] == "done" and view["title"] == "El faro" and view["done"] == view["total"] == 7
        assert [chapter["title"] for chapter in view["chapters"]] == ["El faro", "La escalera"]
        starts = [line["start_ms"] for line in view["lines"]]
        assert starts == sorted(starts) and view["lines"][-1]["end_ms"] == view["duration_ms"]
        assert client.get(f"/api/listening/{made['id']}/audio", headers={"Range": "bytes=0-9"}).status_code == 206
        client.patch(f"/api/listening/{made['id']}", json={"position_ms": 900})
        rendered = client.post("/api/reading/status", json={"clips": []}).json()["rendered"]
        client.patch(f"/api/listening/{made['id']}", json={"text": NOTE.replace("Una bombilla", "Dos bombillas")})
        changed = ready(client, made["id"])
        assert client.post("/api/reading/status", json={"clips": []}).json()["rendered"] == rendered + 1
        assert changed["lines"][-1]["text"] == "Dos bombillas" and changed["position_ms"] == 900 and changed["revision"] == 2
        assert "Dos bombillas" in client.get(f"/api/listening/{made['id']}/file", params={"format": "srt"}).text
        client.delete(f"/api/listening/{made['id']}")
        assert client.get("/api/listening").json()["total"] == 0
        assert client.post(f"/api/listening/{made['id']}/restore").json()["state"] == "done"


def test_an_interrupted_reading_goes_on_after_a_restart(app):
    with app() as client:
        made = client.post("/api/listening", json={"text": "Una frase bastante larga para leer. " * 60, "title": "Largo"}).json()
    with app() as client:
        assert ready(client, made["id"])["state"] == "done"


def test_a_document_is_read_with_its_sections(app, tmp_path):
    page = tmp_path / "Guía.html"
    page.write_text("<title>Guía del huerto</title><h1>Guía</h1><p>Se riega por la tarde. Nunca a mediodía.</p>", encoding="utf-8")
    with app() as client:
        made = client.post("/api/listening", json={"path": str(page)}).json()
        assert made["title"] == "Guía del huerto" and "Nunca a mediodía." in [line["text"] for line in made["lines"]]
        sent = client.post("/api/listening/upload", params={"name": "nota.txt"}, content="Hola. Qué tal.".encode()).json()
        assert sent["title"] == "nota"
        assert client.post("/api/listening/upload", params={"name": "x.exe"}, content=b"x").status_code == 415


def test_a_recording_with_no_chapters_is_kept_whole(app, tmp_path):
    sound = tmp_path / "Reunión 3.wav"
    sound.write_bytes(recording((1, 3), 6))
    with app() as client:
        headers = {"Authorization": f"Bearer {(tmp_path / 'mcp-token').read_text().strip()}"}
        call = lambda **more: client.post("/api/agent/call", json={"name": "listening_add", "arguments": {"path": str(sound), **more}}, headers=headers)     # noqa: E731
        made = call()
        assert made.status_code == 200, made.text
        assert "Reunión 3" in made.text and client.get("/api/listening", headers=headers).status_code == 200


def test_the_family_sees_transcripts_and_readings(app, tmp_path):
    manifest = json.loads(Path("faustus-plugin.json").read_text(encoding="utf-8"))
    declared = fm.read_declaration(manifest)
    assert not declared["errors"] and not declared["warnings"]
    with app() as client:
        assert not fm.check_tools(declared, client.get("/api/agent/tools").json()["tools"])
        sent = client.post("/api/transcripts/upload", params={"name": "Reunión.wav", "language": "es"}, content=recording((1, 3), 6)).json()
        while client.get(f"/api/transcripts/{sent['id']}").json()["status"] in ("queued", "running"):
            time.sleep(0.05)
        read = ready(client, client.post("/api/listening", json={"text": NOTE}).json()["id"])
        token = (tmp_path / "mcp-token").read_text().strip()
        headers = {"Authorization": f"Bearer {token}"}
        things = client.get("/api/family/things", headers=headers).json()["things"]
        assert {thing["uri"] for thing in things} == {f"hoard://boltagon/transcript/{sent['id']}", f"hoard://boltagon/reading/{read['id']}"}
        for thing in things:
            blocks = client.get("/api/family/things/preview", params={"uri": thing["uri"]}, headers=headers).json()["blocks"]
            assert blocks[0]["as"] == "audio" and blocks[0]["seconds"] > 0.5 and max(blocks[0]["peaks"]) > 0.5 and blocks[1]["as"] == "text"
            assert client.get(blocks[0]["src"], headers=headers).content[:4] == b"RIFF"
            wav = client.get("/api/family/material", params={"uri": thing["uri"], "type": "audio/wav"}, headers=headers).json()
            assert Path(wav["path"]).is_file()
            text = client.get("/api/family/material", params={"uri": thing["uri"], "type": "text/markdown"}, headers=headers).json()["text"]
            assert len(text) > 20
