"""Transcripts and expected v0 results for the Spanish text benchmark."""

from __future__ import annotations

VERSION = "cyrano.dictation/v0"


CONTACTS = [
    {"id": "marta", "name": "Marta Ríos"},
    {"id": "maria-ortega", "name": "María Ortega Ruiz"},
    {"id": "maria-lozano", "name": "María Lozano Pérez"},
    {"id": "lucia", "name": "Lucía"},
    {"id": "ana", "name": "Ana"},
]
ACCOUNTS = [
    {"id": "daily", "name": "Cuenta diaria", "aliases": ["corriente"]},
    {"id": "savings", "name": "Cuenta ahorro", "aliases": ["de ahorro"]},
]
IBAN_GROUPS = "ES6400001234560012003456"
IBAN_DIGITS = "ES2500110022003300440055"
BANK_CHECK_IBAN = "ES8924710310170007312046"
GROUPED_SAMPLE = "ES91 2100 0418 4502 0005 1332"
SPOKEN_DIGITS = "e ese dos cinco cero cero uno uno cero cero dos dos cero cero tres tres cero cero cuatro cuatro cero cero cinco cinco"
BANK = {
    "type": "object",
    "properties": {
        "amount_cents": {"type": "integer", "minimum": 1},
        "destination_contact_id": {"type": "string", "enum": [row["id"] for row in CONTACTS]},
        "destination_account_id": {"type": "string", "enum": [row["id"] for row in ACCOUNTS]},
        "destination_iban": {"type": "string", "format": "iban"},
        "source_account_id": {"type": "string", "enum": [row["id"] for row in ACCOUNTS]},
        "concept": {"type": "string", "minLength": 1, "maxLength": 80},
    },
    "required": ["amount_cents", "source_account_id", "concept"],
}


def _schema(name, prop):
    return {"type": "object", "properties": {name: prop}, "required": [name]}


SCHEMAS = {
    "bank": BANK,
    "count": _schema("items", {"type": "integer", "minimum": 0, "maximum": 2000, "aliases": ["unidades"]}),
    "number": _schema("weight", {"type": "number", "aliases": ["peso"]}),
    "date": _schema("due", {"type": "string", "format": "date", "aliases": ["fecha"]}),
    "choice": _schema("tone", {"type": "string", "enum": ["claro", "oscuro"], "aliases": ["tema"]}),
    "yesno": _schema("agreed", {"type": "boolean", "aliases": ["de acuerdo"]}),
    "service": _schema("code", {"type": "string", "pattern": r"^[A-Z]{2}-[0-9]{3}$", "aliases": ["código"]}),
    "catalog": _schema("guest", {"type": "string", "format": "contact", "aliases": ["invitado"]}),
}


def _case(
    name, category, text, *, clean=None, profile="", field="auto", fields=None, evidence=None,
    ambiguous=None, context=None, language="es-ES", vocabulary=None, warning=None,
):
    request = {"version": VERSION, "text": text, "language": language}
    if profile:
        request["schema"] = SCHEMAS[profile]
    hints = {"contacts": CONTACTS, "accounts": ACCOUNTS} if profile == "bank" else {}
    if field != "auto":
        hints["field"] = field
    if context:
        hints.update(context)
    if hints:
        request["context"] = hints
    if vocabulary:
        request["vocabulary"] = vocabulary
    return {
        "case": name, "category": category, "request": request, "expected": {
            "text_clean": text if clean is None else clean,
            "fields": fields or {},
            "missing": [key for key in request.get("schema", {}).get("required", []) if key not in (fields or {})],
            "ambiguous": ambiguous or [],
            "edits": [],
            **({"evidence": evidence} if evidence is not None else {}),
            **({"warning": warning} if warning else {}),

        },
    }


CASES = [
    _case("initial_fillers", "fillers", "Eh, em, quiero revisar los movimientos", clean="quiero revisar los movimientos"),
    _case("middle_filler", "fillers", "Quiero eh revisar los movimientos", clean="Quiero revisar los movimientos"),
    _case("only_fillers", "fillers", "Eeeh, mmm", clean=""),
    _case("meaningful_bueno", "fillers", "El resultado es bueno, pero no es definitivo"),
    _case("quoted_fillers", "fillers", "La frase era «eh, no, espera»"),
    _case("free_typed_no", "fillers", "No, quiero seguir con el presupuesto"),
    _case("spoken_newline", "punctuation", "Lista nueva línea Pan nueva línea Leche", clean="Lista\nPan\nLeche"),
    _case("spoken_paragraph", "punctuation", "Hola punto y aparte Gracias punto final", clean="Hola.\n\nGracias."),
    _case("literal_formatting", "punctuation", "La expresión nueva línea tiene dos palabras"),
    _case("spoken_decimal_not_punctuation", "punctuation", "treinta coma cinco", profile="number",
          fields={"weight": 30.5}),
    _case("amount_restart", "repairs", "eh, cincuenta, no, sesenta", clean="sesenta", profile="bank",
          fields={"amount_cents": 6000}, evidence={"amount_cents": "sesenta"}),
    _case("amount_restart_without_punctuation", "repairs", "un euro no mejor dos euros", clean="dos euros",
          profile="bank", fields={"amount_cents": 200}),
    _case("amount_carries_unit", "repairs", "Transfiere cincuenta euros, no, sesenta a Lucía",
          clean="Transfiere sesenta euros a Lucía", profile="bank",
          fields={"amount_cents": 6000, "destination_contact_id": "lucia"}, evidence={"amount_cents": "sesenta"}),
    _case("consecutive_repairs", "repairs", "Diez, perdón, veinte, no, treinta euros", clean="treinta euros",
          profile="bank", fields={"amount_cents": 3000}),
    _case("contact_restart", "repairs", "a Marta no, a María Lozano Pérez", clean="a María Lozano Pérez",
          profile="bank", fields={"destination_contact_id": "maria-lozano"}),
    _case("contact_restart_with_pardon", "repairs", "para Marta, perdón, para Lucía", clean="para Lucía",
          profile="bank", fields={"destination_contact_id": "lucia"}),
    _case("previous_turn_restart", "repairs", "no, mejor sesenta", clean="sesenta", profile="bank",
          field="amount", fields={"amount_cents": 6000}),
    _case("date_restart", "repairs", "El martes, no, el jueves", clean="el jueves"),
    _case("negated_transfer", "repairs", "No transfieras cien euros", profile="bank"),
    *[
        _case(name, "repair_markers", utterance, profile="bank", clean="sesenta euros",
              fields={"amount_cents": 6000}, evidence={"amount_cents": "sesenta"})
        for name, utterance in (
            ("no_mejor_dicho", "cincuenta euros, no, mejor dicho sesenta"),
            ("o_mejor", "cincuenta euros, o mejor sesenta"),
            ("mejor", "cincuenta euros, mejor sesenta"),
            ("quiero_decir", "cincuenta euros, quiero decir sesenta"),
            ("perdona", "cincuenta euros, perdona, sesenta"),
            ("corrijo", "cincuenta euros, corrijo, sesenta"),
            ("no_espera", "cincuenta euros, no espera, sesenta"),
            ("bueno_no", "cincuenta euros, bueno no, sesenta"),
        )
    ],
    _case("no_without_punctuation", "repair_markers", "cien euros no doscientos",
          profile="bank", clean="doscientos euros", fields={"amount_cents": 20000}),
    _case("two_repairs_with_compound_marker", "repair_markers", "cincuenta euros no, mejor dicho sesenta, perdón setenta",
          profile="bank", clean="setenta euros", fields={"amount_cents": 7000}),
    _case("compound_marker_in_next_turn", "repair_markers", "No, mejor dicho, sesenta",
          profile="bank", field="amount", clean="sesenta", fields={"amount_cents": 6000}),
    _case("unrecognized_repair", "repair_markers", "cincuenta euros, retiro lo dicho, sesenta",
          profile="bank", warning="ambiguous_amount",
          ambiguous=[{"field": "amount_cents", "candidates": [5000, 6000]}]),
    _case("unrecognized_repair_in_transfer", "repair_markers",
          "a Marta por cien euros, me he liado, doscientos con concepto regalo",
          profile="bank", warning="ambiguous_amount", fields={"destination_contact_id": "marta", "concept": "regalo"},
          ambiguous=[{"field": "amount_cents", "candidates": [10000, 20000]}]),
    _case("review_apology_and_repair", "review_corrections", "cincuenta euros, perdón, quería decir sesenta",
          profile="bank", clean="sesenta euros", fields={"amount_cents": 6000}, evidence={"amount_cents": "sesenta"}),
    _case("review_wait_then_amount", "review_corrections", "espera, que no, cuarenta",
          profile="bank", field="amount", clean="cuarenta", fields={"amount_cents": 4000}),
    _case("review_missing_after_no_mejor", "review_corrections", "cincuenta euros, no, mejor",
          profile="bank", warning="ambiguous_amount", ambiguous=[{"field": "amount_cents", "candidates": []}]),
    _case("review_missing_after_apology", "review_corrections", "Transfiere cincuenta euros, perdón",
          profile="bank", warning="ambiguous_amount", ambiguous=[{"field": "amount_cents", "candidates": []}]),
    _case("review_bueno_mejor", "review_corrections", "cincuenta euros, bueno, mejor sesenta euros",
          profile="bank", clean="sesenta euros", fields={"amount_cents": 6000}),
    _case("review_no_perdon_chain", "review_corrections", "quince euros, no, veinticinco euros, no, perdón, treinta",
          profile="bank", clean="treinta euros", fields={"amount_cents": 3000}),
    _case("review_apology_then_fifty", "review_corrections", "perdón, quería decir cincuenta",
          profile="bank", field="amount", clean="cincuenta", fields={"amount_cents": 5000}),
    _case("review_apology_then_sixty", "review_corrections", "perdón, quería decir sesenta",
          profile="bank", field="amount", clean="sesenta", fields={"amount_cents": 6000}),
    _case("review_repair_without_replacement", "review_corrections", "no, mejor",
          profile="bank", field="amount", warning="ambiguous_amount",
          ambiguous=[{"field": "amount_cents", "candidates": []}]),
    _case("review_no_then_thirteen", "review_corrections", "no, trece", profile="bank", field="amount",
          clean="trece", fields={"amount_cents": 1300}),
    _case("review_apology_then_half", "review_corrections", "perdón, trece y medio", profile="bank", field="amount",
          clean="trece y medio", fields={"amount_cents": 1350}, evidence={"amount_cents": "trece y medio"}),
    _case("negated_after_opening", "repairs", "Por ahora no transfieras cien euros a Marta", profile="bank"),
    _case("explicit_number_replacement", "repairs", "Cambia el importe de cincuenta a sesenta",
          clean="el importe sesenta", profile="bank", fields={"amount_cents": 6000},
          evidence={"amount_cents": "sesenta"}),
    _case("source_restart", "repairs", "desde la cuenta diaria, no, desde la cuenta ahorro",
          clean="desde la cuenta ahorro", profile="bank", fields={"source_account_id": "savings"}),
    _case("calendar_restart", "repairs", "el quince de noviembre de 2026, perdón, el dieciséis de noviembre de 2026",
          clean="el dieciséis de noviembre de 2026", profile="date", fields={"due": "2026-11-16"}),
    _case("number_words", "numbers", "mil novecientos veintitrés", profile="count", fields={"items": 1923}),
    _case("count_label", "numbers", "Unidades: ciento treinta y cinco", profile="count", fields={"items": 135}),
    _case("number_zero", "numbers", "cero", profile="count", fields={"items": 0}),
    _case("signed_decimal", "numbers", "menos siete coma cero cinco", profile="number", fields={"weight": -7.05}),
    _case("number_bounds", "numbers", "dos mil uno", profile="count"),
    _case("number_invalid_grammar", "numbers", "veinte cinco", profile="count"),
    _case("decimal_with_con", "amounts", "cincuenta con veinte", profile="bank",
          fields={"amount_cents": 5020}, evidence={"amount_cents": "cincuenta con veinte"}),
    _case("spoken_thousands", "amounts", "mil doscientos euros", profile="bank", fields={"amount_cents": 120000}),
    _case("leading_zero_cents", "amounts", "dos mil quinientos con cero cinco", profile="bank",
          fields={"amount_cents": 250005}),
    _case("grouped_typing", "amounts", "1.250,05 €", profile="bank", fields={"amount_cents": 125005}),
    _case("euro_then_cents", "amounts", "un euro y cinco céntimos", profile="bank", fields={"amount_cents": 105}),
    _case("spoken_decimal_digit", "amounts", "cincuenta coma cinco", profile="bank", fields={"amount_cents": 5050}),
    _case("negative_cents", "amounts", "menos cincuenta euros", profile="bank"),
    _case("too_many_cents", "amounts", "50,123 euros", profile="bank"),
    _case("half_euro", "colloquial_amounts", "doce euros y medio", profile="bank",
          fields={"amount_cents": 1250}, evidence={"amount_cents": "doce euros y medio"}),
    _case("implicit_cents", "colloquial_amounts", "veinte euros cincuenta", profile="bank",
          fields={"amount_cents": 2050}, evidence={"amount_cents": "veinte euros cincuenta"}),
    _case("explicit_cents", "colloquial_amounts", "veinte euros con cincuenta", profile="bank",
          fields={"amount_cents": 2050}, evidence={"amount_cents": "veinte euros con cincuenta"}),
    _case("half_euro_in_transfer", "colloquial_amounts", "Transfiere doce euros y medio a Marta",
          profile="bank", fields={"amount_cents": 1250, "destination_contact_id": "marta"}),
    _case("implicit_compound_cents", "colloquial_amounts", "veinte euros cincuenta y cinco", profile="bank",
          fields={"amount_cents": 2055}),
    _case("inexact_cents", "colloquial_amounts", "dos euros y pico", profile="bank", warning="ambiguous_amount",
          ambiguous=[{"field": "amount_cents", "candidates": []}]),
    _case("two_euro_units", "colloquial_amounts", "diez euros y cinco euros", profile="bank", warning="ambiguous_amount",
          ambiguous=[{"field": "amount_cents", "candidates": [1000, 500]}]),
    _case("no_percentage_as_euros", "amounts", "Transfiere el cincuenta con veinte por ciento", profile="bank"),
    _case("different_currency", "amounts", "cincuenta dólares", profile="bank"),
    _case("numeric_date", "dates", "Fecha: 05/12/2026", profile="date", fields={"due": "2026-12-05"}),
    _case("spoken_date", "dates", "el quince de noviembre de dos mil veintiséis", profile="date",
          fields={"due": "2026-11-15"}),
    _case("relative_date", "dates", "para mañana", profile="date", context={"reference_date": "2026-12-31"},
          fields={"due": "2027-01-01"}),
    _case("relative_weekday", "dates", "el próximo viernes", profile="date",
          context={"reference_date": "2026-11-26"}, fields={"due": "2026-11-27"}),
    _case("relative_needs_reference", "dates", "pasado mañana", profile="date"),
    _case("impossible_date", "dates", "treinta de febrero de 2026", profile="date"),
    _case("iban_typed", "iban", "IBAN ES64-0000-1234-5600-1200-3456", profile="bank",
          fields={"destination_iban": IBAN_GROUPS}, evidence={"destination_iban": "ES64-0000-1234-5600-1200-3456"}),
    _case("iban_spoken_groups", "iban",
          "IBAN ES sesenta y cuatro, cero cero cero cero, mil doscientos treinta y cuatro, cinco mil seiscientos, mil doscientos, tres mil cuatrocientos cincuenta y seis",
          profile="bank", fields={"destination_iban": IBAN_GROUPS}),
    _case("iban_groups_without_punctuation", "iban",
          "IBAN ES sesenta y cuatro cero cero cero cero mil doscientos treinta y cuatro cinco mil seiscientos mil doscientos tres mil cuatrocientos cincuenta y seis",
          profile="bank", fields={"destination_iban": IBAN_GROUPS}),
    _case("iban_spoken_digits", "iban",
          "e ese dos cinco cero cero uno uno cero cero dos dos cero cero tres tres cero cero cuatro cuatro cero cero cinco cinco",
          profile="bank", field="destination", fields={"destination_iban": IBAN_DIGITS}),
    _case("iban_bad_checksum", "iban", "IBAN ES6500001234560012003456", profile="bank", warning="invalid_iban"),
    _case("iban_short", "iban", "IBAN ES64 0000", profile="bank", warning="invalid_iban"),
    _case("iban_trailing_group", "iban", "IBAN ES64 0000 1234 5600 1200 3456 99", profile="bank",
          warning="invalid_iban"),
    _case("transfer_iban_grouped_then_amount", "iban_and_amount",
          f"transfiere a {GROUPED_SAMPLE} mil doscientos con cincuenta", profile="bank",
          fields={"destination_iban": "ES9121000418450200051332", "amount_cents": 120050},
          evidence={"destination_iban": GROUPED_SAMPLE, "amount_cents": "mil doscientos con cincuenta"}),
    _case("transfer_spoken_groups_then_amount", "iban_and_amount",
          "A esta cuenta ES sesenta y cuatro, cero cero cero cero, mil doscientos treinta y cuatro, "
          "cinco mil seiscientos, mil doscientos, tres mil cuatrocientos cincuenta y seis, veinte euros",
          profile="bank", fields={"destination_iban": IBAN_GROUPS, "amount_cents": 2000}),
    _case("transfer_iban_digits_then_amount", "iban_and_amount", f"a esta cuenta {SPOKEN_DIGITS} veinte euros",
          profile="bank", fields={"destination_iban": IBAN_DIGITS, "amount_cents": 2000},
          evidence={"destination_iban": SPOKEN_DIGITS, "amount_cents": "veinte euros"}),
    _case("transfer_amount_then_spoken_iban", "iban_and_amount",
          f"Transfiere mil doscientos a esta cuenta {SPOKEN_DIGITS}", profile="bank",
          fields={"destination_iban": IBAN_DIGITS, "amount_cents": 120000}),
    _case("transfer_amount_then_grouped_iban", "iban_and_amount", f"Transfiere veinte euros a {GROUPED_SAMPLE}",
          profile="bank", fields={"destination_iban": "ES9121000418450200051332", "amount_cents": 2000}),
    _case("transfer_digits_before_iban_without_label", "iban_and_amount",
          f"Transfiere 50.000 euros {GROUPED_SAMPLE}", profile="bank",
          fields={"destination_iban": "ES9121000418450200051332", "amount_cents": 5000000},
          evidence={"destination_iban": GROUPED_SAMPLE, "amount_cents": "50.000 euros"}),
    _case("transfer_grouped_iban_before_digit_amount", "iban_and_amount",
          f"Transfiere a {GROUPED_SAMPLE} 50.000 euros", profile="bank",
          fields={"destination_iban": "ES9121000418450200051332", "amount_cents": 5000000}),
    _case("review_iban_to_savings_in_full_transfer", "iban_and_amount",
          "A la cuenta con IBAN ES89 2471 0310 1700 0731 2046 por quince euros, concepto traspaso desde la cuenta diaria",
          profile="bank", fields={"destination_iban": BANK_CHECK_IBAN, "amount_cents": 1500,
                                  "concept": "traspaso", "source_account_id": "daily"},
          evidence={"destination_iban": "ES89 2471 0310 1700 0731 2046", "amount_cents": "quince euros"}),
    _case("compact_iban_with_account_cue", "iban_and_amount",
          f"A esta cuenta {BANK_CHECK_IBAN} por quince euros", profile="bank",
          fields={"destination_iban": BANK_CHECK_IBAN, "amount_cents": 1500}),
    _case("iban_extra_group_before_amount", "iban_and_amount",
          f"A esta cuenta {GROUPED_SAMPLE} 99 50 euros", profile="bank", warning="invalid_iban"),
    _case("wrong_iban_with_explicit_amount", "iban_and_amount",
          "A esta cuenta ES89 2471 0310 1700 0731 2047 por quince euros", profile="bank", warning="invalid_iban",
          fields={"amount_cents": 1500}),
    _case("real_transcript_grouped_amount_and_contact", "amounts",
          "Transfiere 50.000 euros a Marta Ríos", profile="bank",
          fields={"amount_cents": 5000000, "destination_contact_id": "marta"}),
    _case("real_transcript_grouped_amount", "amounts", "Transfiere 3.000 euros", profile="bank",
          fields={"amount_cents": 300000}),
    _case("real_transcript_grouped_decimal_amount", "amounts", "1.200,50 euros", profile="bank",
          fields={"amount_cents": 120050}),
    _case("contact_exact", "names", "a Lucía", profile="bank", fields={"destination_contact_id": "lucia"}),
    _case("contact_dotless", "names", "para Maria Ortega Ruiz", profile="bank",
          fields={"destination_contact_id": "maria-ortega"}, evidence={"destination_contact_id": "Maria Ortega Ruiz"}),
    _case("contact_approximate", "names", "a Marhta Ríos", profile="bank",
          fields={"destination_contact_id": "marta"}, evidence={"destination_contact_id": "Marhta Ríos"}),
    _case("contact_not_in_catalog", "names", "a Luisa Gómez", profile="bank"),
    _case("contact_from_vocabulary", "names", "Invitado: Alvaro Navas", profile="catalog",
          vocabulary=["Álvaro Navas"], fields={"guest": "Álvaro Navas"}),
    _case("ambiguous_first_name", "ambiguities", "a María", profile="bank", warning="ambiguous_contact",
          ambiguous=[{"field": "destination_contact_id", "candidates": ["maria-ortega", "maria-lozano"]}]),
    _case("ambiguous_alternatives", "ambiguities", "a Ana o a Lucía", profile="bank", warning="ambiguous_contact",
          ambiguous=[{"field": "destination_contact_id", "candidates": ["ana", "lucia"]}]),
    _case("alternatives_across_destination_fields", "ambiguities", "a Marta o al IBAN ES64 0000 1234 5600 1200 3456",
          profile="bank", warning="ambiguous_destination", ambiguous=[
              {"field": "destination_contact_id", "candidates": ["marta"]},
              {"field": "destination_iban", "candidates": [IBAN_GROUPS]},
          ]),
    _case("two_prices", "ambiguities", "cincuenta o sesenta euros", profile="bank", warning="ambiguous_amount",
          ambiguous=[{"field": "amount_cents", "candidates": [5000, 6000]}]),
    _case("full_bank_turn", "schema", "Transfiere cincuenta con veinte euros a Marta desde la cuenta diaria con concepto cena",
          profile="bank", fields={"amount_cents": 5020, "destination_contact_id": "marta",
                                  "source_account_id": "daily", "concept": "cena"}),
    _case("own_destination", "schema", "Desde la cuenta diaria para la cuenta ahorro por cincuenta euros con concepto reserva",
          profile="bank", fields={"amount_cents": 5000, "destination_account_id": "savings",
                                  "source_account_id": "daily", "concept": "reserva"}),
    _case("concept_with_preposition", "schema", "concepto cena para dos", profile="bank", fields={"concept": "cena para dos"}),
    _case("concept_with_quantity", "schema", "concepto reserva por dos noches",
          profile="bank", fields={"concept": "reserva por dos noches"}),
    _case("concept_with_negation", "schema", "Transfiere cien euros a Marta con concepto no enviar todavía",
          profile="bank", fields={"amount_cents": 10000, "destination_contact_id": "marta",
                                  "concept": "no enviar todavía"}),
    _case("literal_concept", "schema", "concepto «mesa para dos»", profile="bank", fields={"concept": "mesa para dos"}),
    _case("answer_concept", "schema", "Regalo de Navidad", profile="bank", field="concept",
          fields={"concept": "Regalo de Navidad"}),
    _case("plain_yes_without_concept", "schema", "Sí", profile="bank", field="concept"),
    _case("typed_code", "schema", "Código: VR-029", profile="service", fields={"code": "VR-029"}),
    _case("pattern_mismatch", "schema", "Código: novecientos", profile="service"),
    _case("choice", "schema", "Tema oscuro", profile="choice", fields={"tone": "oscuro"}),
    _case("boolean_no", "schema", "no", profile="yesno", fields={"agreed": False}),
    _case("cancel", "schema", "Cancela la transferencia", profile="bank", field="concept"),
    _case("quoted_edit_word", "edit_commands", "La orden era «cambia el martes por el jueves»",
          context={"draft": "Nos vemos el martes."}),
    _case("spoken_replace", "edit_commands", "Cambia martes por jueves",
          context={"draft": "Nos vemos el martes."}, warning="edit_not_supported"),
    _case("spoken_rewrite", "edit_commands", "Ponlo más formal", context={"draft": "Nos vemos el martes."},
          warning="edit_not_supported"),
    _case("edit_without_draft", "edit_commands", "Cambia martes por jueves"),
    _case("different_language", "language", "Um, send fifty euros", profile="bank", language="en-GB",
          warning="unsupported_rules_language"),
]


TRANSFER_STEPS = [
    ("a Marta", "destination", {"destination_contact_id": "marta"}),
    ("cincuenta con veinte", "amount", {"destination_contact_id": "marta", "amount_cents": 5020}),
    ("no, mejor sesenta", "amount", {"destination_contact_id": "marta", "amount_cents": 6000}),
    ("a Marta no, a María Lozano Pérez", "destination", {"destination_contact_id": "maria-lozano", "amount_cents": 6000}),
    ("de ahorro", "source", {"destination_contact_id": "maria-lozano", "amount_cents": 6000, "source_account_id": "savings"}),
    ("reserva de la sala para dos", "concept",
     {"destination_contact_id": "maria-lozano", "amount_cents": 6000, "source_account_id": "savings",
      "concept": "reserva de la sala para dos"}),
]

_KEEP_TRANSFER_FIELDS = {name: value for name, value in TRANSFER_STEPS[-1][2].items() if name != "amount_cents"}
TRANSFER_STEPS += [
    (text, "amount", {**_KEEP_TRANSFER_FIELDS, **({"amount_cents": cents} if cents is not None else {})})
    for text, cents in (
        ("espera, que no, cuarenta", 4000),
        ("perdón, quería decir sesenta", 6000),
        ("no, mejor", None),
        ("doce euros y medio", 1250),
        ("no, trece", 1300),
        ("perdón, trece y medio", 1350),
    )
]
