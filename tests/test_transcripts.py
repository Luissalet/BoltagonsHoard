"""The transcript library with invented recordings and a recogniser that hears tone bursts."""

import hashlib
import io
import json
import time
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import main
from boltagon_hoard.hoard_link.agentkit import AppError
from boltagon_hoard.hub_client import HubClient
from boltagon_hoard.longform import RATE, WINDOW_S, build_segments, subtitle_cues, windows

BASE_URL = "http://127.0.0.1:5253"


class BurstSpeech:
    """Each burst of sound is one word, so its time can be checked against the original recording."""

    enabled, gpu, _state = True, 1, "ready"

    def __init__(self):
        self.calls = []
        self.fail = None

    def health(self):
        return {"state": self._state, "engine": "test", "model": "bursts", "gpu": 1, "warm": True}

    def warm(self):
        return None

    def close(self):
        pass

    def recognize(self, audio, *, language, prompt, hotwords, vad, timeout, attempt, **_):
        if self.fail:
            raise self.fail
        with wave.open(io.BytesIO(audio)) as wav:
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        self.calls.append(samples.size / RATE)
        loud = np.abs(samples.astype(int)) > 1000
        edges = np.flatnonzero(np.diff(np.concatenate([[0], np.convolve(loud, np.ones(800), "same") > 0, [0]])))
        found = [(start / RATE, stop / RATE) for start, stop in zip(edges[::2], edges[1::2])]
        attempt.model = "bursts"
        attempt.words = [{"word": f" toque{'.' if index % 2 else ''}", "start": start, "end": stop, "probability": 0.9}
                         for index, (start, stop) in enumerate(found)]
        return "".join(item["word"] for item in attempt.words).strip(), "es", samples.size / RATE


def recording(bursts, seconds):
    samples = np.zeros(int(seconds * RATE), dtype="<i2")
    for start in bursts:
        span = slice(int(start * RATE), int((start + 0.4) * RATE))
        samples[span] = (8000 * np.sin(np.arange(span.stop - span.start) * 0.2)).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(samples.tobytes())
    return output.getvalue()


@pytest.fixture
def speech():
    return BurstSpeech()


@pytest.fixture
def client(tmp_path, speech):
    with TestClient(main.create_app(data_dir=tmp_path, resident_stt=speech), base_url=BASE_URL) as test_client:
        yield test_client


def finished(client, transcript_id):
    for _ in range(200):
        view = client.get(f"/api/transcripts/{transcript_id}").json()
        if view["status"] not in ("queued", "running"):
            return view
        time.sleep(0.05)
    raise AssertionError("the transcription did not finish")


def uploaded(client, bursts=(1, 3, 12, 31, 55), seconds=60, name="Reunión.wav"):
    response = client.post("/api/transcripts/upload", params={"name": name, "language": "es"}, content=recording(bursts, seconds))
    assert response.status_code == 201, response.text
    return finished(client, response.json()["id"])


def test_long_recording_is_cut_at_silence_and_keeps_the_original_times(client, speech):
    bursts = (1, 3, 12, 31, 55)
    view = uploaded(client, bursts)
    assert view["status"] == "done" and view["language"] == "es" and view["duration_ms"] == 60_000
    assert len(speech.calls) > 2 and max(speech.calls) <= WINDOW_S
    starts = [item["start_ms"] for item in view["segments"]]
    for burst in bursts[2:]:
        assert any(abs(start - burst * 1000) < 80 for start in starts), (burst, starts)
    assert client.get(f"/api/transcripts/{view['id']}/media", headers={"Range": "bytes=0-99"}).status_code == 206
    assert [item["id"] for item in client.get("/api/transcripts", params={"query": "toque"}).json()["items"]] == [view["id"]]


def test_window_never_cuts_a_word_when_there_is_a_pause():
    samples = np.frombuffer(recording((5, 20, 23.2), 40)[44:], dtype="<i2")
    cuts = [offset / RATE for offset, _ in windows(iter(np.array_split(samples, 37)))][1:]
    assert cuts and all(not (burst <= cut <= burst + 0.4) for cut in cuts for burst in (5, 20, 23.2))


def test_corrections_keep_time_and_can_be_undone(client):
    view = uploaded(client)
    first = view["segments"][0]
    edited = client.patch(f"/api/transcripts/{view['id']}/segments/{first['key']}", json={
        "text": "Hola  Marta Ruiz", "speaker": "Ana", "revision": view["revision"]}).json()
    assert edited["segments"][0] | {"text": "Hola Marta Ruiz", "speaker": "Ana"} == edited["segments"][0]
    assert (edited["segments"][0]["start_ms"], edited["segments"][0]["end_ms"]) == (first["start_ms"], first["end_ms"])
    stale = client.patch(f"/api/transcripts/{view['id']}/segments/{first['key']}", json={"text": "x", "revision": view["revision"]})
    assert stale.status_code == 409

    parts = client.post(f"/api/transcripts/{view['id']}/segments/{first['key']}/split", json={"word": 1}).json()["segments"]
    assert [item["text"] for item in parts[:2]] == ["Hola", "Marta Ruiz"] and parts[0]["end_ms"] == parts[1]["start_ms"]
    joined = client.post(f"/api/transcripts/{view['id']}/segments/{first['key']}/merge", json={}).json()["segments"]
    assert joined[0]["text"] == "Hola Marta Ruiz" and len(joined) == len(view["segments"])
    swapped = client.post(f"/api/transcripts/{view['id']}/replace", json={"find": "marta ruiz", "replacement": "Marta Ruz"}).json()
    assert swapped["replaced"] == 1 and swapped["segments"][0]["text"] == "Hola Marta Ruz"
    for _ in range(4):
        last = client.post(f"/api/transcripts/{view['id']}/undo").json()
    assert last["segments"] == view["segments"] and not last["can_undo"]


def test_phrase_is_recognised_again_from_its_own_interval(client, speech):
    view = uploaded(client)
    third = next(item for item in view["segments"] if item["start_ms"] > 11_000)
    speech.calls.clear()
    proposal = client.post(f"/api/transcripts/{view['id']}/segments/{third['key']}/recognise", json={"language": "en"}).json()
    assert proposal["text"] == "toque" and speech.calls == [pytest.approx((third["end_ms"] - third["start_ms"]) / 1000 + 0.3, abs=0.01)]


def test_subtitles_share_out_an_edited_phrase():
    words = [{"word": word, "start_s": index, "end_s": index + 0.8, "p": 1, "language": "es"}
             for index, word in enumerate("una frase larga que sigue y sigue hasta llenar varias líneas de subtítulo".split())]
    (segment,) = build_segments(words)
    cues = subtitle_cues([segment], max_chars=30)
    assert len(cues) > 2 and all(len(cue["text"]) <= 30 for cue in cues) and cues[1]["start_s"] == cues[1]["start_s"] // 1
    edited = subtitle_cues([{**segment, "text": "otra " * 20, "words": []}], max_chars=30)
    assert edited[0]["start_s"] == 0 and edited[-1]["end_s"] == pytest.approx(segment["end_ms"] / 1000)


def test_exports_and_trash(client):
    view = uploaded(client)
    key = view["segments"][0]["key"]
    client.patch(f"/api/transcripts/{view['id']}/segments/{key}", json={"speaker": "Ana"})
    srt = client.get(f"/api/transcripts/{view['id']}/export", params={"format": "srt"})
    assert srt.text.startswith("1\n00:00:0") and "Ana: " in srt.text and "filename*=UTF-8''Reuni%C3%B3n.srt" in srt.headers["content-disposition"]
    assert client.get(f"/api/transcripts/{view['id']}/export", params={"format": "vtt"}).text.startswith("WEBVTT")
    phrases = client.get(f"/api/transcripts/{view['id']}/export", params={"format": "json"}).json()
    assert phrases["segments"][0].keys() == {"key", "start_ms", "end_ms", "text", "speaker"}
    assert client.delete(f"/api/transcripts/{view['id']}").json()["deleted"]
    assert client.get(f"/api/transcripts/{view['id']}").status_code == 404
    assert client.post(f"/api/transcripts/{view['id']}/restore").json()["title"] == "Reunión"


def test_dictation_keeps_its_final_text_phrases_and_sound(client):
    view = client.post("/api/transcripts", json={
        "source": "dictation", "language": "es-ES", "document": "Compra pan y leche.",
        "segments": [{"start_ms": 0, "end_ms": 900, "text": "Compra pan"}, {"start_ms": 1000, "end_ms": 1900, "text": "eh y leche"}],
    }).json()
    assert view["status"] == "done" and view["document"] == "Compra pan y leche." and view["title"] == "Compra pan y leche."
    kept = client.post(f"/api/transcripts/{view['id']}/recording", params={"name": "dictado.wav"}, content=recording((0.1,), 2))
    assert kept.status_code == 201 and kept.json()["media"]["name"] == "dictado.wav"
    preferences = client.put("/api/dictation/preferences", json={"language": "en", "vocabulary": ["Boltagon"], "auto_copy": False}).json()
    assert client.get("/api/dictation/preferences").json() == preferences and preferences["vocabulary"] == ["Boltagon"]


def test_file_jobs_use_the_resident_and_give_way_to_live_dictation(client, speech, tmp_path):
    token = (tmp_path / "mcp-token").read_text().strip()
    source = tmp_path / "nota.wav"
    source.write_bytes(recording((2, 30), 33))

    def agent(tool, **arguments):
        return client.post(f"/api/agent/{tool}", headers={"Authorization": f"Bearer {token}"}, json=arguments)

    job = agent("transcribe_file", path=str(source), language="es", wait_s=20).json()
    assert job["status"] == "done" and job["duration_s"] == 33.0
    assert job["segments"][-1]["start_s"] == pytest.approx(30, abs=0.1) and job["segments"][0]["words"][0]["word"] == "toque"
    assert agent("transcribe_status", job_id=job["job_id"]).json()["text"] == job["text"]
    speech._state = "unavailable"
    assert agent("transcribe_file", path=str(source)).status_code == 503


class Family:
    """Atlas and Talos as they answer through the Hub."""

    def __init__(self, data):
        self.data, self.calls, self.files = data, [], {}
        self.closed = set()
        self.started = []

    def call_app(self, app, tool, arguments, *, token, timeout_s):
        self.calls.append((app, tool, arguments))
        if app in self.closed:
            raise AppError("app_down", "closed", status=503)
        if tool == "atlas_file_download":
            return {"ok": True, "state": "available", "download_url": "http://127.0.0.1:1/file", "filename": "r.wav"}
        if tool == "atlas_projects":
            return {"projects": [{"id": "demo", "name": "Demo", "sphere": "work"}]}
        if tool == "atlas_file_upload":
            import base64
            self.files[arguments["upload_id"]] = self.files.get(arguments["upload_id"], b"") + base64.b64decode(arguments["data"])
            return {"ok": True, "file": {"id": "f1"}}
        if tool == "register_work_file":
            payload = arguments["payload"]
            stored = self.files[payload["upload_id"]]
            assert hashlib.sha256(stored).hexdigest() == payload["sha256"] and len(stored) == payload["size_bytes"]
            return {"status": "done", "request_id": arguments["request_id"],
                    "result": {"uri": f"hoard://atlas/file/{payload['upload_id'][:8]}", "revision": "sha256:" + payload["sha256"]}}
        if tool == "minutes_from_segments":
            return {"status": "done", "request_id": arguments["request_id"],
                    "result": {"uri": "hoard://talos/digest/meeting-7", "revision": "1"}}
        raise AssertionError(tool)


@pytest.fixture
def family(tmp_path, speech, monkeypatch):
    data = recording((1, 13, 20), 25)
    hub = Family(data)
    monkeypatch.setattr(HubClient, "call_app", lambda self, *args, **kwargs: hub.call_app(*args, **kwargs))
    monkeypatch.setattr(HubClient, "start_app", lambda self, app, *, token: hub.started.append(app) or hub.closed.discard(app) or True)
    app = main.create_app(data_dir=tmp_path, resident_stt=speech, hub_client=HubClient("http://127.0.0.1:1"))
    with TestClient(app, base_url=BASE_URL) as test_client:
        hub.client, hub.token = test_client, (tmp_path / "mcp-token").read_text().strip()
        yield hub


def agent(hub, tool, arguments):
    response = hub.client.post("/api/agent/call", headers={"Authorization": f"Bearer {hub.token}"}, json={"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()


def test_timed_transcript_answers_on_the_clock_of_the_original(family, monkeypatch):
    monkeypatch.setattr("boltagon_hoard.transcripts.urlopen", lambda request, timeout: io.BytesIO(family.data))
    envelope = {
        "v": 1, "request_id": "ensayo-1", "flow_id": "ensayo", "scope": {"sphere": "work"},
        "origin": {"uri": "hoard://baird/recording/demo", "revision": "1"},
        "project": {"uri": "hoard://atlas/project/demo", "revision": "1"},
        "payload": {"language": "es", "start_ms": 12_000, "end_ms": 24_000, "audio": {
            "file": {"uri": "hoard://atlas/file/media", "revision": "1"}, "mime": "audio/wav",
            "sha256": hashlib.sha256(family.data).hexdigest(), "size_bytes": len(family.data)}},
    }
    assert agent(family, "family_delivery_get", {"request_id": "ensayo-1"})["status"] == "missing"
    receipt = agent(family, "timed_transcript", envelope)
    for _ in range(200):
        if receipt["status"] != "pending":
            break
        time.sleep(0.05)
        receipt = agent(family, "family_delivery_get", {"request_id": "ensayo-1"})
    assert receipt["status"] == "done" and receipt["result"]["uri"].startswith("hoard://atlas/file/")
    (stored,) = family.files.values()
    record = json.loads(stored)
    assert record["media"] == envelope["payload"]["audio"] and record["language"] == "es"
    assert record["segments"][0]["start_ms"] == pytest.approx(13_000, abs=80)
    assert agent(family, "timed_transcript", envelope) == receipt
    changed = {**envelope, "payload": {**envelope["payload"], "end_ms": 23_000}}
    assert agent(family, "timed_transcript", changed)["code"] == "request_mismatch"


def test_minutes_are_sent_to_talos_opening_it_when_closed(family, monkeypatch):
    monkeypatch.setattr("boltagon_hoard.transcripts.sleep", lambda _: None)
    view = uploaded(family.client)
    family.closed.add("talos")
    sent = family.client.post(f"/api/transcripts/{view['id']}/send", json={"target": "minutes", "project_id": "demo"})
    assert sent.status_code == 200, sent.text
    assert family.started == ["talos"]
    assert sent.json()["sends"][0]["receipt"]["result"]["uri"] == "hoard://talos/digest/meeting-7"
    envelope = next(arguments for _, tool, arguments in reversed(family.calls) if tool == "minutes_from_segments")
    assert envelope["origin"]["uri"] == view["uri"] and envelope["scope"] == {"sphere": "work"}
    assert envelope["payload"]["segments"][0]["start_ms"] == view["segments"][0]["start_ms"] and envelope["payload"]["media"]["sha256"]
    assert family.client.get("/api/transcripts/projects").json()["items"][0]["id"] == "demo"


def test_a_note_becomes_an_email_and_survives_a_silent_model(family, monkeypatch):
    asked = []

    def answer(url, body, **_):
        asked.append(body)
        return 200, {"ok": True, "text": "```json\n{\"text\": \"Hola, Marta:\\n\\nMando la factura.\"}\n```"}

    monkeypatch.setattr("boltagon_hoard.compose.fetch", answer)
    sent = family.client.post("/api/dictation/compose", json={"text": "dile a marta que mando la factura", "style": "email"})
    assert sent.json()["text"] == "Hola, Marta:\n\nMando la factura." and "email body" in asked[0]["messages"][1]["content"]
    monkeypatch.setattr("boltagon_hoard.compose.fetch", lambda *_, **__: (None, None))
    silent = family.client.post("/api/dictation/compose", json={"text": "algo", "style": "list"})
    assert silent.status_code == 503 and "sigue igual" in silent.json()["detail"]["details"]["message_es"]
