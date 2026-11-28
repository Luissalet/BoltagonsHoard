"""Check Spanish edit proposals and their final drafts at the wire boundary."""

from base64 import b64encode
import json
from pathlib import Path
from random import Random
from unicodedata import normalize

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
import pytest

from boltagon_hoard import VERSION
from boltagon_hoard.contract import Edit
from boltagon_hoard.main import create_app
from boltagon_hoard.rules import edits

from conftest import BASE_URL


FIXTURES = Path(__file__).with_name("fixtures")
BANK = [
    case
    for name in ("edit_commands_es.json", "edit_commands_reviews_es.json")
    for case in json.loads((FIXTURES / name).read_text(encoding="utf-8"))
]
DOCS = Path(__file__).resolve().parents[1] / "docs"


@pytest.fixture(scope="module")
def response_schema():
    return Draft202012Validator(json.loads((DOCS / "dictation-v0.schema.json").read_text(encoding="utf-8")))


@pytest.fixture(autouse=True)
def enable_deletion_for_historical_and_opt_in_cases(monkeypatch):
    monkeypatch.setenv("BOLTAGON_DELETE_SENTENCE", "1")
    monkeypatch.delenv("BOLTAGON_AUTO_DELETE_SENTENCE", raising=False)


@pytest.mark.parametrize("case", BANK, ids=lambda case: case["id"])
def test_spanish_edit_bank(client, response_schema, case):
    request = {key: value for key, value in case.items() if key not in {"id", "expected"}}
    response = client.post("/api/dictation/understand", json={"version": VERSION, **request})
    assert response.status_code == 200, response.text
    result = response.json()
    response_schema.validate(result)
    assert result["raw_transcript"] == case["text"]
    assert result["fields"] == {}
    assert result["ambiguous"] == []
    assert result["changed"] == []
    assert result["is_final"] is True
    expected = case["expected"]
    for key in ("text_clean", "edits", "warnings"):
        assert result[key] == expected[key]
    if "draft" in expected:
        draft = request["context"]["draft"]
        for edit in reversed(result["edits"]):
            draft = draft[:edit["start"]] + edit["text"] + draft[edit["end"]:]
        assert draft == expected["draft"]


def test_history_request_matches_the_published_schema(client):
    request = {
        "version": VERSION,
        "text": "Deshaz",
        "context": {
            "draft": "☔ Dos.",
            "edit_mode": "command",
            "edit_history": {"before": "☔ Uno.", "after": "☔ Dos.", "command": "Cambia Uno por Dos"},
            "consumer_metadata": {"document": "example"},
        },
        "is_final": False,
    }
    schema = json.loads((DOCS / "dictation-v0.request.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(request)
    result = client.post("/api/dictation/understand", json=request).json()
    assert result["is_final"] is False
    assert result["edits"] == [{"op": "replace", "start": 2, "end": 5, "text": "Uno"}]


def test_session_returns_proposal_without_changing_caller_draft(client):
    context = {"draft": "Primera. Segunda."}
    opened = client.post("/api/dictation/sessions", json={"version": VERSION, "context": context}).json()
    turn = f"/api/dictation/sessions/{opened['session_id']}/turn"
    request = {"version": VERSION, "text": "Borra la última frase"}
    preview = client.post(turn, json={**request, "revision": 0, "is_final": False}).json()
    assert preview["revision"] == 0
    assert preview["result"]["is_final"] is False
    accepted = client.post(turn, json={**request, "revision": 0}).json()
    assert accepted["revision"] == 1
    assert accepted["result"]["edits"] == preview["result"]["edits"]
    assert accepted["result"]["edits"] == [{"op": "replace", "start": 8, "end": 17, "text": ""}]

    # The client confirms the change and supplies the next draft and its history.
    undone = client.post(turn, json={
        "version": VERSION,
        "text": "Deshaz",
        "revision": 1,
        "context": {"draft": "Primera.", "edit_history": {"before": context["draft"], "after": "Primera."}},
    }).json()
    assert undone["revision"] == 2
    assert undone["result"]["edits"] == [{"op": "replace", "start": 8, "end": 8, "text": " Segunda."}]


def test_audio_uses_the_same_edit_rules_after_transcription(tmp_path):
    utterance = "Cambia «lunes» por «martes»"
    audio = b"synthetic audio"

    def transcribe(path, **_):
        assert Path(path).read_bytes() == audio
        return {"ok": True, "text": utterance}

    with TestClient(create_app(data_dir=tmp_path, transcriber=transcribe), base_url=BASE_URL) as audio_client:
        response = audio_client.post("/api/dictation/understand", json={
            "version": VERSION,
            "audio": {"mime_type": "audio/webm", "data_base64": b64encode(audio).decode("ascii")},
            "context": {"draft": "Se entrega el lunes.", "edit_mode": "command"},
        })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["raw_transcript"] == utterance
    assert result["text_clean"] == ""
    assert result["edits"] == [{"op": "replace", "start": 14, "end": 19, "text": "martes"}]
    assert result["timings_ms"]["transcription"] >= 0


def test_auto_preserves_dictation_when_the_literal_target_is_absent(client):
    rng = Random(396304)
    for index in range(128):
        token = f"café{index}_{rng.randrange(1_000_000)}"
        heard = normalize("NFD", token) if rng.randrange(2) else token
        draft = rng.choice((
            "Hay otras palabras en el borrador.",
            f"Solo consta el identificador pre{token}post.",
            f"Solo consta la forma {token.upper()}s.",
        ))
        utterance = rng.choice((
            f"Cambia «{heard}» por «té».",
            f"Cambia la palabra {heard} por «té».",
            f"Cambia la palabra «{heard}» por martes.",
            f"Pon en mayúsculas «{heard}».",
        ))
        response = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": utterance, "context": {"draft": draft, "edit_mode": "auto"},
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["raw_transcript"] == utterance
        assert result["text_clean"] == normalize("NFC", utterance)
        assert result["edits"] == []
        assert result["warnings"] == []


@pytest.mark.parametrize(("text", "uppercase"), [
    ("Borra la última frase", False),
    ("Pon la última frase en mayúsculas", True),
])
def test_dotted_identifiers_never_start_the_last_sentence(client, text, uppercase):
    rng = Random(396306)
    letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZáéíóúÁÉÍÓÚñÑ"
    final_sentence = "Confirma el aviso."
    for _ in range(128):
        components = [
            rng.choice(letters) + "".join(rng.choices(letters + "0123456789", k=rng.randrange(6)))
            for _ in range(rng.randint(2, 5))
        ]
        identifier = normalize(rng.choice(("NFC", "NFD")), ".".join(components))
        draft = f"Inicio. Usa {identifier} antes de cerrar."
        mode = rng.choice(("auto", "command"))

        response = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": text, "context": {"draft": draft, "edit_mode": mode},
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["edits"] == [], identifier
        assert result["warnings"] == ["edit_target_ambiguous"], identifier

        complete = f"{draft} {final_sentence}"
        response = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": text, "context": {"draft": complete, "edit_mode": mode},
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["warnings"] == [], identifier
        assert result["edits"] == [{
            "op": "replace", "start": len(draft) + int(uppercase), "end": len(complete),
            "text": final_sentence.upper() if uppercase else "",
        }], identifier


def test_deleting_last_sentence_keeps_a_nonempty_prefix_of_multiple_sentences(client):
    rng = Random(396307)
    prefixes = (
        ("La carta está lista.", True),
        ("¿Está lista la copia?", True),
        ("Lee «paso uno. paso dos» en voz alta.", True),
        ("Revisa (paso uno. paso dos) antes de salir.", True),
        ("Firma J. R.", False),
        ("Copias enviadas al U.K.", False),
        ("Viajaron a EE.UU.", False),
        ("Dijo «Ya está listo.", False),
        ("Dejó (dos avisos.", False),
        ("Terminó el café...", False),
        ("Terminó el café…", False),
    )
    for index in range(128):
        prefix, certain = prefixes[index % len(prefixes)]
        if rng.randrange(2):
            prefix = f"Acta {index}. {prefix}"
        prefix = normalize(rng.choice(("NFC", "NFD")), prefix)
        separator = rng.choice((" ", "\u202f", "\t", "\r\n"))
        draft = prefix + separator + rng.choice(("Recibido el justificante.", "It rained all night."))
        response = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": "Borra la última frase",
            "context": {"draft": draft, "edit_mode": rng.choice(("auto", "command"))},
        })
        assert response.status_code == 200, response.text
        result = response.json()
        updated = draft
        for edit in reversed(result["edits"]):
            updated = updated[:edit["start"]] + edit["text"] + updated[edit["end"]:]
        assert updated and draft.startswith(updated), draft
        assert updated == (prefix if certain else draft), draft
        assert result["warnings"] == ([] if certain else ["edit_target_ambiguous"]), draft


@pytest.mark.parametrize("mode", ("auto", "command"))
def test_deletion_protects_titles_and_generated_paragraph_separators(client, mode):
    rng = Random(396308)
    titles = ("Dr.", "Dra.", "Prof.", "Sra.", "Sr.", "Ing.", "Lic.")
    breaks = ("\u2028", "\u2029", "\n", "\r\n", "\r")
    for index in range(70):
        title = titles[index % len(titles)]
        pause = breaks[index % len(breaks)]
        reply = rng.choice(("Gracias.", "Mañana.", "Thanks.", "Prosigamos.", "Adelante."))
        head = normalize(rng.choice(("NFC", "NFD")), f"Remití el acta {index} al {title}")
        plain = f"Acta {index}"
        for prefix, separator, last, certain in (
            (head, " ", reply, False),
            (plain, pause, reply, False),
            (plain + ".", pause, reply, True),
        ):
            draft = prefix + separator + last
            response = client.post("/api/dictation/understand", json={
                "version": VERSION, "text": "Borra la última frase",
                "context": {"draft": draft, "edit_mode": mode},
            })
            assert response.status_code == 200, response.text
            result = response.json()
            updated = draft
            for edit in reversed(result["edits"]):
                updated = updated[:edit["start"]] + edit["text"] + updated[edit["end"]:]
            assert updated and draft.startswith(updated), draft
            assert updated == (prefix if certain else draft), draft
            assert result["warnings"] == ([] if certain else ["edit_target_ambiguous"]), draft


@pytest.mark.parametrize("draft", (
    "Primera. Segunda.", "Acta breve\u2029Últimas observaciones.",
    "Lo comenté al Dr. Prosigamos.", "Se lo conté al Dr. Gracias.",
))
def test_deletion_postcondition_rejects_a_whole_draft_from_the_selector(monkeypatch, draft):
    monkeypatch.setattr(edits, "_last_sentence", lambda view: (0, 0, len(view)))
    context = {"draft": draft, "edit_mode": "command"}
    assert edits.propose("Borra la última frase", context) == (None, "edit_target_ambiguous")


@pytest.mark.parametrize("bad_edit", (
    Edit(op="replace", start=1, end=4, text=""),
    Edit(op="replace", start=8, end=17, text="otra frase"),
))
def test_deletion_postcondition_rejects_a_patch_that_does_not_remove_a_suffix(monkeypatch, bad_edit):
    monkeypatch.setattr(edits, "_change_in_view", lambda *args: (bad_edit, None))
    context = {"draft": "Primera. Segunda.", "edit_mode": "auto"}
    assert edits.propose("Borra la última frase", context) == (None, "edit_target_ambiguous")


def test_deletion_postcondition_rejects_an_invalid_selector_offset(monkeypatch):
    monkeypatch.setattr(edits, "_last_sentence", lambda view: (-1, 0, len(view)))
    context = {"draft": "Primera. Segunda.", "edit_mode": "command"}
    assert edits.propose("Borra la última frase", context) == (None, "edit_target_ambiguous")


def test_config_can_require_command_mode_for_direct_and_repeated_sentence_deletion(client, monkeypatch):
    monkeypatch.setenv("BOLTAGON_AUTO_DELETE_SENTENCE", "0")
    delete = "Borra la última frase"
    before, after = "Inicio. Una. Dos.", "Inicio. Una."
    history = {"before": before, "after": after, "command": delete}
    for text, context, expected_end in (
        (delete, {"draft": "Primera. Segunda."}, 17),
        ("Repite lo anterior", {"draft": after, "edit_history": history}, len(after)),
    ):
        automatic = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": text, "context": context,
        }).json()
        assert automatic["text_clean"] == text
        assert automatic["edits"] == automatic["warnings"] == []

        explicit = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": text, "context": {**context, "edit_mode": "command"},
        }).json()
        assert explicit["text_clean"] == ""
        assert explicit["edits"] == [{"op": "replace", "start": 8 if text == delete else 7,
                                     "end": expected_end, "text": ""}]
        assert explicit["warnings"] == []


@pytest.mark.parametrize("global_flag", (None, "0"))
@pytest.mark.parametrize("mode", (None, "auto", "command"))
@pytest.mark.parametrize("auto_flag", (None, "0", "1"))
def test_global_disable_blocks_direct_deletion_and_replay(client, monkeypatch, global_flag, mode, auto_flag):
    for key, value in (("BOLTAGON_DELETE_SENTENCE", global_flag), ("BOLTAGON_AUTO_DELETE_SENTENCE", auto_flag)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)

    def reject_selection(*args):
        pytest.fail("A disabled sentence deletion reached the selector")

    monkeypatch.setattr(edits, "_last_sentence", reject_selection)
    delete = "Borra la última frase"
    before, after = "Marco. Cabecera. Fin.", "Marco. Cabecera."
    history = {"before": before, "after": after, "command": delete}
    for text, context in (
        (delete, {"draft": before}),
        (delete, {"draft": "Una sola frase."}),
        (delete, {}),
        ("Repite lo anterior", {"draft": after, "edit_history": history}),
    ):
        if mode is not None:
            context["edit_mode"] = mode
        response = client.post("/api/dictation/understand", json={
            "version": VERSION, "text": text, "context": context,
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["raw_transcript"] == text
        assert result["text_clean"] == ""
        assert result["edits"] == []
        assert result["warnings"] == ["edit_sentence_delete_disabled"]


@pytest.mark.parametrize("mode", ("auto", "command"))
@pytest.mark.parametrize(("text", "draft", "history", "expected"), (
    ("Pon la última frase en mayúsculas", "Primera. Segunda.", None, "Primera. SEGUNDA."),
    ("Cambia lunes por martes", "Se lee el lunes.", None, "Se lee el martes."),
    ("Deshaz", "Marco. Fin.", {"before": "Marco.", "after": "Marco. Fin."}, "Marco."),
    ("Repite lo anterior", "Marco. Fin.", {"before": "Marco.", "after": "Marco. Fin."}, "Marco. Fin. Fin."),
))
def test_default_keeps_other_orders_enabled(client, monkeypatch, mode, text, draft, history, expected):
    monkeypatch.delenv("BOLTAGON_DELETE_SENTENCE", raising=False)
    context = {"draft": draft, "edit_mode": mode}
    if history is not None:
        context["edit_history"] = history
    response = client.post("/api/dictation/understand", json={"version": VERSION, "text": text, "context": context})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["text_clean"] == ""
    assert result["warnings"] == []
    assert result["edits"]
    for edit in reversed(result["edits"]):
        draft = draft[:edit["start"]] + edit["text"] + draft[edit["end"]:]
    assert draft == expected
