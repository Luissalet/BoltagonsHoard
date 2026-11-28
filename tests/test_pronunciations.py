"""Exercise the personal dictionary through the public speech and voice contracts."""

import base64
import io
import json
import wave

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import VERSION
from boltagon_hoard.main import create_app
from boltagon_hoard.rules.speech import normalize_for_speech, prepare_for_synthesis
from boltagon_hoard.voice import ResidentVoice, split_text
from boltagon_hoard.voice_engine import ToneVoiceEngine

PORT = 59647
ORIGIN = f"http://127.0.0.1:{PORT}"
STORE = "/api/speech/pronunciations"
AUDIO = {"data_base64": "dGVzdA==", "mime_type": "audio/wav"}


def opened(data_dir, **kwargs):
    return TestClient(create_app(PORT, data_dir=data_dir, **kwargs), base_url=ORIGIN)


def set_words(client, person, entries, revision=None):
    return client.post(STORE + "/replace", json={
        "person_id": person, "expected_revision": revision,
        "entries": [{"written": written, "spoken": spoken} for written, spoken in entries],
    })


def agent(client, folder, name, arguments):
    headers = {"Authorization": "Bearer " + (folder / "mcp-token").read_text().strip()}
    return client.post("/api/agent/call", headers=headers, json={
        "name": name, "arguments": arguments, "reason": "Verify the pronunciation dictionary",
    })


def test_dictionary_isolated_persistent_and_reversible(tmp_path):
    with opened(tmp_path) as client:
        first = set_words(client, "persona-a", [("Marta", "márta")]).json()
        second = set_words(client, "persona-a", [("Marta", "mar ta")], first["revision"]).json()
        assert set_words(client, "persona-a", [("Marta", "márta")], first["revision"]).status_code == 409
        assert set_words(client, "persona-b", [("MARTA", "mar tah")]).status_code == 200
        assert set_words(client, "persona-a", [("Marta", "uno"), ("MARTA", "dos")], second["revision"]).status_code == 422
        assert set_words(client, "../outside", [("Marta", "uno")]).status_code == 422
    with opened(tmp_path) as client:
        reply = agent(client, tmp_path, "pronunciation_read", {"person_id": "persona-a"}).json()
        assert reply["entries"] == [{"written": "Marta", "spoken": "mar ta"}]
        undo = second["undo"]
        restored = agent(client, tmp_path, undo["tool"], undo["arguments"]).json()
        assert restored["entries"] == first["entries"] and restored["revision"] != first["revision"]
        assert agent(client, tmp_path, undo["tool"], undo["arguments"]).status_code == 409
        assert set_words(client, "persona-a", [("Marta", "márta")], restored["revision"]).json()["changed"] is False
        other = client.post(STORE + "/read", json={"person_id": "persona-b"}).json()
        assert other["entries"] == [{"written": "MARTA", "spoken": "mar tah"}]


def test_longest_literal_and_inline_override_leave_numbers_and_urls_to_their_rules():
    text = "MARTA Ruiz y Marta. [[Marta|mar tah]][[pause:0350ms]]Son 12 €."
    terms = {"Marta": "márta", "Marta Ruiz": "márta ruiz"}
    expected = "márta ruiz y márta. mar tah[[pause:350ms]]Son doce euros."
    assert normalize_for_speech(text, dictionary=terms) == expected
    assert prepare_for_synthesis(text, dictionary=terms) == expected
    text = "marta@example.test https://ejemplo.test/Marta [Marta] Martas"
    assert normalize_for_speech(text, dictionary=terms) == (
        "marta@example.test https://ejemplo.test/Marta [márta] Martas"
    )
    assert normalize_for_speech("Beyonce\u0301, Beyoncé", dictionary={"Beyoncé": "be yon sé"}) == "be yon sé, be yon sé"



@pytest.mark.parametrize("apostrophe", ["'", "’"])
def test_person_entry_does_not_replace_part_of_an_apostrophized_name(tmp_path, apostrophe):
    name = f"O{apostrophe}Neil"
    with opened(tmp_path) as client:
        args = {"person_id": "person", "expected_revision": None, "entries": [
            {"written": "Neil", "spoken": "nil"},
        ]}
        assert agent(client, tmp_path, "pronunciation_replace", args).status_code == 200
        response = agent(client, tmp_path, "speech_normalize", {
            "language": "en", "person_id": "person", "text": f"Neil, {name}, Neil{apostrophe}s, 'Neil'.",
        })
        assert response.json()["text"] == f"nil, {name}, Neil{apostrophe}s, 'nil'."

        # The same spelling can be pronounced when the whole name is in the dictionary.
        assert normalize_for_speech(name, language="en", dictionary={name: "oh neel"}) == "oh neel"


def test_person_entry_matches_decomposed_names_but_preserves_literal_url(tmp_path):
    decomposed = "Cafe\u0301"
    url = f"https://example.test/{decomposed}/Neil"
    sent = f"Neil {url} {decomposed} [[pause:350ms]] {decomposed}"
    with opened(tmp_path) as client:
        args = {"person_id": "person", "expected_revision": None, "entries": [
            {"written": "Neil", "spoken": "nil"}, {"written": "Café", "spoken": "ka fay"},
        ]}
        assert agent(client, tmp_path, "pronunciation_replace", args).status_code == 200
        response = agent(client, tmp_path, "speech_normalize", {
            "language": "en", "person_id": "person", "text": sent,
        })
        assert response.status_code == 200
        assert response.json()["text"] == f"nil {url} ka fay [[pause:350ms]] ka fay"
        assert prepare_for_synthesis(sent, language="en", dictionary={"Neil": "nil", "Café": "ka fay"}) == (
            f"nil {url} ka fay [[pause:350ms]] ka fay"
        )


@pytest.mark.parametrize("text", ["[[pause:0ms]]", "[[pause:5001ms]]", "[[pause:2s]]",
                                  "[[cena|42]]", "[[pause:5000ms]] " * 25])
def test_invalid_markup_returns_a_bilingual_422(tmp_path, text):
    with opened(tmp_path) as client:
        response = agent(client, tmp_path, "speech_normalize", {"text": text})
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_speech_markup"


def test_person_words_bias_resident_and_family_without_rewriting_result(tmp_path):
    seen = []

    class Resident:
        enabled = True
        gpu = None

        def recognize(self, _audio, **options):
            seen.append(options)
            return "Sena", "es", 0.5

        def close(self):
            pass

    with opened(tmp_path, resident_stt=Resident()) as client:
        assert set_words(client, "mesa", [("cena", "cena"), ("ONU", "o ene u")]).status_code == 200
        request = {"audio": AUDIO, "initial_prompt": "Transferencia", "vocabulary": ["Javier"]}
        with_words = client.post("/api/speech/transcribe", json={**request, "person_id": "mesa"}).json()
        assert with_words["text"] == "Sena"
        assert seen[-1]["hotwords"] == "cena, ONU, Javier, Transferencia"
        assert seen[-1]["prompt"] == "Transferencia, cena, ONU"
        client.post("/api/speech/transcribe", json={**request, "person_id": "otra"})
        assert seen[-1]["hotwords"] == "Javier, Transferencia"
        client.post("/api/dictation/understand", json={"version": VERSION, "audio": AUDIO, "person_id": "mesa"})
        assert seen[-1]["hotwords"] == "cena, ONU"
        session = client.post("/api/dictation/sessions", json={"person_id": "mesa"}).json()
        response = client.post(f"/api/dictation/sessions/{session['session_id']}/turn",
                               json={"version": VERSION, "audio": AUDIO, "revision": session["revision"]})
        assert response.status_code == 200 and seen[-1]["hotwords"] == "cena, ONU"

    def family(_path, **options):
        seen.append(options)
        return {"ok": True, "text": "Sena"}

    with opened(tmp_path, transcriber=family) as client:
        response = client.post("/api/speech/transcribe", json={**request, "person_id": "mesa"})
        assert response.json()["text"] == "Sena"
        assert seen[-1]["initial_prompt"] == "Transferencia, cena, ONU"


def test_pause_in_wav_and_stream_and_cache(tmp_path):
    spoken = []

    class FixedTone(ToneVoiceEngine):
        def synthesize(self, text, settings, stop):
            spoken.append(text)
            return b"\xe8\x03" * 160

    voice = ResidentVoice(tmp_path / "cache", factory=FixedTone, engine_id=FixedTone.engine_id)
    text = "[[pause:10ms]] ONU [[pause:350ms]][[pause:1ms]] [[ONU|o ene u]][[pause:20ms]]"
    with opened(tmp_path, resident_voice=voice) as client:
        assert set_words(client, "mesa", [("ONU", "ónu")]).status_code == 200
        body = {"text": text, "person_id": "mesa", "speed": 2.0, "wait": True}
        for cached in (False, True):
            response = client.post("/api/voice/speak", json=body)
            assert response.status_code == 200, response.text
            job = response.json()
            assert job["cached"] is cached
            with wave.open(io.BytesIO(client.get(job["audio_url"]).content)) as wav:
                assert wav.getframerate() == 8000
                pcm = wav.readframes(wav.getnframes())
            voice_data = b"\xe8\x03" * 160
            assert pcm == bytes(160) + voice_data + bytes(5616) + voice_data + bytes(320)
            stream = [json.loads(line) for line in client.get(job["stream_url"]).iter_lines()]
            packets = [row for row in stream if row["type"] == "audio"]
            assert b"".join(base64.b64decode(row["data_base64"]) for row in packets) == pcm
            offset = 0
            for packet in packets:
                assert packet["offset_frames"] == offset
                offset += packet["frames"]
            assert stream[-1]["state"] == "succeeded"
        silent = client.post("/api/voice/speak", json={"text": "[[pause:25ms]]", "wait": True})
        assert silent.json()["state"] == "succeeded"
    assert spoken == ["ónu", "o ene u"]


def test_chunk_accounting_with_punctuation_and_adjacent_pauses():
    text = "  Una frase. [[pause:42ms]] [[pause:2ms]]Otra frase sin marca."
    chunks = split_text(text, 10)
    assert sum(consumed for _, consumed in chunks) == len(text)
    assert [value for value, _ in chunks if isinstance(value, int)] == [42, 2]
