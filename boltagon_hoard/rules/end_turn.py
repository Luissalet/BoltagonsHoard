"""Local end-of-turn policy for partial transcripts and structured dialogue."""

from __future__ import annotations

import re
from typing import Literal

from .. import VERSION
from ..contract import DictationOptions, DictationResult, Text, Version, WireModel
from .quantities import cents_value, fold

SHORT_SILENCE_MS = 650
CONFIRM_SILENCE_MS = 1500
LONG_SILENCE_MS = 1650

_CONFIRMATIONS = {
    "si", "si confirmo", "confirmo", "confirmo la transferencia", "adelante",
    "yes", "yes confirm", "confirm", "i confirm", "confirm the transfer", "go ahead",
}
_CANCELS = {
    "cancela", "cancelar", "cancela la transferencia", "anula", "anular", "no confirmo",
    "cancel", "cancel the transfer", "do not confirm", "never mind",
}
_DANGLING = {
    "a", "al", "and", "con", "concepto", "de", "del", "desde", "el", "en", "for",
    "from", "la", "las", "los", "o", "or", "para", "por", "que", "si", "the", "to", "with", "y",
}
_AMOUNT_FIELDS = {"amount_cents", "amount"}
_ORDER = re.compile(r"^(?:transfiere|transferir|haz|hacer|envia|manda|transfer|send|make|prepare|pay)\b")
_REPAIR = re.compile(r"^(?:(?:no|si) )?(?:mejor|cambia (?:a|el importe a)) ")
_NAME_PREFIX = re.compile(r"^(?:a|al|para|desde|origen|to|from) (?:la |the )?")


class EndTurnRequest(DictationOptions):
    version: Version = VERSION
    text: Text
    dialogue: Literal["open", "slots", "confirm"] = "open"


class EndTurnResult(WireModel):
    decision: Literal["short", "long"]
    silence_ms: int
    reason: Literal["confirmation", "cancel", "complete_order", "amount", "known_name", "incomplete"]
    interpretation: DictationResult | None = None


def _words(value: str) -> str:
    return " ".join(re.findall(r"[\w]+(?:[.,][0-9]+)?", fold(value)))


def _known_name(words: str, request: EndTurnRequest, field: str, value: object) -> bool:
    collection = {
        "destination_contact_id": "contacts", "destination_account_id": "accounts", "source_account_id": "accounts",
    }.get(field)
    records = request.context.get(collection) if collection else None
    if not isinstance(records, list):
        return False
    spoken = _NAME_PREFIX.sub("", words, count=1).removeprefix("cuenta ")
    names = [
        (_words(row["name"]).removeprefix("cuenta "), row.get("id"))
        for row in records if isinstance(row, dict) and isinstance(row.get("name"), str)
    ]
    return (
        any(spoken == name and value == identifier for name, identifier in names)
        and not any(name.startswith(spoken + " ") or (spoken == name and value != identifier)
                    for name, identifier in names)
    )


def end_turn(request: EndTurnRequest, interpretation: DictationResult) -> EndTurnResult:
    """Propose when to finish recording. The caller still owns the final turn and all actions."""
    words = _words(request.text)
    if words in _CONFIRMATIONS and request.dialogue == "confirm":
        return EndTurnResult(decision="long", silence_ms=CONFIRM_SILENCE_MS, reason="confirmation")
    if words in _CANCELS:
        return EndTurnResult(decision="short", silence_ms=SHORT_SILENCE_MS, reason="cancel")

    if request.dialogue != "open" and words and words.split()[-1] not in _DANGLING and not interpretation.ambiguous:
        fields = interpretation.fields
        required = request.field_schema.get("required", [])
        if (isinstance(required, list) and required and not interpretation.missing and _ORDER.match(words)
                and any(key.startswith("destination_") for key in fields)):
            return EndTurnResult(decision="short", silence_ms=SHORT_SILENCE_MS,
                                 reason="complete_order", interpretation=interpretation)

        expected = request.context.get("field")
        corrected = _REPAIR.sub("", words, count=1)
        if ({"amount_cents", "amount"} & fields.keys()
                and (isinstance(expected, str) and expected in _AMOUNT_FIELDS or corrected != words)
                and cents_value(corrected) is not None):
            return EndTurnResult(decision="short", silence_ms=SHORT_SILENCE_MS,
                                 reason="amount", interpretation=interpretation)
        if isinstance(expected, str) and expected in fields and _known_name(words, request, expected, fields[expected].value):
            return EndTurnResult(decision="short", silence_ms=SHORT_SILENCE_MS,
                                 reason="known_name", interpretation=interpretation)

    return EndTurnResult(decision="long", silence_ms=LONG_SILENCE_MS,
                         reason="incomplete", interpretation=interpretation)
