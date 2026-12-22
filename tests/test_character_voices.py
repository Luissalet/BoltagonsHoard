"""The voice each character of a world speaks with, from their card at one moment of the story."""

import json
from pathlib import Path

from boltagon_hoard.character_voices import about, spoken, used
from tests.test_listening import app  # noqa: F401 - the same instance with the tone engine

NEREA = {
    "name": "Nerea Vidal", "sex": "f", "age": 34, "project": "faro", "at": {"id": "wr_3", "label": {"es": "Capítulo 3", "en": "Chapter 3"}, "order": 3},
    "personality": "Reservada y tranquila", "quotes": [{"text": "«Sí.»"}, {"text": "«El faro no se apaga mientras yo viva.»"}],
    "traits": {"voice": {"revision": "r-1", "values": {"Voz": "grave, arrastra las eses"}}, "look": {"revision": "r-2", "values": {"Ojos": "verdes"}},
               "temper": {"revision": "r-3", "values": {"Carácter": "reservada y tranquila"}}},
}
BRUNO = {"name": "Bruno", "sex": "m", "age": "71", "project": "faro", "personality": "Gruñón", "speech": "Voz rota de fumar"}
URI = "hoard://writer/character/{}"


def test_only_what_a_voice_is_made_of_is_read_from_the_card():
    assert used(NEREA) == {"voice": "grave, arrastra las eses", "age": "34", "temper": "reservada y tranquila"}
    assert about(NEREA)["gender"] == "female" and about(BRUNO)["gender"] == "male"
    assert "verdes" not in json.dumps(about(NEREA), ensure_ascii=False)
    assert spoken(NEREA) == "El faro no se apaga mientras yo viva."


def test_each_character_gets_a_fitting_voice_unlike_the_others(app):  # noqa: F811
    with app() as client:
        nerea = client.post("/api/character-voices", json={"character": NEREA, "source": URI.format(1) + "#at:wr_3"}).json()
        bruno = client.post("/api/character-voices", json={"character": BRUNO, "source": URI.format(2)}).json()
        assert nerea["gender"] == "female" and bruno["gender"] == "male" and nerea["voice"] != bruno["voice"]
        assert nerea["character"] == URI.format(1) and nerea["at"]["id"] == "wr_3" and nerea["lang"] == "es-ES"
        assert nerea["sample"] == "El faro no se apaga mientras yo viva."
        # Another moment of the same person keeps the voice they had while nothing that is heard has changed.
        later = client.post("/api/character-voices", json={"character": {**NEREA, "age": 35, "at": {"id": "wr_9"}}, "source": URI.format(1)}).json()
        assert later["voice"] == nerea["voice"] and later["id"] != nerea["id"] and later["reasons"]["kept"]
        hoarse = {**NEREA["traits"], "voice": {"revision": "r-9", "values": {"Voz": "ronca y rota"}}}
        broken = client.post("/api/character-voices", json={"character": {**NEREA, "traits": hoarse, "at": {"id": "wr_12"}}, "source": URI.format(1)}).json()
        assert "kept" not in broken["reasons"] and "rough" in broken["reasons"]["heard"]
        old = client.post("/api/character-voices", json={"character": {**NEREA, "age": 82, "at": {"id": "wr_20"}}, "source": URI.format(1)}).json()
        assert old["voice"] != nerea["voice"] and old["reasons"]["age"] == "elder"
        assert client.get("/api/character-voices", params={"character": URI.format(1)}).json()["total"] == 4
        other_world = client.post("/api/character-voices", json={"character": {**NEREA, "name": "Iria", "project": "otro"}, "source": URI.format(7)}).json()
        assert other_world["voice"] == nerea["voice"]
        assert client.post("/api/character-voices", json={"character": {"age": 3}}).status_code == 422


def test_a_voice_is_changed_heard_deleted_and_recovered(app):  # noqa: F811
    with app() as client:
        made = client.post("/api/character-voices", json={"character": NEREA, "source": URI.format(1)}).json()
        path = f"/api/character-voices/{made['id']}"
        sound = client.get(f"{path}/audio")
        assert sound.status_code == 200 and sound.headers["content-type"] == "audio/wav" and len(sound.content) > 1000
        changed = client.patch(path, json={"voice": "clara", "speed": 1.2, "delivery": "whisper", "sample": "Baja la voz."}).json()
        assert (changed["voice"], changed["speed"], changed["delivery"], changed["sample"], changed["revision"]) == ("clara", 1.2, "whisper", "Baja la voz.", 2)
        assert client.patch(path, json={"voice": "nadie"}).status_code == 422
        assert client.get(f"{path}/audio").content != sound.content
        assert client.delete(path).json()["deleted"] and client.get(path).status_code == 404
        assert client.post(f"{path}/restore").json()["voice"] == "clara"


def test_the_family_sees_the_voice_and_can_ask_for_one(app):  # noqa: F811
    accepts = json.loads(Path("faustus-plugin.json").read_text(encoding="utf-8"))["x-family"]["materials"]["accepts"]
    entry = next(item for item in accepts if item["type"] == ["character/json"])
    assert entry["reads"] == ["voice", "age", "temper"] and entry["tool"] == "voice_from_character"
    with app() as client:
        made = client.post("/api/character-voices", json={"character": NEREA, "source": URI.format(1)}).json()
        [thing] = client.get("/api/family/things", params={"kinds": "voice"}).json()["things"]
        assert (thing["kind"], thing["title"], thing["made_from"]) == ("voice", "Nerea Vidal", URI.format(1)) and "Capítulo 3" in thing["summary"]
        card = client.get("/api/family/material", params={"uri": made["uri"], "type": "voice/json"}).json()
        assert card["json"]["name"] == "Nerea Vidal" and "grave" in json.dumps(card, ensure_ascii=False)
        sound = client.get("/api/family/material", params={"uri": made["uri"], "type": "audio/wav"})
        assert sound.status_code == 200
        seen = client.get("/api/family/things/preview", params={"uri": made["uri"]}).json()["blocks"]
        assert [block["as"] for block in seen] == ["audio", "text"]
