"""Each person is a tone here: the networks are replaced by one that hears pitch, and everything else is the real thing."""

import json
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from boltagon_hoard.main import create_app
from boltagon_hoard.speakers import service as speaker_service
from boltagon_hoard.speakers.activity import RATE, VOICES
from boltagon_hoard.speakers.people import KnownVoices
from boltagon_hoard.speakers.service import Speakers
from boltagon_hoard.speakers.session import Conversation, follow
from boltagon_hoard.speakers.voices import turns_of, unit

PITCH = {"ana": 200, "luz": 420, "teo": 800, "bea": 1500}


def tone(who: str, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return (0.2 * np.sin(2 * np.pi * PITCH[who] * t)).astype(np.float32)


def talk(*script) -> bytes:
    """``("ana", 3), 0.5, (("ana", "luz"), 1)``: who and how long, silences, and people at once."""
    parts = []
    for item in script:
        if isinstance(item, (int, float)):
            parts.append(np.zeros(int(item * RATE), np.float32))
        else:
            who, seconds = item
            parts.append(sum(tone(name, seconds) for name in ([who] if isinstance(who, str) else who)))
    return (np.concatenate(parts) * 32767).astype("<i2").tobytes()


def heard(samples: np.ndarray) -> dict[str, float]:
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples)), 4096))
    level = {who: float(spectrum[round(p * 4096 / RATE) - 2:round(p * 4096 / RATE) + 3].max()) for who, p in PITCH.items()}
    top = max(level.values())
    return {who: value for who, value in level.items() if top > 1 and value > 0.4 * top}


class Pitch:
    """One slot for each tone, in order of arrival; ``late`` steps behind like the real one."""

    def __init__(self, late=0, splits=()):
        self.late, self.slots, self.sound, self.frames, self.splits = late, {}, np.zeros(0, np.float32), 0, dict(splits)

    def _rows(self, upto):
        rows = []
        while self.frames < upto:
            piece = self.sound[self.frames * 160:(self.frames + 10) * 160]
            row = np.zeros(VOICES, np.float32)
            for who in heard(piece) if len(piece) > 200 else ():
                key = (who, self.frames >= self.splits.get(who, 1 << 30))      # the network may lose someone and start again
                row[self.slots.setdefault(key, len(self.slots))] = 0.95
            count = min(10, upto - self.frames)
            rows += [row] * count
            self.frames += count
        return np.array(rows, np.float32).reshape(-1, VOICES)

    def feed(self, samples):
        self.sound = np.concatenate([self.sound, samples])
        ready = len(self.sound) // 160 - self.late
        return self._rows(self.frames + max(0, ready - self.frames) // 100 * 100)

    def finish(self):
        return self._rows(len(self.sound) // 160)


class PitchPrinter:
    def print_of(self, samples):
        if len(samples) < RATE // 2:
            return None
        level = heard(samples[:4096 * (len(samples) // 4096)][:RATE])
        return unit(np.array([level.get(who, 0.0) for who in PITCH], np.float32) + 0.05) if level else None


class Pitches:
    installed = True

    def __init__(self, splits=()):
        self.splits = splits

    def open(self, profile):
        return Pitch(300 if profile == "live" else 0, self.splits if profile == "live" else ())

    def printer(self):
        return PitchPrinter()

    def state(self):
        return "ready"

    def hold(self):
        pass

    def release(self):
        pass


def listen(sound: bytes, people=None, splits=()) -> Conversation:
    nets = Pitches(splits)
    item = Conversation(nets.open, nets.printer, people)
    for at in range(0, len(sound), RATE):
        item.feed(sound[at:at + RATE])
    return item


def turns(view):
    return [(t["voice"], round(t["start_s"]), round(t["end_s"])) for t in view["turns"]]


def test_live_turns_are_replaced_from_where_they_change_and_the_review_covers_the_end():
    sound = talk(("ana", 4), 1, ("luz", 5), 1, ("ana", 6))
    nets = Pitches()
    item, mine = Conversation(nets.open, nets.printer), []
    for at in range(0, len(sound), RATE):
        changed = item.feed(sound[at:at + RATE])
        if changed:
            mine = [t for t in mine if t["start_s"] < changed["from_s"]] + changed["turns"]
    assert mine == item.view()["turns"] and turns(item.view()) == [("v1", 0, 4), ("v2", 5, 10), ("v1", 11, 14)]
    final = item.finish()
    assert final["final"] and turns(final) == [("v1", 0, 4), ("v2", 5, 10), ("v1", 11, 17)]
    assert [(v["id"], v["name"], v["state"]) for v in final["voices"]] == [("v1", None, "unknown"), ("v2", None, "unknown")]


class Hasty(Pitches):
    """With little heard it takes luz and teo for one person; started again later, it does not."""

    def open(self, profile):
        first, self.opened = not getattr(self, "opened", False), True
        one = super().open(profile)
        if first:
            one.slots = {("luz", False): 1, ("teo", False): 1, ("ana", False): 0}
        return one


def test_the_start_is_gone_over_again_during_the_conversation_and_names_stay_with_their_voice(tmp_path):
    people = KnownVoices(tmp_path / "people.sqlite3", "tones")
    sound = talk(("ana", 6), 1, ("luz", 7), 1, ("teo", 5), 1, ("ana", 5), 1, ("luz", 4), 1, ("teo", 4), 1, ("ana", 4), 6)
    nets = Hasty()
    item, mine, voices = Conversation(nets.open, nets.printer, people), [], []
    for at in range(0, len(sound), RATE):
        changed = item.feed(sound[at:at + RATE])
        if changed:
            mine = [t for t in mine if t["start_s"] < changed["from_s"]] + changed["turns"]
            voices.append(len(item.voices))
        if at == RATE * 2 * 24:
            assert len(item.voices) == 2
            item.name("v2", "Luz", source="call")
    assert voices[-1] == 3 and mine == item.view()["turns"]
    who = {v["id"]: v["name"] for v in item.view()["voices"]}
    assert [(who[t["voice"]] or t["voice"], round(t["start_s"])) for t in mine] == \
        [("v1", 0), ("Luz", 7), ("v3", 15), ("v1", 21), ("Luz", 27), ("v3", 32), ("v1", 37)]
    # What is remembered of her is only her voice, not the mixture of the start.
    printed = PitchPrinter()
    assert people.match(printed.print_of(tone("luz", 3)), 10)[0].confidence > 0.95
    assert not [m for m in people.match(printed.print_of(tone("teo", 3)), 10) if m.confidence > 0.4]


def test_somebody_who_comes_back_as_someone_new_is_the_same_voice():
    sound = talk(("ana", 6), 1, ("luz", 6), 1, ("ana", 8), 4)
    item = listen(sound, splits={"ana": 1000}.items())
    assert turns(item.view())[-1][0] == "v1" and len(item.voices) == 2


def test_a_name_is_said_once_and_holds_backwards_and_after_the_review():
    item = listen(talk(("ana", 6), 1, ("luz", 6), 1, ("ana", 6), 4))
    item.name("v1", "Marta")
    assert [v["name"] for v in item.describe()] == ["Marta", None]
    item.finish()
    voices = {v["id"]: v for v in item.describe()}
    assert voices["v1"]["name"] == "Marta" and voices["v1"]["state"] == "confirmed" and voices["v1"]["first_s"] < 1


def test_people_are_recognised_next_time_with_how_sure_it_is_and_never_twice(tmp_path):
    people = KnownVoices(tmp_path / "people.sqlite3", "pitch")
    first = listen(talk(("ana", 8), 1, ("luz", 8), 4), people)
    first.name("v1", "Marta", uri="hoard://people/person/7", source="one")
    second = listen(talk(("teo", 6), 1, ("ana", 8), 1, ("luz", 3), 4), people)
    known = {v["id"]: v for v in second.describe()}
    assert (known["v2"]["name"], known["v2"]["state"], known["v2"]["uri"]) == ("Marta", "known", "hoard://people/person/7")
    assert known["v2"]["confidence"] >= 0.9 and known["v1"]["name"] is None and known["v3"]["name"] is None
    second.refuse("v2")
    assert next(v for v in second.describe() if v["id"] == "v2")["name"] is None
    second.name("v1", "Teo", source="two")
    assert [p["name"] for p in people.listing()] == ["Marta", "Teo"]
    second.refuse("v1")                                       # said by mistake: nothing of it stays
    assert [p["name"] for p in people.listing()] == ["Marta"]


def test_two_people_who_sound_the_same_are_asked_and_none_is_written(tmp_path):
    people = KnownVoices(tmp_path / "people.sqlite3", "pitch")
    for name in ("Marta", "Eva"):
        listen(talk(("ana", 8), 4), people).name("v1", name, source=name)
    voice = listen(talk(("ana", 8), 4), people).describe()[0]
    assert voice["state"] == "maybe" and voice["confidence"] <= 0.5 and {o["name"] for o in voice["options"]} == {"Marta", "Eva"}


def test_little_voice_names_nobody(tmp_path):
    people = KnownVoices(tmp_path / "people.sqlite3", "pitch")
    listen(talk(("ana", 8), 4), people).name("v1", "Marta")
    assert listen(talk(("ana", 1.5), 1, ("luz", 6), 4), people).describe()[0]["name"] is None


def test_known_voices_are_listed_renamed_and_forgotten_for_good(tmp_path):
    people = KnownVoices(tmp_path / "people.sqlite3", "pitch")
    vector = unit(np.arange(1, 5, dtype=np.float32))
    marta = people.person("Marta")
    assert people.learn(marta, vector, 30, "one/v1") and not people.learn(marta, vector, 1)
    people.learn(marta, vector, 40, "one/v1")                 # the same meeting again takes its own place
    assert [(p["name"], p["prints"], p["seconds"]) for p in people.listing()] == [("Marta", 1, 40.0)]
    people.rename(marta, "Marta Ruiz")
    assert people.person("marta ruiz", "hoard://people/person/7") == marta
    assert people.forget(marta) == 1 and people.listing() == [] and people.match(vector, 60) == []
    raw = b"".join(p.read_bytes() for p in tmp_path.iterdir())
    assert vector.astype("<f4").tobytes() not in raw and b"Marta" not in raw


def test_prints_of_a_person_cover_the_ways_they_sound(tmp_path):
    people = KnownVoices(tmp_path / "people.sqlite3", "pitch")
    marta, rng = people.person("Marta"), np.random.default_rng(1)
    call, room = unit(rng.standard_normal(16)), unit(rng.standard_normal(16))
    people.learn(marta, room, 20, "room")
    for n in range(14):
        people.learn(marta, unit(call + 0.02 * rng.standard_normal(16)), 20, f"call {n}")
    assert people.get(marta)["prints"] == 10 and people.match(room, 60)[0].confidence > 0.9


def test_words_follow_the_voice_and_a_yes_in_passing_does_not_cut_the_phrase():
    words = [{"word": w, "start_s": i * 0.4, "end_s": i * 0.4 + 0.35} for i, w in enumerate("lo cerramos el jueves sin falta. Vale, me encargo yo".split())]
    score = np.array([[0.9, 0.05]] * 6 + [[0.05, 0.9]] * 4, np.float32)
    assert follow(score, words) == [0] * 6 + [1] * 4
    score[2] = [0.45, 0.6]
    assert follow(score, words) == [0] * 6 + [1] * 4


def test_two_at_once_is_the_line_of_who_leads_and_says_who_else_was_heard():
    item = listen(talk(("ana", 4), (("ana", "luz"), 1.5), ("ana", 2), 1, ("luz", 5), 4))
    part, = item.attribute(0, 7.5)
    assert part["voice"] == "v1" and part["over"] == ["v2"]


def test_the_owner_heard_back_through_the_call_is_not_a_stranger():
    item = listen(talk(("luz", 6), 1, ("ana", 6), 4))
    for _ in range(2):
        item.own_voice(talk(("ana", 5)))
    assert [(v["id"], v["own"]) for v in item.describe()] == [("v1", False), ("v2", True)]


# -------------------------------------------------------------------------------------------------- the service
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(speaker_service, "Networks", lambda *a, **k: Pitches())
    app = create_app(data_dir=tmp_path, transcriber=lambda *a, **k: None)
    with TestClient(app, base_url="http://127.0.0.1:5253") as http:
        http.headers["authorization"] = f"Bearer {(tmp_path / 'mcp-token').read_text().strip()}"
        yield http


def wav(path, sound):
    import wave
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(sound)
    return path


def test_a_call_from_the_first_word_to_the_names(client):
    sound = talk(("ana", 6), 1, ("luz", 6), 1, ("ana", 5))
    with client.websocket_connect("ws://127.0.0.1:5253/api/speech/speakers/stream") as call:
        call.send_text(json.dumps({"type": "start", "version": "boltagon.speakers/v1", "source": "meeting-1"}))
        talk_id = call.receive_json()["id"]
        for at in range(0, len(sound), RATE):
            call.send_bytes(sound[at:at + RATE])
        first = call.receive_json()
        assert first["type"] == "turns" and first["turns"][0]["voice"] == "v1"
        call.send_text(json.dumps({"type": "finish"}))
        while call.receive_json()["type"] != "reviewing":
            pass
    done = client.get(f"/api/speech/speakers/{talk_id}?wait_s=20").json()
    assert done["state"] == "done" and turns(done) == [("v1", 0, 6), ("v2", 7, 13), ("v1", 14, 19)]
    named = client.post(f"/api/speech/speakers/{talk_id}/voices/v2", json={"name": "Luz"}).json()
    assert named["voices"][1]["name"] == "Luz"
    assert client.get("/api/speech/speakers/people").json()["people"][0]["name"] == "Luz"
    sample = client.get(f"/api/speech/speakers/{talk_id}/voices/v2/sample")
    assert sample.headers["content-type"] == "audio/wav" and len(sample.content) > RATE * 4
    lines = client.post(f"/api/speech/speakers/{talk_id}/lines", json={"lines": [
        {"id": 4, "start_s": 0.0, "end_s": 13.0, "text": "uno dos tres cuatro", "words": [
            {"word": w, "start_s": s, "end_s": s + 1} for w, s in (("uno", 1), ("dos", 3), ("tres", 8), ("cuatro", 10))]}]}).json()["lines"]
    assert [(p["voice"], p["text"]) for p in lines[0]["parts"]] == [("v1", "uno dos"), ("v2", "tres cuatro")]
    person = client.get("/api/speech/speakers/people").json()["people"][0]["id"]
    assert client.delete(f"/api/speech/speakers/people/{person}").json()["forgotten"] == 1
    assert client.delete(f"/api/speech/speakers/{talk_id}").json()["ok"]
    assert client.get(f"/api/speech/speakers/{talk_id}").status_code == 404


def test_a_recording_with_its_phrases_by_route_and_by_agent(client, tmp_path):
    pytest.importorskip("av")
    path = wav(tmp_path / "reunion.wav", talk(("teo", 5), 1, ("bea", 5)))
    lines = [{"id": "a", "start_s": 0.2, "end_s": 4.8, "text": "hola"}, {"id": "b", "start_s": 6.1, "end_s": 10.8, "text": "buenas"}]
    answer = client.post("/api/speech/speakers/file?wait_s=20", json={"path": str(path), "lines": lines}).json()
    assert answer["state"] == "done" and [line["parts"][0]["voice"] for line in answer["lines"]] == ["v1", "v2"]
    call = client.post("/api/agent/call", json={"name": "speakers_separate", "arguments": {"path": str(path), "wait_s": 20}}).json()
    assert call["state"] == "done" and len(call["voices"]) == 2
    upload = client.post("/api/speech/speakers/file?wait_s=20", content=path.read_bytes(), headers={"content-type": "audio/wav"}).json()
    assert len(upload["voices"]) == 2 and not list(tmp_path.glob("**/speakers-*"))
    assert client.post("/api/speech/speakers/file", json={"path": str(path)}, headers={"authorization": ""}).status_code == 401


def test_without_the_model_it_says_what_is_missing(tmp_path):
    with TestClient(create_app(data_dir=tmp_path, transcriber=lambda *a, **k: None), base_url="http://127.0.0.1:5253") as http:
        answer = http.post("/api/speech/speakers/file", content=talk(("ana", 1)), headers={"content-type": "audio/wav"})
        assert answer.status_code == 503 and "Boltagon" in answer.json()["detail"]["details"]["message_es"]
        assert any(m["id"] == "speakers" and m["state"] == "missing" for m in http.get("/api/speech/models").json()["models"])


def test_a_kept_transcript_gets_its_voices_and_a_likely_name_is_only_asked(client, tmp_path):
    sound = wav(tmp_path / "junta.wav", talk(("ana", 6), 1, ("luz", 6), 1, ("ana", 5), 1))
    phrases = [{"key": "p1", "start_ms": 0, "end_ms": 13_000, "text": "Empezamos ya. Yo aviso mañana.",
                "words": [{"word": w, "start_ms": a, "end_ms": a + 900} for w, a in (("Empezamos", 500), ("ya.", 4000), ("Yo", 7500), ("aviso", 9000), ("mañana.", 11_000))]},
               {"key": "p2", "start_ms": 14_000, "end_ms": 19_000, "text": "Muy bien."}]
    made = client.post("/api/transcripts", json={"path": str(sound), "title": "Junta", "segments": phrases}).json()
    url = f"/api/transcripts/{made['id']}/voices"
    first = client.get(url).json()
    assert (first["state"], first["can"], first["voices"]) == ("none", True, [])

    def finished():
        client.post(url, json={}).raise_for_status()
        for _ in range(200):
            now = client.get(url).json()
            if now["state"] != "working":
                return now
            time.sleep(0.02)
        raise AssertionError("still working")

    done = finished()
    said = client.get(f"/api/transcripts/{made['id']}").json()
    assert [(s["speaker"], s["text"]) for s in said["segments"]] == [("Voz 1", "Empezamos ya."), ("Voz 2", "Yo aviso mañana."), ("Voz 1", "Muy bien.")]
    assert said["segments"][0]["key"] == "p1" and said["segments"][1]["start_ms"] == 7500 and all("maybe" not in v for v in done["voices"])
    named = client.post(url + "/name", json={"speaker": "Voz 2", "name": "Luz Prat"}).json()
    assert named["segments"][1]["speaker"] == "Luz Prat" and named["voices"]["voices"][1]["label"] == "Luz Prat"
    assert [p["name"] for p in client.get("/api/speech/speakers/people").json()["people"]] == ["Luz Prat"]

    # Another recording: she is asked, not written; and a wrong guess goes away.
    again = client.post("/api/transcripts", json={"path": str(sound), "title": "Otra", "segments": phrases}).json()
    url = f"/api/transcripts/{again['id']}/voices"
    maybe = finished()["voices"][1]
    assert maybe["label"] == "Voz 2" and maybe["maybe"]["name"] == "Luz Prat" and 0.9 <= maybe["maybe"]["confidence"] <= 0.98
    assert client.post(url + "/refuse", json={"speaker": "Voz 2"}).json()["voices"][1].keys() == {"label", "voice", "seconds"}
    back = client.post(f"/api/transcripts/{again['id']}/undo").json()
    assert [s["text"] for s in back["segments"]] == [p["text"] for p in phrases] and client.get(url).json()["voices"] == []


def test_a_phrase_without_times_is_heard_again_by_whoever_transcribes_and_cut_where_people_change(tmp_path, monkeypatch):
    from test_transcripts import BurstSpeech

    monkeypatch.setattr(speaker_service, "Networks", lambda *a, **k: Pitches())
    with TestClient(create_app(data_dir=tmp_path, resident_stt=BurstSpeech()), base_url="http://127.0.0.1:5253") as http:
        http.headers["authorization"] = f"Bearer {(tmp_path / 'mcp-token').read_text().strip()}"
        sound = wav(tmp_path / "dos.wav", talk(1, ("ana", 4), 1, ("luz", 4), 1))
        lines = [{"id": 1, "start_s": 1.0, "end_s": 10.0, "text": "¿Empezamos? Empezamos."}]
        done = http.post("/api/speech/speakers/file", params={"wait_s": 20}, json={"path": str(sound), "lines": lines, "language": "es"}).json()
        assert [(p["voice"], p["text"]) for p in done["lines"][0]["parts"]] == [("v1", "¿Empezamos?"), ("v2", "Empezamos.")]
