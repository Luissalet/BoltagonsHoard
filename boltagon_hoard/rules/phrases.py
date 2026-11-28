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


# Mirrors the browser wire descriptor for a transfer that is awaiting a concept.
PAGE_ACCOUNTS = [{"id": "daily", "name": "Cuenta diaria"}]
PAGE_CONTACTS = [{"id": "lucia", "name": "Lucía Ferrer"}]
PAGE_DRAFT = {"source_account_id": "daily", "amount_cents": 8000, "destination_contact_id": "lucia"}
PAGE_CONTEXT = {"contacts": PAGE_CONTACTS, "accounts": PAGE_ACCOUNTS, "draft": PAGE_DRAFT}
PAGE_VOCABULARY = [row["name"] for row in PAGE_ACCOUNTS + PAGE_CONTACTS]
PAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "source_account_id": {"type": "string", "format": "account", "enum": ["daily"]},
        "destination_contact_id": {"type": "string", "format": "contact", "enum": ["lucia"]},
        "destination_iban": {"type": "string", "format": "iban"},
        "amount_cents": {"type": "integer", "format": "amount_cents", "minimum": 1, "maximum": 9007199254740991},
        "concept": {"type": "string", "minLength": 1, "maxLength": 140},
    },
    "required": ["source_account_id", "amount_cents", "concept"],
}


def _schema(name, prop):
    return {"type": "object", "properties": {name: prop}, "required": [name]}


SCHEMAS = {
    "bank": BANK,
    "bank_page": PAGE_SCHEMA,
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
    ambiguous=None, context=None, language="es-ES", vocabulary=None, warning=None, edits=None,
    changed=None, confirmation=None,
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
            "edits": edits or [],
            **({"evidence": evidence} if evidence is not None else {}),
            **({"warning": warning} if warning else {}),
            **({"changed": changed} if changed is not None else {}),
            **({"confirmation_required": confirmation} if confirmation is not None else {}),

        },
    }


CASES = [
    _case("initial_fillers", "fillers", "Eh, em, quiero revisar los movimientos", clean="quiero revisar los movimientos"),
    _case("middle_filler", "fillers", "Quiero eh revisar los movimientos", clean="Quiero revisar los movimientos"),
    _case("only_fillers", "fillers", "Eeeh, mmm", clean=""),
    _case("meaningful_bueno", "fillers", "El resultado es bueno, pero no es definitivo"),
    _case("quoted_fillers", "fillers", "La frase era «eh, no, espera»"),
    _case("free_typed_no", "fillers", "No, quiero seguir con el presupuesto"),
    _case("uppercase_concept", "capitalization", "con el concepto CENA",
          profile="bank", clean="con el concepto cena", fields={"concept": "cena"},
          evidence={"concept": "CENA"}),
    _case("uppercase_concept_reply", "capitalization", "CENA", profile="bank", field="concept",
          clean="Cena", fields={"concept": "Cena"}, evidence={"concept": "CENA"}),
    _case("uppercase_currency", "capitalization", "35 EUROS", profile="bank", clean="35 euros",
          fields={"amount_cents": 3500}, evidence={"amount_cents": "35 EUROS"}),
    _case("uppercase_sentence_start", "capitalization", "REVISAR saldo. ¿MAÑANA hay movimientos?",
          clean="Revisar saldo. ¿Mañana hay movimientos?"),
    _case("uppercase_acronyms", "capitalization", "Revisa IBAN SEPA BIC DNI NIF IVA ES"),
    _case("uppercase_literal_quote", "capitalization", "concepto «CENA»", profile="bank",
          fields={"concept": "CENA"}, evidence={"concept": "«CENA»"}),
    _case("page_draft_amount_correction", "draft_amount_repair", "No, mejor cincuenta.",
          profile="bank_page", field="concept", context=PAGE_CONTEXT, vocabulary=PAGE_VOCABULARY,
          clean="cincuenta.", fields={"amount_cents": 5000}, evidence={"amount_cents": "cincuenta"}),
    _case("draft_correction_while_awaiting_recipient", "draft_amount_repair", "Perdón, quería decir sesenta.",
          profile="bank_page", field="destination_contact_id", context=PAGE_CONTEXT, clean="sesenta.",
          fields={"amount_cents": 6000}, evidence={"amount_cents": "sesenta"}),
    _case("draft_correction_while_awaiting_source", "draft_amount_repair", "Espera, que no, cincuenta con veinte",
          profile="bank_page", field="source_account_id", context=PAGE_CONTEXT, clean="cincuenta con veinte",
          fields={"amount_cents": 5020}, evidence={"amount_cents": "cincuenta con veinte"}),
    _case("draft_ambiguous_amount_correction", "draft_amount_repair", "Digo, cincuenta o sesenta",
          profile="bank_page", field="concept", context=PAGE_CONTEXT, clean="cincuenta o sesenta",
          ambiguous=[{"field": "amount_cents", "candidates": []}], warning="ambiguous_amount"),
    _case("draft_two_amounts_after_correction", "draft_amount_repair", "Digo, diez euros y cinco euros",
          profile="bank_page", field="concept", context=PAGE_CONTEXT, clean="diez euros y cinco euros",
          ambiguous=[{"field": "amount_cents", "candidates": []}], warning="ambiguous_amount"),
    _case("draft_approximate_amount_correction", "draft_amount_repair", "No, mejor dos euros y pico",
          profile="bank_page", field="concept", context=PAGE_CONTEXT, clean="dos euros y pico",
          ambiguous=[{"field": "amount_cents", "candidates": []}], warning="ambiguous_amount"),
    _case("draft_invalid_amount_correction", "draft_amount_repair", "No, mejor cero euros",
          profile="bank_page", field="concept", context=PAGE_CONTEXT, clean="cero euros",
          ambiguous=[{"field": "amount_cents", "candidates": []}], warning="ambiguous_amount"),
    _case("bare_correction_is_not_concept", "draft_amount_repair", "Perdón, cincuenta",
          profile="bank", field="concept", clean="cincuenta"),
    _case("explicit_concept_correction", "draft_amount_repair", "No, concepto comida",
          profile="bank_page", field="concept", context=PAGE_CONTEXT,
          fields={"concept": "comida"}, evidence={"concept": "comida"}),
    _case("plain_concept_with_amount", "draft_amount_repair", "tres cenas",
          profile="bank_page", field="concept", context=PAGE_CONTEXT, fields={"concept": "tres cenas"}),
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
          clean="", context={"draft": "Nos vemos el martes."},
          edits=[{"op": "replace", "start": 13, "end": 19, "text": "jueves"}]),
    _case("spoken_rewrite", "edit_commands", "Ponlo más formal", context={"draft": "Nos vemos el martes."},
          warning="edit_not_supported"),
    _case("edit_without_draft", "edit_commands", "Cambia martes por jueves"),
    _case("different_language", "language", "Um, send fifty euros", profile="bank", language="en-GB",
          warning="unsupported_rules_language"),
]

# A separate profile keeps the original corpus and its catalogs reproducible.
_PABLO = {"id": "pablo", "name": "Pablo León"}
SCHEMAS["bank_retractions"] = {
    **BANK,
    "properties": {
        **BANK["properties"],
        "destination_contact_id": {"type": "string", "enum": [row["id"] for row in [*CONTACTS, _PABLO]]},
    },
}


def _retraction(name, text, *cleared, field="auto", draft=None, fields=None, evidence=None,
                profile="bank_retractions", clean=None):
    context = {"contacts": [*CONTACTS, _PABLO], "accounts": ACCOUNTS}
    if draft:
        context["draft"] = draft
    return _case(
        name, "field_retractions", text, profile=profile, field=field, context=context, clean=clean,
        fields=fields, evidence=evidence or {},
        ambiguous=[{"field": name, "candidates": []} for name in cleared],
        changed=[*(fields or {}), *cleared], confirmation=True,
    )


_CONTACT = "destination_contact_id"
_ACCOUNT = "destination_account_id"
_IBAN_FIELD = "destination_iban"
_AMOUNT_FIELD = "amount_cents"
_SOURCE_FIELD = "source_account_id"

CASES += [
    _retraction("veto_named_twice", "no, a Marta no", _CONTACT, field="concept"),
    _retraction("veto_name_then_no", "a Marta, no", _CONTACT),
    _retraction("veto_with_incomplete_restart", "a Marta Ríos, no, a", _CONTACT),
    _retraction("veto_with_terminal_punctuation", "¿Para Marta Ríos no?", _CONTACT),
    _retraction("veto_before_named_contact", "No a Marta", _CONTACT),
    _retraction("veto_before_destination_account", "No a la cuenta ahorro", _ACCOUNT),
    _retraction("veto_after_destination_account", "a la cuenta ahorro, no", _ACCOUNT),
    _retraction("veto_deictic_contact", "a ese no", _CONTACT, draft={_CONTACT: "marta"}),
    _retraction("veto_deictic_iban", "no es para el", _IBAN_FIELD, draft={_IBAN_FIELD: IBAN_GROUPS}),
    _retraction("veto_deictic_account", "A esa no.", _ACCOUNT, draft={_ACCOUNT: "savings"}),
    _retraction("veto_deictic_without_draft", "para ella no", _CONTACT, _ACCOUNT, _IBAN_FIELD),
    _retraction("veto_recipient_label", "El destinatario no", _CONTACT, draft={_CONTACT: "marta"}),
    _retraction("veto_iban_literal", "No al IBAN ES64 0000 1234 5600 1200 3456", _IBAN_FIELD),
    _retraction("veto_uncertain_replacement", "No es para Marta, a Pablito", _CONTACT, draft={_CONTACT: "marta"}),
    _retraction("veto_survives_inline_uncertain_replacement", "a Marta, no, a Marhta Ríos", _CONTACT,
                draft={_CONTACT: "marta"}, clean="a Marhta Ríos"),
    _retraction("veto_survives_cross_kind_replacement", "a Marta, no, a la cuenta ahorro", _CONTACT,
                draft={_CONTACT: "marta"}, clean="a la cuenta ahorro",
                fields={_ACCOUNT: "savings"}, evidence={_ACCOUNT: "la cuenta ahorro"}),
    _retraction("veto_replacement_with_multiple_matches", "No es para Marta, para María", _CONTACT),
    _retraction("veto_with_literal_replacement", "No es para Marta, a Pablo", fields={_CONTACT: "pablo"},
                evidence={_CONTACT: "Pablo"}, draft={_CONTACT: "marta"}),
    _retraction("veto_focused_name", "Marta no", _CONTACT, field=_CONTACT),
    _retraction("veto_unlabelled_name", "Marta Ríos, no", _CONTACT),
    _retraction("veto_unlabelled_approximate_name", "Martta Ríos no", _CONTACT),
    _retraction("veto_unlabelled_amount", "25 euros, no", _AMOUNT_FIELD),
    _retraction("veto_preserves_independent_origin", "No es para ella, desde la cuenta diaria", _CONTACT,
                field="concept", draft={_CONTACT: "marta"},
                fields={_SOURCE_FIELD: "daily"}, evidence={_SOURCE_FIELD: "diaria"}),
    _retraction("veto_preserves_amount_and_concept", "25 euros a Marta no, concepto alquiler", _CONTACT,
                field="concept", fields={_AMOUNT_FIELD: 2500, "concept": "alquiler"},
                evidence={_AMOUNT_FIELD: "25 euros", "concept": "alquiler"}),
    _retraction("veto_labelled_amount", "importe no es 25 euros", _AMOUNT_FIELD, draft={_AMOUNT_FIELD: 2500}),
    _retraction("veto_focused_amount", "No es 25 euros", _AMOUNT_FIELD, field="amount"),
    _retraction("veto_account_origin", "desde la cuenta diaria, no", _SOURCE_FIELD),
    _retraction("veto_labelled_origin", "cuenta de origen no es diaria", _SOURCE_FIELD),
    _retraction("veto_labelled_concept", "El concepto no es cena", "concept"),
    _retraction("veto_labelled_date", "Fecha no es mañana", "due", profile="date"),
    _retraction("veto_inside_full_transfer", "25 euros a Pablo no por el alquiler", _CONTACT, field="concept",
                fields={_AMOUNT_FIELD: 2500, "concept": "el alquiler"},
                evidence={_AMOUNT_FIELD: "25 euros", "concept": "el alquiler"}),
]


def _bank_reply(name, text, *, fields=None, evidence=None, field="concept", clean=None,
                confirmation=False, warning=None, ambiguous=None, draft=None):
    context = {"contacts": [*CONTACTS, _PABLO], "accounts": ACCOUNTS}
    if draft:
        context["draft"] = draft
    return _case(
        name, "structured_replies", text, profile="bank_retractions", field=field, context=context,
        clean=clean, fields=fields, evidence=evidence, warning=warning, ambiguous=ambiguous,
        confirmation=confirmation, changed=list(fields or {}),
    )


_TRANSFER_FIELDS = {_AMOUNT_FIELD: 2500, _CONTACT: "pablo", "concept": "el alquiler"}
_TRANSFER_QUOTES = {_AMOUNT_FIELD: "25 euros", _CONTACT: "Pablo", "concept": "el alquiler"}
CASES += [
    _bank_reply("empty_no_mejor_concept", "no, mejor", confirmation=True),
    _bank_reply("empty_perdon_concept", "perdón", confirmation=True),
    _bank_reply("empty_perdon_without_accent", "perdon", confirmation=True),
    _bank_reply("empty_punctuated_apology", "¿Perdona?", confirmation=True),
    _bank_reply("empty_repair_chain_concept", "Perdón, no, mejor dicho.", confirmation=True),
    _bank_reply("concept_after_apology", "Perdón, alquiler", clean="alquiler", confirmation=True,
                fields={"concept": "alquiler"}, evidence={"concept": "alquiler"}),
    _bank_reply("literal_correction_as_concept", "concepto «No, mejor»",
                fields={"concept": "No, mejor"}, evidence={"concept": "«No, mejor»"}),
    _bank_reply("literal_veto_as_concept", "«a Marta no»",
                fields={"concept": "a Marta no"}, evidence={"concept": "«a Marta no»"}),
    _bank_reply("prose_with_weak_destination_cue", "Regalo para Marta no",
                fields={"concept": "Regalo para Marta no"}),
    _bank_reply("explicit_prose_with_weak_destination_cue", "concepto regalo para Marta no",
                fields={"concept": "regalo para Marta no"}),
    _bank_reply("recipient_after_bare_no_comma", "No, a Lucía", field="destination", confirmation=True,
                fields={_CONTACT: "lucia"}, evidence={_CONTACT: "Lucía"}),
    _bank_reply("recipient_after_inline_restart", "a Marta, no, a Lucía", field="destination",
                clean="a Lucía", confirmation=True, fields={_CONTACT: "lucia"}, evidence={_CONTACT: "Lucía"}),
    _bank_reply("money_after_correction_while_waiting_for_concept", "No, mejor cincuenta.",
                draft={_AMOUNT_FIELD: 2500}, clean="cincuenta.", confirmation=True,
                fields={_AMOUNT_FIELD: 5000}, evidence={_AMOUNT_FIELD: "cincuenta"}),
    _bank_reply("transfer_as_requested_concept", "25 euros a Pablo por el alquiler",
                fields=_TRANSFER_FIELDS, evidence=_TRANSFER_QUOTES),
    _bank_reply("transfer_with_ascii_pause", "Envía ...25 euros a Pablo por el alquiler",
                clean="Envía...25 euros a Pablo por el alquiler",
                fields=_TRANSFER_FIELDS, evidence=_TRANSFER_QUOTES),
    _bank_reply("transfer_with_unicode_pause", "…25 euros a Pablo por el alquiler",
                fields=_TRANSFER_FIELDS, evidence=_TRANSFER_QUOTES),
    _bank_reply("transfer_auto_with_reason", "Envía 25 euros a Pablo por el alquiler", field="auto",
                fields=_TRANSFER_FIELDS, evidence=_TRANSFER_QUOTES),
    _bank_reply("transfer_with_origin_after_reason", "25 euros a Pablo por el alquiler desde la cuenta diaria",
                fields={**_TRANSFER_FIELDS, _SOURCE_FIELD: "daily"},
                evidence={**_TRANSFER_QUOTES, _SOURCE_FIELD: "diaria"}),
    _bank_reply("transfer_reason_with_preposition", "25 euros a Pablo por reserva para dos",
                fields={**_TRANSFER_FIELDS, "concept": "reserva para dos"},
                evidence={**_TRANSFER_QUOTES, "concept": "reserva para dos"}),
    _bank_reply("transfer_reason_with_indefinite_article", "25 euros a la cuenta ahorro por un regalo",
                fields={_AMOUNT_FIELD: 2500, _ACCOUNT: "savings", "concept": "un regalo"},
                evidence={_AMOUNT_FIELD: "25 euros", _ACCOUNT: "la cuenta ahorro", "concept": "un regalo"}),
    _bank_reply("transfer_reason_with_incidental_amount", "25 euros a Pablo por un regalo de 10 euros",
                fields={**_TRANSFER_FIELDS, "concept": "un regalo de 10 euros"},
                evidence={**_TRANSFER_QUOTES, "concept": "un regalo de 10 euros"}),
    _bank_reply("transfer_with_alternative_recipients", "25 euros a Pablo o a Lucía por el alquiler",
                fields={_AMOUNT_FIELD: 2500, "concept": "el alquiler"},
                evidence={_AMOUNT_FIELD: "25 euros", "concept": "el alquiler"}, warning="ambiguous_contact",
                ambiguous=[{"field": _CONTACT, "candidates": ["pablo", "lucia"]}]),
    _bank_reply("two_amounts_during_concept_turn", "25 euros a Pablo por 35 euros",
                fields={_CONTACT: "pablo"}, evidence={_CONTACT: "Pablo"}, warning="ambiguous_amount",
                ambiguous=[{"field": _AMOUNT_FIELD, "candidates": [2500, 3500]}]),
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
