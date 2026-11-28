"""Exercise the Spanish phrase bank through its API and rules entry points."""

import base64
import json
from pathlib import Path

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
import pytest

from boltagon_hoard.main import create_app
from boltagon_hoard.rules import understand
from boltagon_hoard.rules.benchmark import compare, evaluate, open_session
from boltagon_hoard.rules import phrases


@pytest.fixture(scope="module")
def app_data(tmp_path_factory):
    return tmp_path_factory.mktemp("dictation")


@pytest.fixture(scope="module")
def client(app_data):
    def unexpected_audio(*args, **kwargs):
        raise AssertionError("The text benchmark must never start a transcription provider")

    port = 59424
    with pytest.MonkeyPatch.context() as env:
        env.setenv("HOARD_EVENTS", "0")
        env.delenv("BOLTAGON_TOKEN_FILE", raising=False)
        env.delenv("CYRANO_TOKEN_FILE", raising=False)
        env.setenv("HOARD_SKILLS", "0")
        env.setenv("HOARD_HUB_URL", "http://127.0.0.1:1")
        app = create_app(port=port, data_dir=app_data, transcriber=unexpected_audio)
        with TestClient(app, base_url=f"http://127.0.0.1:{port}") as test_client:
            yield test_client


@pytest.fixture(scope="module")
def response_schema():
    path = Path(__file__).resolve().parents[1] / "docs" / "dictation-v0.schema.json"
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize("case", phrases.CASES, ids=[row["case"] for row in phrases.CASES])
def test_phrase_through_http(client, response_schema, case):
    response = client.post("/api/dictation/understand", json=case["request"])
    assert response.status_code == 200, response.text
    result = response.json()
    response_schema.validate(result)
    assert result["raw_transcript"] == case["request"]["text"]
    assert result["is_final"] is True
    assert result["timings_ms"]["transcription"] is None
    assert isinstance(result["warnings"], list)
    if warning := case["expected"].get("warning"):
        assert warning in result["warnings"]
    score = compare(case, result)
    assert score["exact"], score


@pytest.mark.parametrize("case", [row for row in phrases.CASES if row["expected"].get("warning")],
                         ids=lambda row: row["case"])
def test_internal_rule_diagnostics(case):
    request = case["request"]
    result = understand(
        request["text"], language=request["language"], vocabulary=request.get("vocabulary"),
        schema=request.get("schema"), context=request.get("context"),
    )
    assert case["expected"]["warning"] in result["warnings"]


def test_benchmark_scores_final_transfer_state(client):
    def post(request):
        response = client.post("/api/dictation/understand", json=request)
        response.raise_for_status()
        return response.json()

    turn = open_session(client, vars(phrases))
    assert turn is not None
    report = evaluate(post, vars(phrases), session_turn=turn)
    assert report["state"]["source"] == "session_api"
    assert report["state"]["final_exact"]
    assert report["state"]["exact"] == report["state"]["total"]
    assert report["extra_word_deletions"] == report["invented_words"] == 0
    assert report["rules_ms_p95"] >= report["rules_ms_p50"]


@pytest.mark.parametrize("case_name", [
    "ambiguous_first_name", "veto_named_twice", "veto_uncertain_replacement", "transfer_with_ascii_pause",
])
def test_native_text_tool_supplies_validated_candidates(client, app_data, case_name):
    case = next(row for row in phrases.CASES if row["case"] == case_name)
    token = (app_data / "mcp-token").read_text(encoding="utf-8-sig").strip()
    catalog = client.get("/api/agent/tools")
    assert catalog.status_code == 200
    assert "dictation_understand" in {item["name"] for item in catalog.json()["tools"]}
    response = client.post(
        "/api/agent/call", headers={"Authorization": f"Bearer {token}"},
        json={"name": "dictation_understand", "arguments": case["request"]},
    )
    assert response.status_code == 200, response.text
    assert compare(case, response.json())["exact"]


def test_audio_contract_uses_same_rules_with_transcription_double(monkeypatch, tmp_path):
    case = next(row for row in phrases.CASES if row["case"] == "full_bank_turn")
    payload = b"transcription-double"
    received = {}

    def transcribe(path, **options):
        received.update(path=Path(path), **options)
        assert received["path"].read_bytes() == payload
        return {"ok": True, "text": case["request"]["text"]}

    monkeypatch.setenv("HOARD_EVENTS", "0")
    monkeypatch.setenv("HOARD_SKILLS", "0")
    monkeypatch.setenv("HOARD_HUB_URL", "http://127.0.0.1:1")
    app = create_app(port=59424, data_dir=tmp_path, transcriber=transcribe)
    request = {key: value for key, value in case["request"].items() if key != "text"}
    request["audio"] = {"mime_type": "audio/webm", "data_base64": base64.b64encode(payload).decode()}
    with TestClient(app, base_url="http://127.0.0.1:59424") as test_client:
        response = test_client.post("/api/dictation/understand", json=request)
    assert response.status_code == 200, response.text
    assert compare(case, response.json())["exact"]
    assert response.json()["timings_ms"]["transcription"] >= 0
    assert received["language"] == "es"
    assert "María Ortega Ruiz" in received["initial_prompt"]
    assert received["local_fallback"] is False
    assert not received["path"].exists()


def test_ambiguous_correction_removes_old_spoken_recipient(client):
    turn = open_session(client, vars(phrases))
    assert turn is not None
    initial = turn("a Marta", "destination")
    assert initial["fields"]["destination_contact_id"]["value"] == "marta"
    result = turn("a María", "destination")
    assert "destination_contact_id" not in result["fields"]
    assert result["changed"] == ["destination_contact_id"]
    assert result["ambiguous"] == [
        {"field": "destination_contact_id", "candidates": ["maria-ortega", "maria-lozano"]},
    ]
    resolved = turn("a María Lozano Pérez", "destination")
    assert resolved["fields"]["destination_contact_id"]["value"] == "maria-lozano"
    assert resolved["ambiguous"] == []


@pytest.mark.parametrize("manual", [False, True])
def test_recipient_retraction_requires_confirmation_through_resolution(client, manual):
    contact, amount = "destination_contact_id", "amount_cents"
    opened = client.post("/api/dictation/sessions", json={
        "schema": phrases.BANK, "context": {"contacts": phrases.CONTACTS, "accounts": phrases.ACCOUNTS},
    }).json()
    url = "/api/dictation/sessions/" + opened["session_id"]

    def turn(text, **options):
        response = client.post(url + "/turn", json={"version": phrases.VERSION, "text": text, **options})
        response.raise_for_status()
        return response.json()

    initial = turn("25 euros a Marta")
    assert initial["result"]["fields"][contact]["value"] == "marta"
    if manual:
        initial = client.patch(url + "/fields", json={"fields": {contact: "marta"}}).json()
        assert initial["result"]["fields"][contact]["quote"] is None
    revision = initial["revision"]

    preview = turn("a ese no", is_final=False, revision=revision)
    assert preview["revision"] == revision
    assert preview["result"]["changed"] == [contact]
    assert client.get(url).json()["result"]["fields"][contact]["value"] == "marta"

    veto = turn("no es para él", revision=revision)
    result = veto["result"]
    assert set(result["fields"]) == {amount}
    assert result["fields"][amount]["value"] == 2500
    assert result["changed"] == [contact]
    assert result["ambiguous"] == [{"field": contact, "candidates": []}]
    assert "confirmation_required" in result["warnings"]

    restored = client.post(url + "/undo", json={"undo_token": veto["undo_token"]}).json()
    assert restored["result"]["fields"][contact]["value"] == "marta"
    assert "confirmation_required" not in restored["result"]["warnings"]

    turn("a Marta Ríos, no, a", revision=restored["revision"])
    accepted = (client.patch(url + "/fields", json={"fields": {contact: "lucia"}}).json() if manual
                else turn("a Lucía"))
    assert accepted["result"]["fields"][contact]["value"] == "lucia"
    assert accepted["result"]["fields"][contact]["quote"] == (None if manual else "Lucía")
    assert accepted["result"]["ambiguous"] == []
    assert "confirmation_required" in accepted["result"]["warnings"]


def test_explicit_rejection_can_replace_a_typed_recipient(client):
    opened = client.post("/api/dictation/sessions", json={
        "schema": phrases.BANK, "context": {"contacts": phrases.CONTACTS},
    }).json()
    url = "/api/dictation/sessions/" + opened["session_id"]
    contact = "destination_contact_id"
    assert client.patch(url + "/fields", json={"fields": {contact: "marta"}}).status_code == 200

    response = client.post(url + "/turn", json={
        "version": phrases.VERSION, "text": "a Marta, no, a Lucía",
    })
    response.raise_for_status()
    result = response.json()["result"]
    assert result["fields"][contact]["value"] == "lucia"
    assert result["fields"][contact]["quote"] == "Lucía"
    assert result["changed"] == [contact]
    assert "confirmation_required" in result["warnings"]


@pytest.fixture
def agent_tool(client, app_data):
    token = (app_data / "mcp-token").read_text(encoding="utf-8-sig").strip()

    def call(name, **arguments):
        response = client.post(
            "/api/agent/call", headers={"Authorization": f"Bearer {token}"},
            json={"name": name, "arguments": arguments},
        )
        response.raise_for_status()
        return response.json()

    return call


@pytest.fixture
def session_tool(agent_tool):
    def call(action, **arguments):
        return agent_tool("dictation_session_" + action, **arguments)

    return call


_CONTACT = "destination_contact_id"
_SOURCE = "source_account_id"
_AMOUNT = "amount_cents"


@pytest.mark.parametrize("utterance,previous,field,replacement,manual", [
    pytest.param("A Lucía, no.", "lucia", _CONTACT, None, False, id="named-terminal"),
    pytest.param("A ese no, gracias.", "pablo", _CONTACT, None, False, id="courtesy-tail"),
    pytest.param("No es para ella, por favor.", "marta", _CONTACT, None, False, id="courtesy-head"),
    pytest.param("No va para Marta.", "marta", _CONTACT, None, False, id="destination-predicate"),
    pytest.param("No, no es para él.", "pablo", _CONTACT, None, False, id="repeated-pronoun"),
    pytest.param("No, no a Pablo.", "pablo", _CONTACT, None, False, id="repeated-named"),
    pytest.param("No transfieras a Marta.", "marta", _CONTACT, None, False, id="spoken-directive"),
    pytest.param("No transfieras a Marta.", "marta", _CONTACT, None, True, id="typed-directive"),
    pytest.param("A Marta no, para Lucía.", "marta", _CONTACT, ("lucia", "Lucía"), False, id="literal-replacement"),
    pytest.param("A Pablo no, a Marta Ríos.", "pablo", _CONTACT, ("marta", "Marta Ríos"), False, id="full-name"),
    pytest.param("A Marta no, a Marla Tolés.", "marta", _CONTACT, None, False, id="unknown-replacement"),
    pytest.param("Desde la cuenta diaria no.", "marta", _SOURCE, None, False, id="source-only"),
    pytest.param("25 euros no.", "marta", _AMOUNT, None, False, id="amount-only"),
    pytest.param("Sí, claro, a Marta, no.", "marta", _CONTACT, None, False, id="ironic-yes"),
    pytest.param("Not Marta, para Pablo.", "marta", _CONTACT, ("pablo", "Pablo"), False, id="mixed-language"),
    pytest.param("No, no, a Pablo.", "marta", _CONTACT, ("pablo", "Pablo"), False, id="affirmative-after-comma"),
])
def test_reviewed_negations_through_session_tools(
    session_tool, response_schema, utterance, previous, field, replacement, manual,
):
    contacts = [*phrases.CONTACTS, {"id": "pablo", "name": "Pablo Soler"}]
    session = session_tool(
        "open", schema=phrases.SCHEMAS["bank_retractions"], language="es-ES",
        context={"contacts": contacts, "accounts": phrases.ACCOUNTS},
    )["session_id"]
    name = next(row["name"].split()[0] for row in contacts if row["id"] == previous)
    seed = session_tool("turn", session_id=session, text=f"25 euros a {name}")["result"]
    assert seed["fields"][_CONTACT]["value"] == previous
    assert seed["fields"][_CONTACT]["confidence"] == 1.0
    fixed = {_SOURCE: "daily", "concept": "cena"}
    if manual:
        fixed[_CONTACT] = previous
    before = session_tool("fix", session_id=session, fields=fixed)["result"]
    if manual:
        assert before["fields"][_CONTACT]["quote"] is None

    focus = {_SOURCE: "source", _AMOUNT: "amount"}.get(field, "auto")
    result = session_tool("turn", session_id=session, text=utterance, context={"field": focus})["result"]
    assert session_tool("get", session_id=session)["result"] == result
    response_schema.validate(result)
    assert result["raw_transcript"] == utterance
    assert result["changed"] == [field]
    assert "confirmation_required" in result["warnings"]
    assert {key: value for key, value in result["fields"].items() if key != field} == {
        key: value for key, value in before["fields"].items() if key != field
    }
    if replacement is None:
        assert field not in result["fields"]
        assert result["ambiguous"] == [{"field": field, "candidates": []}]
    else:
        value, quote = replacement
        assert result["fields"][field]["value"] == value
        assert result["fields"][field]["quote"] == quote
        assert result["ambiguous"] == []


@pytest.mark.parametrize("utterance", ["No, not to Marta.", "Not him. To Pablo."])
def test_reviewed_english_controls_through_session_tools(session_tool, response_schema, utterance):
    session = session_tool("open", language="en-GB", schema=phrases.SCHEMAS["bank_retractions"])["session_id"]
    result = session_tool("turn", session_id=session, text=utterance)["result"]
    assert session_tool("get", session_id=session)["result"] == result
    response_schema.validate(result)
    assert result["fields"] == {}
    assert result["changed"] == result["ambiguous"] == []
    assert result["warnings"] == ["unsupported_rules_language"]


@pytest.mark.parametrize("utterance,excluded", [
    ("No le transfieras a Marta.", "marta"),
    ("No se lo mandes a Pablo.", "pablo"),
    ("No la envíes a Marta.", "marta"),
    ("No, no le hagas la transferencia a Marta.", "marta"),
    ("No le envíes 25 euros a Marta.", "marta"),
])
@pytest.mark.parametrize("draft", ["different", "excluded", "typed"])
def test_negative_directives_with_clitics(agent_tool, session_tool, response_schema, utterance, excluded, draft):
    names = {"marta": "Marta", "pablo": "Pablo"}
    options = {
        "schema": phrases.SCHEMAS["bank_retractions"], "language": "es-ES",
        "context": {"contacts": [*phrases.CONTACTS, {"id": "pablo", "name": "Pablo Soler"}]},
    }
    stateless = agent_tool("dictation_understand", text=utterance, **options)
    response_schema.validate(stateless)
    assert stateless["fields"] == {}
    assert stateless["changed"] == stateless["ambiguous"] == []
    assert stateless["warnings"] == ["confirmation_required"]

    session = session_tool("open", **options)["session_id"]
    prior = next(name for name in names if name != excluded) if draft == "different" else excluded
    before = session_tool("turn", session_id=session, text=f"19 euros a {names[prior]}")["result"]
    assert before["fields"][_CONTACT]["value"] == prior
    assert before["fields"][_CONTACT]["confidence"] == 1.0
    if draft == "typed":
        before = session_tool("fix", session_id=session, fields={_CONTACT: prior})["result"]
        assert before["fields"][_CONTACT]["quote"] is None

    after = session_tool("turn", session_id=session, text=utterance)["result"]
    assert session_tool("get", session_id=session)["result"] == after
    response_schema.validate(after)
    assert after["warnings"] == ["confirmation_required"]
    if draft == "different":
        assert after["fields"] == before["fields"]
        assert after["changed"] == after["ambiguous"] == []
    else:
        assert after["fields"] == {_AMOUNT: before["fields"][_AMOUNT]}
        assert after["changed"] == [_CONTACT]
        assert after["ambiguous"] == [{"field": _CONTACT, "candidates": []}]


def test_unspecified_cents_clear_a_previous_spoken_amount(client):
    turn = open_session(client, vars(phrases))
    assert turn is not None
    initial = turn("veinte euros", "amount")
    assert initial["fields"]["amount_cents"]["value"] == 2000
    pending = turn("dos euros y pico", "amount")
    assert "amount_cents" not in pending["fields"]
    assert "amount_cents" in pending["missing"]
    assert pending["changed"] == ["amount_cents"]
    assert pending["ambiguous"] == [{"field": "amount_cents", "candidates": []}]
    assert "ambiguous_amount" in pending["warnings"]
    final = turn("veinte euros cincuenta", "amount")
    assert final["fields"]["amount_cents"]["value"] == 2050
    assert final["ambiguous"] == []
    assert final["warnings"] == []


@pytest.mark.parametrize(("text", "candidates"), [
    ("cincuenta euros «literal» sesenta", [5000, 6000]),
    ("cincuenta euros, rectifico a sesenta", [5000, 6000]),
    ("diez euros y diez euros", [1000]),
    ("veinte euros con…", []),
    ("veinte euros con cien", []),
])
def test_unbound_amount_fragments_never_select_a_value(text, candidates):
    result = understand(text, schema=phrases.BANK)
    assert result["fields"] == {}
    assert result["ambiguities"] == {"amount_cents": candidates}


def test_money_repair_preserves_the_original_unit_and_literal_evidence():
    result = understand("cincuenta céntimos…, quiero decir, sesenta", schema=phrases.BANK)
    assert result["fields"] == {"amount_cents": 60}
    assert result["text"] == "sesenta céntimos"
    assert result["evidence"] == {"amount_cents": "sesenta"}


@pytest.mark.parametrize("text", ["a Anna", "a Hana"])
def test_short_approximate_name_needs_clarification(text):
    result = understand(text, schema=phrases.BANK, context={"contacts": phrases.CONTACTS})
    assert "destination_contact_id" not in result["fields"]


def test_incomplete_and_invalid_repairs_do_not_keep_a_spoken_amount(client):
    turn = open_session(client, vars(phrases))
    assert turn is not None
    for correction in ("no, mejor", "perdón, menos trece", "perdón, en realidad no sé"):
        assert turn("doce euros y medio", "amount")["fields"]["amount_cents"]["value"] == 1250
        result = turn(correction, "amount")
        assert "amount_cents" not in result["fields"]
        assert result["changed"] == ["amount_cents"]
        assert result["ambiguous"] == [{"field": "amount_cents", "candidates": []}]
        assert "ambiguous_amount" in result["warnings"]


def test_retraction_with_a_single_numeric_reply_replaces_spoken_amount(client):
    turn = open_session(client, vars(phrases))
    assert turn is not None
    turn("cincuenta euros", "amount")
    result = turn("perdón, rectifico, cuarenta", "amount")
    assert result["fields"]["amount_cents"]["value"] == 4000
    assert result["fields"]["amount_cents"]["quote"] == "cuarenta"
    assert result["ambiguous"] == []


def test_recipient_correction_preserves_existing_amount(client):
    turn = open_session(client, vars(phrases))
    assert turn is not None
    turn("cincuenta euros", "amount")
    result = turn("no, mejor a Lucía", "destination")
    assert result["fields"]["amount_cents"]["value"] == 5000
    assert result["fields"]["destination_contact_id"]["value"] == "lucia"


def test_deterministic_confidence_and_quotes_in_mixed_turn(client):
    utterance = "Transfiere cien euros a Marhta Ríos con concepto regalo"
    result = understand(
        utterance, schema=phrases.BANK, context={"contacts": phrases.CONTACTS, "accounts": phrases.ACCOUNTS},
    )
    assert result == understand(
        utterance, schema=phrases.BANK, context={"contacts": phrases.CONTACTS, "accounts": phrases.ACCOUNTS},
    )
    assert result["fields"] == {"destination_contact_id": "marta", "amount_cents": 10000, "concept": "regalo"}
    assert 0.83 <= result["confidence"] < 1.0
    assert result["field_confidence"]["amount_cents"] == result["field_confidence"]["concept"] == 1.0
    assert result["field_confidence"]["destination_contact_id"] == result["confidence"]
    response = client.post("/api/dictation/understand", json={
        "version": phrases.VERSION, "text": utterance, "schema": phrases.BANK,
        "context": {"contacts": phrases.CONTACTS, "accounts": phrases.ACCOUNTS},
    })
    assert response.status_code == 200
    assert {name: field["confidence"] for name, field in response.json()["fields"].items()} == result["field_confidence"]
    assert result["evidence"] == {
        "destination_contact_id": "Marhta Ríos", "amount_cents": "cien euros", "concept": "regalo",
    }


def test_unlabeled_number_does_not_fill_two_numeric_properties():
    schema = {"type": "object", "properties": {
        "units": {"type": "integer", "aliases": ["unidades"]},
        "fee": {"type": "integer", "format": "amount_cents", "aliases": ["tarifa"]},
    }}
    assert understand("tres", schema=schema)["fields"] == {}
    assert understand("tres", schema=schema, context={"field": "units"})["fields"] == {"units": 3}
    assert understand("unidades tres, tarifa veinte euros", schema=schema)["fields"] == {"units": 3, "fee": 2000}


def test_explicit_concept_reply_can_contain_a_quantity():
    result = understand("veinte euros por una cena", schema=phrases.BANK, context={"field": "concept"})
    assert result["fields"] == {"concept": "veinte euros por una cena"}


@pytest.mark.parametrize("role_key", ["x-boltagon-role", "x-cyrano-role"])
def test_declared_roles_work_with_the_application_property_names(role_key, caplog):
    schema = {"type": "object", "properties": {
        "origen": {"type": "string", "format": "account", role_key: "source"},
        "contacto": {"type": "string", "format": "contact", role_key: "destination"},
        "importe_cent": {"type": "integer", "format": "amount_cents"},
        "concepto": {"type": "string", role_key: "concept", "aliases": ["concepto"]},
        "fecha": {"type": "string", "format": "date", "aliases": ["fecha"]},
    }}
    result = understand(
        "desde la cuenta diaria a Marta por sesenta euros, concepto reserva por dos noches, fecha mañana",
        schema=schema, context={
            "accounts": phrases.ACCOUNTS, "contacts": phrases.CONTACTS, "reference_date": "2026-11-26",
        },
    )
    assert result["fields"] == {
        "origen": "daily", "contacto": "marta", "importe_cent": 6000,
        "concepto": "reserva por dos noches", "fecha": "2026-11-27",
    }
    assert ("x-cyrano-role is deprecated" in caplog.text) == (role_key == "x-cyrano-role")
