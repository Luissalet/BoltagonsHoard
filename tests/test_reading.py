import time
import wave
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard.main import create_app
from boltagon_hoard.reading_voices import catalogue, read_age, read_gender, read_traits, suggest, suggest_narrator

BASE_URL = "http://127.0.0.1:5253"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_READING_ENGINE", "tone-double")
    monkeypatch.setenv("BOLTAGON_TTS_ENGINE", "tone-double")
    with TestClient(create_app(data_dir=tmp_path), base_url=BASE_URL) as client:
        yield client


def wait(client, answer, seconds=10):
    keys = [row["clip"] for row in answer["lines"] if "clip" in row]
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        rows = client.post("/api/reading/status", json={"clips": keys}).json()
        if all(row["state"] in ("ready", "error", "missing") for row in rows["clips"]):
            return rows
        time.sleep(0.02)
    raise AssertionError(rows)


def prepare(client, *lines, **extra):
    answer = client.post("/api/reading/prepare", json={"lines": list(lines), **extra})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_changed_phrase_is_the_only_one_spoken_again(studio):
    lines = [{"text": "La puerta estaba abierta.", "voice": "clara"}, {"text": "¿Quién anda ahí?", "voice": "tomas"},
             {"text": "Nadie contestó.", "voice": "clara"}]
    first = prepare(studio, *lines)
    assert wait(studio, first)["rendered"] == 3
    again = prepare(studio, *lines)
    assert [row["state"] for row in again["lines"]] == ["ready"] * 3
    lines[1]["text"] = "¿Quién anda ahí fuera?"
    changed = prepare(studio, *lines)
    assert [a["clip"] == b["clip"] for a, b in zip(first["lines"], changed["lines"])] == [True, False, True]
    assert wait(studio, changed)["rendered"] == 4
    other_voice = prepare(studio, {**lines[0], "voice": "bruno"})
    assert other_voice["lines"][0]["clip"] != first["lines"][0]["clip"]
    whispered = prepare(studio, {**lines[0], "delivery": "whisper"})
    assert whispered["lines"][0]["clip"] != first["lines"][0]["clip"]


def test_clips_survive_a_restart_and_play_as_wav(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_READING_ENGINE", "tone-double")
    line = {"text": "Una frase que se guarda.", "voice": "vera"}
    with TestClient(create_app(data_dir=tmp_path), base_url=BASE_URL) as client:
        wait(client, prepare(client, line))
    with TestClient(create_app(data_dir=tmp_path), base_url=BASE_URL) as client:
        row = prepare(client, line)["lines"][0]
        assert row["state"] == "ready"
        audio = client.get(row["url"])
        assert audio.headers["content-type"] == "audio/wav"
        with wave.open(BytesIO(audio.content)) as wav:
            assert (wav.getnchannels(), wav.getframerate()) == (1, 24_000)
            assert round(wav.getnframes() / 24) == pytest.approx(row["duration_ms"], abs=1)
        assert client.post("/api/reading/status", json={"clips": []}).json()["rendered"] == 0


def test_moving_the_cursor_drops_what_was_waiting(studio, monkeypatch):
    from boltagon_hoard import reading

    slow = reading.CpuVoices.speak

    def crawl(self, *args):
        time.sleep(0.08)
        return slow(self, *args)

    monkeypatch.setattr(reading.CpuVoices, "speak", crawl)
    old = prepare(studio, *({"text": f"Frase número {n} del principio.", "voice": "clara"} for n in range(30)), session="lectura")
    new = prepare(studio, {"text": "El cursor está aquí.", "voice": "alejo"}, session="lectura", wait_ms=5000)
    assert new["lines"][0]["state"] == "ready"
    rows = studio.post("/api/reading/status", json={"clips": [row["clip"] for row in old["lines"]]}).json()
    assert sum(row["state"] == "missing" for row in rows["clips"]) >= 26


def test_a_phrase_that_cannot_be_said_does_not_stop_the_rest(studio):
    answer = prepare(studio, {"text": "—…", "voice": "clara"}, {"text": "Sigue.", "voice": "nadie"}, {"text": "Aquí sí.", "voice": "clara"})
    assert [row.get("error", {}).get("code") for row in answer["lines"]] == ["reading_text", "reading_voice_unknown", None]
    assert answer["lines"][0]["error"]["message_es"]


def test_export_joins_the_chapter_with_marks(studio):
    lines = [{"text": "Llovía.", "voice": "clara", "pause_ms": 500, "mark": "Uno", "key": "a"},
             {"text": "…", "voice": "clara"},
             {"text": "Entra, que te mojas.", "voice": "remedios", "speaker": "Remedios", "pause_ms": 1000, "key": "b"},
             {"text": "Amaneció.", "voice": "clara", "mark": "Dos", "key": "c"}]
    job = studio.post("/api/reading/exports", json={"title": "La casa / 1", "lines": lines}).json()
    for _ in range(200):
        job = studio.get(f"/api/reading/exports/{job['export_id']}").json()
        if job["state"] in ("done", "error"):
            break
        time.sleep(0.02)
    assert job["state"] == "done", job
    files = {item["kind"]: item for item in job["files"]}
    marks = studio.get(files["marks"]["url"]).json()
    assert [m["key"] for m in marks["lines"]] == ["a", "b", "c"]
    assert marks["lines"][1]["start_ms"] - marks["lines"][0]["end_ms"] == pytest.approx(500, abs=1)
    assert [c["title"] for c in marks["chapters"]] == ["Uno", "Dos"]
    assert marks["chapters"][1]["start_ms"] == marks["lines"][2]["start_ms"]
    with wave.open(files["audio"]["path"]) as wav:
        assert wav.getnframes() / 24 == pytest.approx(job["duration_ms"], abs=1)
    assert "Entra, que te mojas." in studio.get(files["srt"]["url"]).text
    assert "\tRemedios: Entra, que te mojas." in studio.get(files["labels"]["url"]).text


def test_the_resident_engine_reads_with_the_same_cast(studio, tmp_path):
    engines = {row["id"]: row for row in studio.get("/api/reading/voices").json()["engines"]}
    assert engines["gpu"]["available"]
    line = {"text": "La misma voz por el otro camino.", "voice": "damian"}
    answer = prepare(studio, line, engine="gpu", wait_ms=8000)
    assert answer["lines"][0]["state"] == "ready", answer
    assert answer["lines"][0]["clip"] != prepare(studio, line)["lines"][0]["clip"]
    assert len(list((tmp_path / "reading" / "voices").glob("damian-es-*/reference.wav"))) == 1


def test_missing_voices_say_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_READING_ENGINE", "auto")
    with TestClient(create_app(data_dir=tmp_path), base_url=BASE_URL) as client:
        assert client.get("/api/reading/voices").json()["engines"][0]["reason"] == "model_missing"
        answer = client.post("/api/reading/prepare", json={"lines": [{"text": "Hola.", "voice": "clara"}]})
        assert answer.status_code == 503
        assert answer.json()["detail"]["code"] == "reading_engine_off"


def test_the_card_is_read_in_either_language():
    assert [read_age(text) for text in ("34", "sesenta y dos años", "una anciana de pueblo", "adolescente", "diez años", "thirty-one", "")] == [
        "adult", "mature", "elder", "young", "child", "adult", None]
    assert [read_gender(text) for text in ("Mujer", "male", "no binario", "?")] == ["female", "male", "neutral", None]
    assert {"rough", "warm"} <= set(read_traits("Gruñona por fuera, cariñosa por dentro"))


def test_the_cast_follows_the_cards_without_repeating_voices():
    people = [
        {"id": "r", "name": "Remedios", "gender": "mujer", "age": "78", "about": "Abuela cariñosa y algo gruñona", "lines": 14},
        {"id": "t", "name": "Teo", "gender": "hombre", "age": "9", "about": "Travieso", "lines": 9},
        {"id": "i", "name": "Irene", "gender": "mujer", "age": "33", "about": "Inspectora, firme y seca", "lines": 20},
        {"id": "g", "name": "Gaspar", "gender": "hombre", "age": "sesenta", "about": "Frío, solemne, calculador", "lines": 8},
    ]
    rows = {row["id"]: row for row in suggest(people, narrator="clara")}
    voices = catalogue()
    assert rows["r"]["voice"] == "remedios" and rows["t"]["voice"] == "leo" and rows["i"]["voice"] == "ines" and rows["g"]["voice"] == "damian"
    assert rows["g"]["reasons"]["traits"] == ["solemn", "cold"]
    crowd = suggest([{"id": str(n), "name": str(n), "gender": "male" if n % 2 else "female", "lines": n} for n in range(12)], narrator="clara")
    assert len({row["voice"] for row in crowd}) == 12
    assert all(voices[row["voice"]].gender in ("male" if int(row["id"]) % 2 else "female", "neutral") for row in crowd)
    assert suggest_narrator([]) == "clara"
    assert suggest_narrator([{"voice": "ines"}, {"voice": "vera"}]) == "alejo"
    assert suggest_narrator([{"voice": "clara"}, {"voice": "bruno"}]) == "alejo"
    assert suggest_narrator([{"voice": "clara"}, {"voice": "alejo"}]) == "ariel"

    kept = suggest([{**people[2], "voice": "olga"}, people[0]], narrator="clara")
    assert kept[0] == {"id": "i", "voice": "olga", "kept": True, "reasons": {}, "score": None}


def test_agents_get_the_same_answers(studio, tmp_path):
    token = (tmp_path / "mcp-token").read_text().strip()
    headers = {"Authorization": f"Bearer {token}"}
    call = lambda tool, args: studio.post("/api/agent/call", json={"name": tool, "arguments": args}, headers=headers)  # noqa: E731
    cast = call("reading_cast_suggest", {"characters": [{"id": "a", "name": "Ana", "gender": "mujer", "age": "30"}]})
    assert cast.status_code == 200, cast.text
    body = cast.json()
    assert body["cast"][0]["voice"] != body["narrator"]
    spoken = call("reading_prepare", {"lines": [{"text": "Hola.", "voice": body["cast"][0]["voice"]}], "wait_ms": 5000}).json()
    assert spoken["lines"][0]["state"] == "ready"
