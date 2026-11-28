"""Extract only values supported by a caller's field schema and this turn."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from itertools import islice
import logging
import re
from typing import Any

from .clean import has_amount_correction, mask_quotes, negated_directive, strip_amount_repair_prefix, unquote
from .identifiers import date_mentions, date_value, iban_body, iban_candidate, starts_iban, valid_iban
from .quantities import AMOUNT, CURRENCY_UNIT, EURO_UNIT, NUMBER, cents_value, fold, number_value


log = logging.getLogger(__name__)

_CUES = {
    "concept": (
        r"(?:con\s+(?:(?:el|este)\s+)?|(?:como|de)\s+)?concepto"
        r"(?:\s+(?:es|de|a)(?=\s))?"
    ),
    "source": r"desde(?:\s+(?:la\s+)?cuenta)?|con cargo a|cuenta de origen|origen",
    "amount": (
        rf"(?:por\s+)?(?:un\s+|el\s+|este\s+)?importe(?:\s+(?:de|es|a))?"
        rf"|(?:la\s+)?cantidad(?:\s+(?:de|es|a))?|por(?!\s+ciento\b)(?=\s+(?:menos\s+|[-−+]?\s*){NUMBER})"
    ),
    "iban": r"(?:el\s+|un\s+)?iban",
    "destination": r"(?:el\s+|la\s+)?destinatari[oa](?:\s+es)?|a favor de",
    "destination_weak": r"para|al|a|hacia",
}
_BUSINESS_FIELDS = {
    "amount_cents": ("amount", "amount"),
    "destination_contact_id": ("contact", "destination"),
    "destination_account_id": ("account", "destination"),
    "destination_iban": ("iban", "destination"),
    "source_account_id": ("account", "source"),
    "concept": ("text", "concept"),
}
_FORMATS = {
    "amount_cents": "amount", "iban": "iban", "contact": "contact", "account": "account", "date": "date",
}
_TYPES = {"integer": "integer", "number": "number", "boolean": "boolean", "string": "text"}
_ROLES = {"amount", "destination", "iban", "source", "concept"}
_AMOUNT_MENTION = re.compile(rf"(?<![\w.,/:\-−+]){AMOUNT}")
_AMOUNT_UNIT = re.compile(rf"{CURRENCY_UNIT}|\b(?:con|coma|punto)\b")
_EURO_WITH_SUFFIX = re.compile(rf"{EURO_UNIT}\s+\w")
_AMOUNT_PENDING = re.compile(r"\s+(?:con|y)[\s.…]*$")
_LITERAL_IBAN = re.compile(r"[a-z]{2}(?:\d{2}|\s+\d{2})(?=[a-z0-9 ,.-])")
_TRANSFER_PREFIX = re.compile(r"^(?:transfiere|envia|manda|haz\s+una\s+transferencia)(?:\s+de)?(?:\s+|(?=[.…]))")
_NEGATIVE_OR_CONTROL = re.compile(r"(?:no|si|vale|de acuerdo|confirmo|correcto|adelante|cancela|cancelar)$")
_REJECTED_TAIL = re.compile(r"[\s,;:.…]+(?:que\s+)?no(?:[\s,;:.…]+(?:mejor(?:\s+dicho)?|espera))?$")
_REJECTED_HEAD = re.compile(r"^no\s+(?:es|era|sea)\b")
_NO_CHAIN = r"(?:no[\s,;:.…]+)*no"
_BARE_REJECTION = re.compile(_NO_CHAIN)
_DIRECT_REJECTION = re.compile(rf"^{_NO_CHAIN}\s+(?!no\b)\w")
_BEFORE_REJECTED_FIELD = re.compile(r"(?<!\w)(?P<cue>no(?:\s+(?:es|era|sea|va|iba|vaya))?)$")
_COURTESY_TAIL = re.compile(r"[\s,;:.…]+(?:(?:muchas\s+)?gracias|por\s+favor)$")
_MIXED_REJECTION = re.compile(r"^not(?=\s)")
_NEGATIVE_PRONOUN = re.compile(r"(?:el|ella|ellos|ellas|le|les|es[ea]|es[oa]s|est[ea]|est[oa]s|aquel(?:la)?|nadie)")
_ACCOUNT_LABEL = re.compile(r"^(?:(?:el|la|mi|una)\s+)?cuenta\b")
_TRANSFER_WITH_REASON = re.compile(
    r"^(?P<amount>.+?)\s+(?:a|al|para)\s+(?P<destination>.+?)\s+por\s+(?P<reason>\S.*)$"
)
_BOOL = {"si": True, "vale": True, "de acuerdo": True, "verdadero": True, "no": False, "falso": False}


@dataclass(frozen=True)
class Match:
    value: int | float | str | bool
    quote: str
    confidence: float = 1.0


@dataclass(frozen=True)
class Field:
    name: str
    spec: dict[str, Any]

    @property
    def kind(self) -> str:
        typ, fmt = self.spec.get("type"), self.spec.get("format")
        if isinstance(fmt, str) and fmt in _FORMATS:
            return _FORMATS[fmt]
        if self.name in _BUSINESS_FIELDS:
            return _BUSINESS_FIELDS[self.name][0]
        if isinstance(self.spec.get("enum"), list) and typ == "string":
            return "choice"
        return _TYPES.get(typ, "") if isinstance(typ, str) else ""

    @property
    def role(self) -> str:
        explicit = self.spec.get("x-boltagon-role")
        if "x-boltagon-role" not in self.spec and "x-cyrano-role" in self.spec:
            log.warning("x-cyrano-role is deprecated; use x-boltagon-role")
            explicit = self.spec["x-cyrano-role"]
        if isinstance(explicit, str) and explicit in _ROLES:
            return explicit
        if self.name in _BUSINESS_FIELDS:
            return _BUSINESS_FIELDS[self.name][1]
        return {"amount": "amount", "iban": "iban"}.get(self.kind, self.name)

    @property
    def aliases(self) -> list[str]:
        aliases = self.spec.get("aliases", [])
        custom = [phrase.strip() for phrase in aliases if isinstance(phrase, str) and phrase.strip()][:16] if isinstance(aliases, list) else []
        label = self.spec.get("title")
        if isinstance(label, str) and label.strip():
            custom.append(label.strip())
        return custom


def _trim(value: str) -> str:
    return value.strip(" \r\n\t,;:¡¿.?!")


def split_turn(text: str, specs: list[Field], requested: str) -> list[tuple[str, str]]:
    roles = {field.role for field in specs}
    concept_roles = {"concept", *(field.name for field in specs if field.role == "concept")}
    cues = {}
    for index, field in enumerate(specs):
        if field.aliases:
            cues[f"f{index}"] = (field.name, "|".join(re.escape(fold(alias)) for alias in field.aliases))
    for index, (role, pattern) in enumerate(_CUES.items()):
        required = "destination" if role.startswith("destination") else role
        if required in roles or (role == "iban" and any(field.kind == "iban" for field in specs)):
            cues[f"r{index}"] = (role, pattern)
    if not cues:
        return [("", _trim(text))]
    patterns = "|".join(fr"(?P<{name}>{pattern})" for name, (_, pattern) in cues.items())
    matches = re.finditer(rf"(?<!\w)(?:{patterns})(?!\w)", fold(mask_quotes(text)))
    clauses = []
    role, start = "", 0
    for match in matches:
        new_role = cues[match.lastgroup][0]
        # Concepts may contain ordinary prepositions. A following explicitly
        # introduced field can still follow the concept.
        concept_body = role in concept_roles or (not role and requested == "concept" and _trim(text[:match.start()]))
        if concept_body and (new_role in {"destination_weak", "iban"} or match[0] in {"por", "desde"}):
            continue
        if role == "source" and new_role == "destination_weak" and match[0] == "a":
            before = re.search(r"\b(\w+)\s*$", fold(text[start:match.start()]))
            after = re.match(r"\s*(\w+)\b", fold(text[match.end():]))
            if before and after and before[1] == after[1]:
                continue
        if role in {"destination", "destination_weak"} and new_role == "iban":
            # Keep the label in the candidate so failures can be reported.
            continue
        value = _trim(text[start:match.start()])
        # A coordinating "y" immediately before a field is outside its value.
        value = re.sub(r"\s+[yo]$", "", value, flags=re.I)
        if value:
            clauses.append((role, value))
        role = "destination" if new_role == "destination_weak" else new_role
        start = match.end()
    value = _trim(text[start:])
    if value:
        clauses.append((role or ("concept_reply" if requested == "concept" and not clauses else ""), value))
    return _separate_ibans(clauses, specs)


def transfer_with_reason(text: str, specs: list[Field]) -> list[tuple[str, str]] | None:
    """Read a complete transfer even while the dialogue is asking for its concept."""
    if not {"amount", "destination", "concept"} <= {spec.role for spec in specs}:
        return None
    match = _TRANSFER_WITH_REASON.fullmatch(fold(mask_quotes(text, fill="|")))
    if not match:
        return None
    amount = text[:match.end("amount")]
    command = _TRANSFER_PREFIX.match(fold(amount))
    if command:
        amount = amount[command.end():]
    amount = amount.lstrip(" .…")
    if not _AMOUNT_UNIT.search(fold(amount)) or cents_value(amount) is None:
        return None
    reason = text[match.start("reason"):]
    target = text[match.start("destination"):match.end("destination")]
    # A second amount remains an alternative while the dialogue waits for a concept.
    if cents_value(_trim(reason)) is not None or _currency_mentions(reason)[0] == 0:
        remainder = [("amount", reason)]
    else:
        remainder = split_turn("concepto: " + reason, specs, "concept")
    recipients = split_turn("destinatario: " + target, specs, "auto")
    return [("amount", amount), *recipients, *remainder]


def _is_iban(text: str) -> bool:
    body = iban_body(text)
    return bool(
        re.search(r"\biban\b", fold(text)) or _LITERAL_IBAN.match(fold(body))
        or (body != text and starts_iban(body))
    )


def _transfer_amount(text: str) -> str | None:
    phrase = _trim(text)
    command = _TRANSFER_PREFIX.match(fold(phrase))
    if command:
        phrase = phrase[command.end():]
    return phrase if cents_value(phrase) is not None else None


def _validated_iban(text: str) -> bool:
    return bool((candidate := iban_candidate(text)) and valid_iban(candidate))


def _iban_and_amount(text: str) -> tuple[str, str, str] | None:
    """Find a complete IBAN with optional literal amount text on either side."""
    body = iban_body(text)
    iban_first = starts_iban(body)
    if iban_first and _validated_iban(body):
        return "", body, ""

    # Keep split points between tokens. A spoken IBAN of up to 34 characters
    # fits in 80 tokens even with two-word letter names.
    phrase = body if iban_first else text
    splits = []
    for boundary in islice(re.finditer(r"\s+", phrase), 80):
        left = _trim(phrase[:boundary.start()])
        right = _trim(phrase[boundary.end():])
        if iban_first:
            if _AMOUNT_UNIT.search(fold(right)) and cents_value(right) is not None and _validated_iban(left):
                splits.append(("", left, right))
        elif (amount := _transfer_amount(left)) is not None:
            address = iban_body(right)
            if starts_iban(address) and _validated_iban(address):
                splits.append((amount, address, ""))
        if len(splits) > 1:
            return None
    return splits[0] if splits else None


def _separate_ibans(clauses: list[tuple[str, str]], specs: list[Field]) -> list[tuple[str, str]]:
    iban_fields = {field.name for field in specs if field.kind == "iban"}
    if not iban_fields:
        return clauses

    result = []
    for role, value in clauses:
        parts = _iban_and_amount(value) if role in {"", "destination", "iban"} | iban_fields else None
        if parts is None:
            result.append((role, value))
            continue

        before, iban, after = parts
        if before:
            result.append(("amount", before))
        elif result and result[-1][0] == "" and (amount := _transfer_amount(result[-1][1])) is not None:
            result[-1] = ("amount", amount)
        result.append((role if role in iban_fields else "iban", iban))
        if after:
            result.append(("amount", after))
    return result


def _currency_mentions(text: str) -> tuple[int | None, list[Match], bool]:
    """Report the first monetary span, plausible values and unresolved material."""
    first = None
    monetary_spans = 0
    candidates = []
    unresolved = False
    # A literal quote separates adjacent amount fragments.
    search = fold(mask_quotes(text, fill="|"))
    for span in _AMOUNT_MENTION.finditer(search):
        phrase = span[0]
        remaining = search[span.end():]
        if re.match(r"\s*(?:[%‰]|por ciento\b)", remaining):
            continue
        value = cents_value(phrase)
        if _AMOUNT_UNIT.search(phrase):
            monetary_spans += 1
            if first is None:
                first = span.start()
            if _AMOUNT_PENDING.fullmatch(remaining) or (value is None and _EURO_WITH_SUFFIX.search(phrase)):
                # An unfinished, approximate or invalid fractional suffix
                # cannot stand for the exact integer part.
                unresolved = True
                continue
        elif first is None or (phrase in {"un", "una"} and re.match(r"\s+\w", remaining)):
            continue
        else:
            # With an explicit amount already present, a second unbound
            # numeral can be a correction. The words between the two did
            # not establish which figure to use.
            unresolved = True
        if value is not None:
            candidates.append(Match(value, text[span.start():span.end()]))

    return first, candidates, unresolved or monetary_spans > 1


def _catalog(field: Field, context: dict, vocabulary: list[str]) -> list[tuple[str, str]]:
    kind = field.kind
    enum = field.spec.get("enum")
    allowed = {value for value in enum if isinstance(value, str)} if isinstance(enum, list) else None
    key = "contacts" if kind == "contact" else "accounts" if kind == "account" else ""
    candidates = context.get(key, [])
    catalog = []
    if kind == "choice" and allowed is not None:
        return [(value, value) for value in enum if isinstance(value, str)]
    if isinstance(candidates, list):
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            ident, name = candidate.get("id"), candidate.get("name")
            if not isinstance(ident, str) or not isinstance(name, str) or (allowed is not None and ident not in allowed):
                continue
            catalog.extend(((ident, name), (ident, ident)))
            aliases = candidate.get("aliases")
            if isinstance(aliases, list):
                catalog.extend((ident, alias) for alias in aliases if isinstance(alias, str))
    if kind == "contact" and not catalog and allowed is None:
        catalog.extend((word, word) for word in vocabulary if isinstance(word, str))
    return catalog


def _label(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", fold(text)))


def _account_label(value: str) -> str:
    return re.sub(r"^(?:(?:el|la|mi|una)\s+)?cuenta\s+", "", value)


def _choices(phrase: str, catalog: list[tuple[str, str]], kind: str, *, fuzzy: bool = True) -> list[Match]:
    key = _label(phrase)
    if kind == "account":
        key = _account_label(key)
    scores: dict[str, float] = {}
    for ident, spelling in catalog:
        candidate = _label(spelling)
        if kind == "account":
            candidate = _account_label(candidate)
        if not candidate or not key:
            continue
        if key == candidate:
            score = 1.0
        elif kind == "contact" and len(key) >= 3 and candidate.startswith(key + " "):
            score = 0.92
        elif fuzzy and kind in {"contact", "account"} and len(key.replace(" ", "")) >= 5 and not re.search(r"\d", key):
            compared = candidate.split()[0] if kind == "contact" and " " not in key else candidate
            if len(compared.replace(" ", "")) < 5:
                continue
            score = SequenceMatcher(None, key, compared, autojunk=False).ratio()
            if score < 0.83:
                continue
        else:
            continue
        scores[ident] = max(score, scores.get(ident, 0))
    if not scores:
        return []
    strongest = max(scores.values())
    # Prefer a full exact match to approximate matches. A spoken first name
    # with several catalog entries remains explicitly ambiguous.
    return [Match(ident, phrase, score) for ident, score in scores.items()
            if (score == 1.0 if strongest == 1.0 else strongest - score <= 0.08)]


def _recipient_fields(
    fields: list[Field], target: str, requested: str, context: dict, vocabulary: list[str],
) -> list[str]:
    if _is_iban(target):
        return [field.name for field in fields if field.kind == "iban"]
    if _ACCOUNT_LABEL.match(fold(target)):
        return [field.name for field in fields if field.kind == "account"]
    named = [
        field.name for field in fields
        if field.kind in {"contact", "account", "choice"}
        and _choices(target, _catalog(field, context, vocabulary), field.kind, fuzzy=False)
    ]
    draft = context.get("draft")
    narrowed = [field.name for field in fields if isinstance(draft, dict) and field.name in draft]
    # A pronoun with no current destination may refer to any declared destination slot.
    if _NEGATIVE_PRONOUN.fullmatch(fold(target)) or not target:
        return narrowed or [field.name for field in fields if field.name == requested] or [field.name for field in fields]
    return narrowed or named or [field.name for field in fields]


def _excluded_recipients(
    fields: list[Field], target: str, context: dict, vocabulary: list[str],
) -> list[str]:
    """A directed prohibition only clears a recipient it excludes in the draft."""
    draft = context.get("draft")
    if not isinstance(draft, dict):
        return []
    pronoun = _NEGATIVE_PRONOUN.fullmatch(fold(target))
    excluded = []
    for field in fields:
        if field.role != "destination" or field.name not in draft:
            continue
        if pronoun:
            excluded.append(field.name)
            continue
        matches, _ = extract(field, [(field.name, target)], expected=True, implicit=False, auto=False,
                             reference=None, context=context, vocabulary=vocabulary, fuzzy=False)
        if any(match.value == draft[field.name] for match in matches):
            excluded.append(field.name)
    return excluded


def _unlabelled_rejection(
    specs: list[Field], target: str, context: dict, vocabulary: list[str], *, explicit_amount: bool,
) -> list[Field]:
    if explicit_amount and _AMOUNT_UNIT.search(fold(target)) and _transfer_amount(target) is not None:
        return [field for field in specs if field.role == "amount"]
    # A catalog hit can identify the affected slot without proposing any value.
    return [
        field for field in specs if field.role == "destination"
        and field.kind in {"contact", "account", "choice"}
        and _choices(target, _catalog(field, context, vocabulary), field.kind)
    ]


def remove_rejected_clauses(
    clauses: list[tuple[str, str]], specs: list[Field], requested: str,
    context: dict, vocabulary: list[str], text: str,
) -> tuple[list[tuple[str, str]], set[str]]:
    """Remove vetoed spans before any value matcher can interpret them."""
    retained = []
    rejected = set()
    direct = _DIRECT_REJECTION.match(fold(mask_quotes(text)).lstrip("¡¿ "))
    for index, (role, value) in enumerate(clauses):
        target = fold(mask_quotes(value, fill="|"))
        if courtesy := _COURTESY_TAIL.search(target):
            target = target[:courtesy.start()]
        matching = [spec for spec in specs if role and (role in {spec.name, spec.role}
                    or role == "iban" and spec.kind == "iban")]
        # Interpret a mixed-language veto before an explicit Spanish destination cue.
        mixed = (not role and index + 1 < len(clauses) and clauses[index + 1][0] in {"destination", "iban"}
                 and _MIXED_REJECTION.match(target))
        head = _REJECTED_HEAD.match(target) or mixed
        if mixed:
            matching = [spec for spec in specs if spec.role == "destination"]
        elif not role and (requested not in {"auto", "concept", "amount"} or requested == "amount" and head):
            # A focused reply may reject a value without repeating the field label.
            matching = [spec for spec in specs if requested in {spec.name, spec.role}]
        tail = _REJECTED_TAIL.search(target)
        bare = bool(role and target == "no")
        prior_value = retained[-1][1] if retained and not retained[-1][0] else ""
        prior_text = fold(mask_quotes(prior_value, fill="|"))
        prior = _BEFORE_REJECTED_FIELD.search(prior_text)
        # A comma after the last “no” can introduce an affirmative replacement.
        if prior and prior["cue"] == "no" and not (
            direct and len(retained) == 1 and _BARE_REJECTION.fullmatch(prior_text)
        ):
            prior = None
        directed = role in {"destination", "iban"} and negated_directive(prior_value)
        if not (tail or head or prior or bare or directed):
            retained.append((role, value))
            continue
        vetoed = "" if bare else _trim(value[head.end() if head else 0:tail.start() if tail else len(target)])
        if not role and not matching and vetoed:
            matching = _unlabelled_rejection(
                specs, vetoed, context, vocabulary, explicit_amount=bool(head or (tail and tail[0].endswith("no"))),
            )
        if not matching or (not role and not vetoed):
            retained.append((role, value))
            continue
        if role == "concept" and not (head or prior or bare or (tail and "," in target[tail.start():])):
            retained.append((role, value))
            continue
        if prior or directed:
            retained.pop()
            prefix = _trim(prior_value[:prior.start("cue")]) if prior else ""
            if prefix and not _BARE_REJECTION.fullmatch(fold(prefix)):
                retained.append(("", prefix))
        if directed:
            rejected.update(_excluded_recipients(matching, vetoed, context, vocabulary))
            continue
        names = (_recipient_fields(matching, vetoed, requested, context, vocabulary)
                 if role == "destination" or all(field.role == "destination" for field in matching)
                 else [field.name for field in matching])
        rejected.update(names)
    return retained, rejected


def has_structured_prefix(clauses: list[tuple[str, str]]) -> bool:
    """A prose concept keeps its weak cues unless the turn has a structured start."""
    if not clauses or clauses[0][0]:
        return True
    prefix = clauses[0][1]
    return (
        bool(_NEGATIVE_OR_CONTROL.fullmatch(fold(prefix)))
        or _transfer_amount(prefix) is not None
        or _currency_mentions(prefix)[0] is not None
    )


def _targets(
    field: Field, clauses: list[tuple[str, str]], expected: bool, implicit: bool, auto: bool,
) -> list[tuple[str, str]]:
    names = {field.name}
    if field.role == "concept":
        names.add("concept_reply")
    if expected or implicit or field.role not in {"amount", "iban"}:
        names.add(field.role)
        if field.kind == "iban":
            names.add("iban")
    if len(clauses) == 1 and clauses[0][0] == "" and (
        expected or auto and implicit and (
            field.kind in {"amount", "iban", "boolean", "number", "integer", "choice"}
            or field.kind == "contact" and len(_label(clauses[0][1]).split()) <= 4
        )
    ):
        names.add("")
    return [(role, value) for role, value in clauses if role in names]


def extract(
    field: Field, clauses: list[tuple[str, str]], *, expected: bool, implicit: bool, auto: bool,
    reference: date | None, context: dict, vocabulary: list[str], fuzzy: bool = True,
) -> tuple[list[Match], str | None]:
    kind = field.kind
    targets = _targets(field, clauses, expected, implicit, auto)
    matches: dict[Any, Match] = {}
    invalid_iban = False
    unresolved_amount = False
    correction_pending = False

    def add(match: Match) -> None:
        previous = matches.get(match.value)
        if previous is None or previous.confidence <= match.confidence:
            matches[match.value] = match
    if kind == "amount":
        scoped = {(role, value): strip_amount_repair_prefix(value) for role, value in targets}
        for value in scoped.values():
            for alternative in re.split(r"\s+o\s+", value):
                if (cents := cents_value(alternative)) is not None:
                    add(Match(cents, alternative))
        saw_currency = False
        for role, original in clauses:
            target = (role, original)
            value = scoped.get(target, original)
            inferred = implicit and role in {"", "amount", "source", "destination", field.name}
            if (target in scoped or inferred) and not _is_iban(value):
                offset, amounts, unresolved = _currency_mentions(value)
                amount_reply = target in scoped and (expected or bool(role))
                if (offset is not None or amount_reply) and has_amount_correction(value):
                    correction_pending = True
                if offset is not None:
                    saw_currency = True
                elif saw_currency and role == "destination" and (number := cents_value(value)) is not None:
                    # A weak destination cue can also introduce the replacement
                    # number in an unfamiliar correction, such as “rectifico a”.
                    amounts.append(Match(number, value))
                    unresolved = True
                for match in amounts:
                    add(match)
                unresolved_amount |= unresolved
    elif kind in {"contact", "account", "choice"}:
        catalog = _catalog(field, context, vocabulary)
        for _, value in targets:
            offset, _, _ = _currency_mentions(value)
            if offset is not None:
                value = _trim(value[:offset])
            if _is_iban(value):
                continue
            for alternative in re.split(r"\s+o\s+", value):
                for match in _choices(alternative, catalog, kind, fuzzy=fuzzy):
                    add(match)
    elif kind == "iban":
        for role, value in targets:
            candidate = iban_candidate(value)
            explicit = role == "iban" or _is_iban(value) or (expected and candidate is not None)
            if candidate and valid_iban(candidate):
                add(Match(candidate, value))
            elif explicit:
                invalid_iban = True
    elif kind == "date":
        if implicit:
            for role, value in clauses:
                if role in {"", field.name}:
                    for found, quote in date_mentions(mask_quotes(value), reference):
                        add(Match(found, quote))
        for _, value in targets:
            if parsed := date_value(value, reference):
                add(Match(parsed, value))
    elif kind in {"number", "integer"}:
        for _, value in targets:
            if (number := number_value(value)) is not None:
                if number == number.to_integral_value():
                    add(Match(int(number), value))
                elif kind == "number":
                    add(Match(float(number), value))
    elif kind == "boolean":
        for _, value in targets:
            if (boolean := _BOOL.get(fold(value))) is not None:
                add(Match(boolean, value))
    elif kind == "text":
        for role, value in targets:
            if role not in {"", "concept_reply"} or not _NEGATIVE_OR_CONTROL.fullmatch(fold(value)):
                add(Match(unquote(value), value))
    if correction_pending and len(matches) <= 1:
        return [], "ambiguous_amount"
    if len(matches) > 1 or unresolved_amount:
        return list(matches.values()), f"ambiguous_{kind}"
    if invalid_iban:
        return [], "invalid_iban"
    return list(matches.values()), None
