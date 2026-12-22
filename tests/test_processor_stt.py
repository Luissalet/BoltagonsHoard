import base64
import io
import time
import json
import tarfile
import wave
from hashlib import sha256
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import speech_models
from boltagon_hoard.live_turns import _MOVES, _STEPS, adpcm_samples
from boltagon_hoard.main import create_app
from boltagon_hoard.processor_stt import FILES, ProcessorSpeech, ProcessorUnavailable, language_of
from boltagon_hoard.resident_stt import ResidentUnavailable

RATE = 16_000
TOKENS = "<unk> 0\n\u2581c 1\nar 2\nas 3\n\u2581car 4\ncas 5\na 6\nc 7\n\u2581 8\nr 9\ns 10\n\u2581d 11\nel 12\n\u2581del 13\nd 14\ne 15\nl 16\n"


class Recogniser:
    """Stands in for the native decoder: it writes how long the sound was and keeps the names it was given."""

    def __init__(self):
        self.names, self.lengths = [], []

    def create_stream(self, hotwords=None):
        self.names.append(hotwords)
        stream = SimpleNamespace(result=None)
        stream.accept_waveform = lambda rate, samples: setattr(stream, "samples", samples)
        return stream

    def decode_stream(self, stream):
        seconds = stream.samples.size / RATE
        self.lengths.append(seconds)
        stream.result = SimpleNamespace(
            text=f" Son {seconds:.1f} segundos.", tokens=["\u2581S", "on", "\u2581seg", "undos."], timestamps=[0.1, 0.2, 0.5, 0.6],
            durations=[0.1, 0.1, 0.1, 0.2], ys_log_probs=[-0.1, -0.1, 0.0, 0.0])


@pytest.fixture
def folder(tmp_path):
    place = tmp_path / "model"
    place.mkdir()
    for name in FILES:
        (place / name).write_text(TOKENS if name == "tokens.txt" else "x", encoding="utf-8")
    return place


@pytest.fixture
def processor(folder):
    recogniser = Recogniser()
    engine = ProcessorSpeech(folder, threads=1, keep_s=0, loader=lambda *_: recogniser)
    engine.double = recogniser
    yield engine
    engine.close()


@pytest.fixture
def client(processor, tmp_path):
    app = create_app(data_dir=tmp_path / "data", processor_stt=processor)
    with TestClient(app, base_url="http://127.0.0.1:5253") as client:
        yield client


def tone(seconds, level=8000):
    return (np.sin(np.arange(int(seconds * RATE)) / 5) * level).astype("<i2")


def wav(samples):
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", ""))
        audio.writeframes(samples.tobytes())
    return out.getvalue()


def test_names_are_split_the_way_the_model_writes_them(processor):
    text, words, seconds = processor.recognize(wav(tone(1)), names=["Carcas del", "carcas"], words=True)
    assert text == "Son 1.0 segundos." and seconds == 1
    assert [(w["word"], w["start"]) for w in words] == [("Son", 0.1), ("segundos.", 0.5)]
    assert 0.9 < words[0]["probability"] < 0.91 and words[1]["end"] == pytest.approx(0.8)
    # A name with a letter the model does not know is left out, and its other form still counts.
    assert processor.double.names[-1] == "\u2581car cas \u2581del/\u2581car cas"


def test_silence_is_not_sent_to_the_model(processor):
    assert processor.recognize(wav(np.zeros(RATE, "<i2"))) == ("", None, 1)
    assert processor.double.lengths == []


def test_the_model_rests_after_a_while_and_comes_back(folder):
    loads = []
    engine = ProcessorSpeech(folder, threads=1, keep_s=0.05, loader=lambda *_: loads.append(1) or Recogniser())
    engine.warm()
    assert engine.health()["state"] == "ready"
    engine._timer.join(2)
    assert engine.health()["state"] == "cold"
    engine.warm()
    assert len(loads) == 2
    engine.close()


def test_without_the_files_it_says_so(tmp_path):
    engine = ProcessorSpeech(tmp_path)
    assert engine.health()["state"] == "not_installed"
    with pytest.raises(ProcessorUnavailable, match="processor_not_installed"):
        engine.warm()


def test_language_by_its_commonest_words():
    assert language_of("Abre la carta y el contrato") == "es"
    assert language_of("Open the letter and what is in it") == "en"
    assert language_of("open the letter", "es") == "es"


def test_a_short_phrase_uses_the_processor_when_there_is_no_card(client, processor):
    body = {"audio": {"mime_type": "audio/wav", "data_base64": base64.b64encode(wav(tone(2))).decode()},
            "vocabulary": ["carcas"], "word_timestamps": True}
    reply = client.post("/api/speech/transcribe", json=body).json()
    assert reply["text"] == "Son 2.0 segundos." and reply["engine"] == "parakeet" and reply["language"] == "es"
    assert reply["trace"]["route"] == "processor" and [w["word"] for w in reply["words"]] == ["Son", "segundos."]
    assert client.get("/api/health").json()["stt_processor"]["state"] == "ready"


def test_a_cold_card_does_not_keep_the_person_waiting(processor, tmp_path):
    from boltagon_hoard.contract import SpeechOptions
    from boltagon_hoard.transcription import SpeechTranscription

    waits = []

    class Cold:
        enabled, gpu = True, 1

        def health(self):
            return {"state": "loading"}

        def recognize(self, *_, timeout, **__):
            waits.append(timeout)
            raise ResidentUnavailable("resident_timeout")

    result = SpeechTranscription(Cold(), None, processor=processor).audio_bytes(wav(tone(1)), ".wav", SpeechOptions())
    assert result.engine == "parakeet" and result.trace.fallback_reason == "resident_timeout" and waits == [0.5]


def test_a_recording_comes_back_in_phrases_and_leaves_nothing_behind(client, tmp_path):
    sound = np.concatenate([tone(20), np.zeros(RATE, "<i2"), tone(20)])
    reply = client.post("/api/speech/file?wait_s=20&vocabulary=carcas,%20Nereida&words=1", content=wav(sound),
                        headers={"Content-Type": "audio/wav"}).json()
    assert reply["status"] == "done" and reply["engine"] == "parakeet" and reply["device"] == "cpu"
    assert len(reply["segments"]) == 2 and reply["segments"][1]["start_s"] > 20 and reply["segments"][0]["words"]
    assert reply["duration_s"] == pytest.approx(41)
    assert client.get("/api/speech/file/" + reply["job_id"]).json()["text"] == reply["text"]
    assert list((tmp_path / "data" / "speech-files").iterdir()) == []


def test_a_damaged_recording_says_what_is_wrong(client):
    reply = client.post("/api/speech/file?wait_s=20", content=b"nothing like a sound", headers={"Content-Type": "audio/webm"}).json()
    assert reply["status"] == "error" and "no contiene audio" in reply["error_es"]
    assert client.post("/api/speech/file", content=b"").status_code == 422


def test_a_turn_grows_while_the_person_talks(client, processor):
    turn = client.post("/api/speech/turns", json={"vocabulary": ["carcas"]}).json()["turn_id"]
    sound = tone(2.5)
    pieces = [sound[i:i + RATE // 2] for i in range(0, sound.size, RATE // 2)]

    def send(seq, final=False):
        data = base64.b64encode(pieces[seq].tobytes()).decode() if seq < len(pieces) else ""
        return client.post(f"/api/speech/turns/{turn}/audio", json={"seq": seq, "data_base64": data, "final": final}).json()

    assert send(0)["text"] == ""
    assert send(1)["text"] == "Son 1.0 segundos."
    assert send(1)["audio_ms"] == 1000        # the same piece again, after a lost answer
    send(3)                                    # and one out of order waits for the missing one
    assert send(2)["audio_ms"] == 2000
    last = send(4, final=True)
    assert last["final"] and last["text"] == "Son 2.5 segundos." and last["missing"] == 0
    assert send(4, final=True) == last
    assert client.delete(f"/api/speech/turns/{turn}").json() == {"cancelled": True}
    assert client.post(f"/api/speech/turns/{turn}/audio", json={"seq": 9}).status_code == 404


def test_a_long_turn_settles_its_beginning(client, processor):
    turn = client.post("/api/speech/turns", json={}).json()["turn_id"]
    sound = np.concatenate([tone(15), np.zeros(RATE, "<i2"), tone(14)])
    for seq, at in enumerate(range(0, sound.size, RATE * 5)):
        client.post(f"/api/speech/turns/{turn}/audio",
                    json={"seq": seq, "data_base64": base64.b64encode(sound[at:at + RATE * 5].tobytes()).decode()})
    last = client.post(f"/api/speech/turns/{turn}/audio", json={"seq": 6, "final": True}).json()
    assert last["text"].count("segundos") == 2 and last["audio_ms"] == 30_000
    assert max(processor.double.lengths) <= 24.1


def encode_adpcm(samples):
    value, index = int(samples[0]), 0
    out, codes = bytearray(value.to_bytes(2, "little", signed=True) + bytes((index, 0))), []
    for sample in samples:
        step, delta = _STEPS[index], int(sample) - value
        code, delta = (8, -delta) if delta < 0 else (0, delta)
        move = step >> 3
        for bit, part in ((4, step), (2, step >> 1), (1, step >> 2)):
            if delta >= part:
                code |= bit
                delta -= part
                move += part
        value = max(-32768, min(32767, value - move if code & 8 else value + move))
        index = max(0, min(88, index + _MOVES[code & 7]))
        codes.append(code)
    out += bytes(a | b << 4 for a, b in zip(codes[::2], codes[1::2]))
    return bytes(out)


def test_a_quarter_of_the_bytes_keeps_the_sound():
    sound = tone(0.5)
    packed = encode_adpcm(sound)
    back = adpcm_samples(packed)
    assert len(packed) == 4 + sound.size // 2 and back.size == sound.size
    assert np.abs(back[200:].astype(int) - sound[200:]).max() < 1200


def test_a_model_is_fetched_checked_and_resumed(tmp_path):
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:bz2") as out:
        for name, data in (("pack/encoder.onnx", b"weights" * 50), ("pack/other.txt", b"no")):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            out.addfile(entry, io.BytesIO(data))
    content = archive.getvalue()
    model = speech_models.SpeechModel("speak", {}, "", (speech_models.Download(
        "https://example.org/pack.tar.bz2", len(content), sha256(content).hexdigest(), ("encoder.onnx",)),))
    asked = []

    def open_url(request, timeout):
        start = int((request.get_header("Range") or "bytes=0-")[6:-1])
        asked.append(start)
        answer = io.BytesIO(content[start:])
        answer.status = 206 if start else 200
        return answer

    folder = speech_models.folder_of(model, tmp_path)
    folder.mkdir(parents=True)
    (folder / "pack.tar.bz2.part").write_bytes(content[:40])
    assert speech_models.fetch(model, tmp_path, open_url=open_url) == folder and asked == [40]
    assert [item.name for item in folder.iterdir()] == ["encoder.onnx"]
    broken = speech_models.SpeechModel("speak", {}, "", (speech_models.Download(
        "https://example.org/x.bin", 4, "0" * 64),))
    with pytest.raises(ValueError, match="damaged"):
        speech_models.fetch(broken, tmp_path / "b", open_url=lambda *_, **__: io.BytesIO(b"abcd"))


def test_the_page_and_the_agents_fetch_what_is_missing(client, tmp_path, monkeypatch):
    fetched = []

    def fetch(model, data_dir, *, on_progress):
        fetched.append(model.id)
        raise OSError("There is not enough free space for the speech model.")

    monkeypatch.setattr(speech_models, "fetch", fetch)
    token = (tmp_path / "data" / "mcp-token").read_text().strip()

    def tool(**arguments):
        return client.post("/api/agent/call", json={"name": "speech_models", "arguments": arguments}, headers={"Authorization": f"Bearer {token}"}).json()

    assert '"recognise"' in json.dumps(tool()) and fetched == []
    assert "missing" in json.dumps(tool()) and tool(install="everything").get("ok") is not True
    tool(install="speak")
    for _ in range(100):
        row = next(m for m in client.get("/api/speech/models").json()["models"] if m["id"] == "speak")
        if row["state"] == "error":
            break
        time.sleep(0.02)
    assert fetched == ["speak"] and row["error"].startswith("There is not enough")
    page = client.get("/probar").text
    assert 'id="speech-models"' in page
