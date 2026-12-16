"""Deterministic, side-effect-free dictation rules."""

from __future__ import annotations

from collections import Counter
from datetime import date
from difflib import SequenceMatcher
import re
from typing import Any
from unicodedata import normalize

from .clean import (
    amount_repair_tail, cancelled, clean_text, has_amount_correction, is_edit_command, is_rewrite_command,
    negated_request, repair_only, strip_concept_repair_prefix, structured_repair,
    strip_amount_repair_prefix,
    strip_repair_prefix,
)
from .edits import propose
from .fields import (
    Field, Match, extract, has_structured_prefix, remove_rejected_clauses, split_turn, transfer_with_reason,
)
from .quantities import AMOUNT, CURRENCY_UNIT, cents_value, fold


_FIELD_ROLES = {"amount", "destination", "concept", "source"}
_NUMERIC_KINDS = {"amount", "integer", "number"}
_SPOKEN_AMOUNT = re.compile(AMOUNT)
_WORD = re.compile(r"[^\W_]+(?:[\u0300-\u036f]+[^\W_]*)*")


def _literal_quote(raw: str, phrase: str) -> str:
    if phrase in raw:
        return phrase
    # A span can cross a removed filler or use composed accents differing
    # from the original. Use offsets into the raw transcript for the quote.
    words = list(_WORD.finditer(raw))
    sought = [fold(word[0]) for word in _WORD.finditer(phrase)]
    if not words or not sought:
        return raw
    heard = [fold(word[0]) for word in words]
    blocks = SequenceMatcher(None, sought, heard).get_matching_blocks()
    matched = [block for block in blocks if block.size]
    if sum(block.size for block in matched) == len(sought):
        first, last = matched[0], matched[-1]
        return raw[words[first.b].start():words[last.b + last.size - 1].end()]
    # A repaired amount may carry over its preceding currency in clean text.
    # In that case only the final alternative is a contiguous spoken quote.
    carried_unit = re.search(rf"\s+{CURRENCY_UNIT}$", fold(phrase))
    if carried_unit and (number := phrase[:carried_unit.start()]) in raw:
        return number
    return raw


def _candidate(raw: str, match: Match) -> dict[str, Any]:
    return {"value": match.value, "quote": _literal_quote(raw, match.quote), "confidence": match.confidence}


def _spoken_amount_repair(text: str) -> tuple[str, str, int | None] | None:
    tail = amount_repair_tail(text)
    if tail is None:
        return None
    quote = tail.rstrip(" \t.,;:!?…")
    amount = cents_value(quote)
    if amount is None:
        number_phrase = fold(quote).removesuffix(" y pico")
        if not _SPOKEN_AMOUNT.fullmatch(number_phrase) and not all(
            _SPOKEN_AMOUNT.fullmatch(part) for part in re.split(r"\s+[oy]\s+", number_phrase)
        ):
            return None
    return tail, quote, amount


def _analyze(
    text: str, *, language: str = "es-ES", vocabulary: list[str] | None = None,
    schema: dict[str, Any] | None = None, context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Clean one turn and propose values for properties declared by its caller."""
    output: dict[str, Any] = {"text_clean": text.strip(), "fields": {}, "ambiguous": [], "warnings": []}
    context = context or {}
    if schema is None and context.get("cleanup") == "full":
        from .prose import compose

        return compose(text, language, context)
    command_mode = schema is None and context.get("edit_mode") == "command"
    if language.lower().replace("_", "-").split("-", 1)[0] != "es":
        if command_mode:
            output["text_clean"] = ""
        output["warnings"].append("unsupported_rules_language")
        return output

    if schema is None and (proposal := propose(text, context)) is not None:
        edit, warning = proposal
        output["text_clean"] = ""
        if edit is not None:
            output["operations"] = [edit.model_dump()]
        if warning is not None:
            output["warnings"].append(warning)
        return output

    cleaned = clean_text(text)
    output["text_clean"] = cleaned
    if schema is None:
        if context.get("edit_mode") != "dictation" and is_rewrite_command(cleaned, context.get("draft")):
            output["warnings"].append("edit_not_supported")
            return output
        if command_mode:
            output["text_clean"] = ""
            output["warnings"].append("edit_unrecognized")
            return output
    elif is_edit_command(cleaned, context.get("draft")):
        output["warnings"].append("edit_not_supported")
        return output
    if not cleaned or cancelled(cleaned):
        return output
    schema = schema or {}
    properties = schema.get("properties", {})
    if not properties:
        output["text_clean"] = cleaned if negated_request(cleaned) else strip_repair_prefix(cleaned)
        return output

    from ..contract import checked_fields

    specs = [Field(name, spec) for name, spec in properties.items() if isinstance(spec, dict)]
    requested = context.get("field")
    if not isinstance(requested, str) or requested not in {*_FIELD_ROLES, *(spec.name for spec in specs)}:
        requested = "auto"
    pivot = context.get("reference_date")
    try:
        reference = date.fromisoformat(pivot) if isinstance(pivot, str) else None
    except ValueError:
        reference = None

    requested_spec = next((spec for spec in specs if spec.name == requested), None)
    requested_role = requested_spec.role if requested_spec else requested
    confirmation = structured_repair(text)
    vocab = vocabulary or []
    if negated_request(cleaned):
        # A negated transfer never supplies values. A rejection directed at
        # the recipient can still retire that slot in the existing draft.
        _, rejected = remove_rejected_clauses(
            split_turn(cleaned, specs, "auto"), specs, requested, context, vocab, cleaned,
        )
        recipients = [spec.name for spec in specs if spec.role == "destination" and spec.name in rejected]
        if recipients:
            output["retracted_fields"] = recipients
            output["ambiguous"] = [{"field": name, "candidates": []} for name in recipients]
        output["warnings"].append("confirmation_required")
        return output
    if confirmation:
        output["warnings"].append("confirmation_required")
    if requested_role == "concept" and repair_only(cleaned):
        return output
    if repair := _spoken_amount_repair(cleaned):
        tail, quote, amount = repair
        draft = context.get("draft")
        prior_amount = isinstance(draft, dict) and type(draft.get("amount_cents")) is int
        if prior_amount and any(spec.name == "amount_cents" and spec.kind == "amount" for spec in specs):
            output["text_clean"] = tail
            if amount is not None and checked_fields({"amount_cents": amount}, schema):
                output["fields"]["amount_cents"] = _candidate(text, Match(amount, quote))
            else:
                output["ambiguous"].append({"field": "amount_cents", "candidates": []})
                output["warnings"].append("ambiguous_amount")
            return output
        if requested_role == "concept":
            output["text_clean"] = tail
            return output

    if requested_role == "amount" or (requested_spec and requested_spec.kind == "amount"):
        cleaned = strip_amount_repair_prefix(cleaned)
    else:
        cleaned = strip_repair_prefix(cleaned)
    output["text_clean"] = cleaned
    transfer = transfer_with_reason(cleaned, specs)
    clauses = transfer or split_turn(cleaned, specs, requested_role)
    accepted, rejected = remove_rejected_clauses(clauses, specs, requested, context, vocab, cleaned)
    if not rejected and not transfer and requested_role == "concept":
        alternatives = split_turn(cleaned, specs, "auto")
        kept, vetoed = remove_rejected_clauses(alternatives, specs, requested, context, vocab, cleaned)
        if vetoed and has_structured_prefix(kept):
            accepted, rejected = kept, vetoed
        elif len(clauses) == 1 and clauses[0][0] == "concept_reply":
            reply = strip_concept_repair_prefix(cleaned)
            if reply != cleaned:
                output["text_clean"] = reply
                accepted = split_turn(reply, specs, requested_role)
    if confirmation and cleaned != text:
        # Cleanup can keep only the replacement. Recover rejections from the
        # spoken turn so an unresolved replacement cannot revive a prior value.
        spoken = normalize("NFC", text)
        _, original_rejections = remove_rejected_clauses(
            split_turn(spoken, specs, "auto"), specs, requested, context, vocab, spoken,
        )
        rejected |= original_rejections
    if rejected and not confirmation:
        output["warnings"].append("confirmation_required")
    rejected_roles = {spec.role for spec in specs if spec.name in rejected}
    amount_correction = has_amount_correction(text)
    groups = {spec.name: ("numeric" if spec.kind in _NUMERIC_KINDS else spec.kind) for spec in specs}
    counts = Counter(groups.values())
    for spec in specs:
        expected = requested == spec.name or (requested in _FIELD_ROLES and requested == spec.role)
        implicit = counts[groups[spec.name]] == 1
        matches, warning = extract(
            spec, accepted, expected=expected, implicit=implicit, auto=requested == "auto", reference=reference,
            context=context, vocabulary=vocab,
            fuzzy=spec.role not in rejected_roles and not (confirmation and spec.role == "destination"),
        )
        if spec.kind == "amount" and amount_correction and len(matches) == 1 and warning is None:
            if not checked_fields({spec.name: matches[0].value}, schema):
                matches, warning = [], "ambiguous_amount"
        if spec.name in rejected:
            output.setdefault("retracted_fields", []).append(spec.name)
            if warning or len(matches) != 1 or not checked_fields({spec.name: matches[0].value}, schema):
                output["ambiguous"].append({"field": spec.name, "candidates": []})
                if spec.kind == "amount" and "ambiguous_amount" not in output["warnings"]:
                    output["warnings"].append("ambiguous_amount")
                continue
        if len(matches) > 1 or warning == "ambiguous_amount":
            output["ambiguous"].append({
                "field": spec.name, "candidates": [match.value for match in matches],
            })
        elif len(matches) == 1:
            output["fields"][spec.name] = _candidate(text, matches[0])
        if warning and warning not in output["warnings"]:
            output["warnings"].append(warning)

    explicit_retractions = set(output.get("retracted_fields", []))
    ambiguous_fields = {item["field"] for item in output["ambiguous"]} - explicit_retractions
    destinations = [
        spec.name for spec in specs if spec.role == "destination"
        and (spec.name in output["fields"] or spec.name in ambiguous_fields)
    ]
    if len(destinations) > 1:
        for name in destinations:
            if name in output["fields"]:
                output["ambiguous"].append({"field": name, "candidates": [output["fields"].pop(name)["value"]]})
        output["warnings"].append("ambiguous_destination")
    return output


def understand(text: str, **options) -> dict[str, Any]:
    """Return one-turn proposals, evidence and ambiguities for the service."""
    result = _analyze(text, **options)
    fields = result["fields"]
    return {
        "text": result["text_clean"],
        "fields": {name: field["value"] for name, field in fields.items()},
        "operations": result.get("operations", []),
        "warnings": result["warnings"],
        "confidence": min((field["confidence"] for field in fields.values()), default=None),
        "evidence": {name: field["quote"] for name, field in fields.items()},
        "field_confidence": {name: field["confidence"] for name, field in fields.items()},
        **({"retracted_fields": result["retracted_fields"]} if result.get("retracted_fields") else {}),
        **({"ambiguities": {
            item["field"]: item["candidates"] for item in result["ambiguous"]
        }} if result["ambiguous"] else {}),
    }
