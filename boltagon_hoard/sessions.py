"""Thread-safe, in-memory state for incremental dictation."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Any, Literal

from .contract import (
    DictationOptions, DictationResult, FieldValue, SessionFix, SessionView, Timings, checked_fields,
)
from .hoard_link.agentkit import AppError

State = Literal["active", "cancelled"]


@dataclass
class Session:
    options: DictationOptions
    result: DictationResult | None
    expires_at: float
    revision: int = 0
    state: State = "active"
    undo_token: str | None = None
    previous: tuple[State, DictationResult | None] | None = None


def _empty(schema: dict[str, Any]) -> DictationResult:
    return DictationResult(
        raw_transcript="", text_clean="", edits=[], fields={}, missing=schema.get("required", []),
        ambiguous=[], changed=[], is_final=True,
        timings_ms=Timings(transcription=None, rules=0, validation=0, total=0),
    )


def _with_fields(
    result: DictationResult, current: dict[str, FieldValue], previous: dict[str, FieldValue],
    schema: dict[str, Any],
) -> DictationResult:
    return result.model_copy(update={
        "fields": current,
        "missing": [name for name in schema.get("required", []) if name not in current],
        "changed": [
            name for name in dict.fromkeys([*previous, *current])
            if (name not in previous or name not in current
                or type(previous[name].value) is not type(current[name].value)
                or previous[name].value != current[name].value)
        ],
    })


class SessionStore:
    def __init__(self, ttl_s: float = 900, *, clock=monotonic):
        self.ttl_s = ttl_s
        self.clock = clock
        self._sessions: dict[str, Session] = {}
        self._lock = Lock()

    def _expire(self) -> None:
        now = self.clock()
        expired = [session_id for session_id, entry in self._sessions.items() if entry.expires_at <= now]
        for session_id in expired:
            del self._sessions[session_id]

    def _get(self, session_id: str, revision: int | None = None, *, active: bool = False) -> Session:
        self._expire()
        session = self._sessions.get(session_id)
        if session is None:
            raise AppError("session_missing", "The dictation session is missing or expired.", status=404)
        if active and session.state != "active":
            raise AppError("session_cancelled", "The dictation session was cancelled.", status=409)
        if revision is not None and revision != session.revision:
            raise AppError("session_changed", "The dictation session changed. Fetch it before retrying.", status=409)
        return session

    def _view(
        self, session_id: str, session: Session, *, undo: bool = False,
    ) -> SessionView:
        return SessionView(
            session_id=session_id, state=session.state, revision=session.revision,
            expires_in_s=max(0, ceil(session.expires_at - self.clock())),
            result=session.result, undo_token=session.undo_token if undo else None,
        )

    def open(self, options: DictationOptions) -> SessionView:
        with self._lock:
            self._expire()
            session_id = token_urlsafe(18)
            session = Session(
                options, _empty(options.field_schema), self.clock() + self.ttl_s,
                undo_token=token_urlsafe(18),
            )
            self._sessions[session_id] = session
            return self._view(session_id, session, undo=True)

    def read(self, session_id: str) -> SessionView:
        with self._lock:
            return self._view(session_id, self._get(session_id))

    def begin_turn(
        self, session_id: str, revision: int | None, context: dict[str, Any],
    ) -> tuple[DictationOptions, int]:
        with self._lock:
            session = self._get(session_id, revision, active=True)
            options = session.options
            hints = {**options.context, **context}
            draft = hints.get("draft")
            if session.result is not None and options.field_schema and (draft is None or isinstance(draft, dict)):
                current = {name: entry.value for name, entry in session.result.fields.items()}
                if current:
                    hints["draft"] = {**(draft or {}), **current}
            return options.model_copy(update={"context": hints}), session.revision

    def _save(self, session_id: str, session: Session, result: DictationResult | None, state: State) -> SessionView:
        session.previous = session.state, session.result
        session.revision += 1
        session.expires_at = self.clock() + self.ttl_s
        session.result = result
        session.state = state
        session.undo_token = token_urlsafe(18)
        return self._view(session_id, session, undo=True)

    def turn(self, session_id: str, revision: int, result: DictationResult) -> SessionView:
        with self._lock:
            session = self._get(session_id, revision, active=True)
            assert session.result is not None
            previous = session.result.fields
            proposed = {name: entry for name, entry in result.fields.items()
                        if (name not in previous or previous[name].quote is not None
                            or name in result._retracted_fields)}
            candidates = {entry.field: entry for entry in session.result.ambiguous}
            for name in proposed:
                candidates.pop(name, None)
            candidates.update({entry.field: entry for entry in result.ambiguous
                               if (entry.field not in previous or previous[entry.field].quote is not None
                                   or entry.field in result._retracted_fields)})
            warnings = result.warnings
            if "confirmation_required" in session.result.warnings and "confirmation_required" not in warnings:
                warnings = [*warnings, "confirmation_required"]
            result = result.model_copy(update={"ambiguous": list(candidates.values()), "warnings": warnings})
            retained = {name: entry for name, entry in previous.items() if name not in candidates}
            result = _with_fields(result, {**retained, **proposed}, previous, session.options.field_schema)
            if not result.is_final:
                return self._view(session_id, session).model_copy(update={"result": result})
            return self._save(session_id, session, result, "active")

    def fix(self, session_id: str, args: SessionFix) -> SessionView:
        with self._lock:
            session = self._get(session_id, args.revision, active=True)
            assert session.result is not None
            schema = session.options.field_schema
            valid = checked_fields(args.fields, schema)
            if (valid.keys() != args.fields.keys() or not set(args.clear) <= schema.get("properties", {}).keys()
                    or set(args.clear).intersection(valid)):
                raise AppError("invalid_fields", "Manual fields must match the session schema.", status=422)
            previous = session.result.fields
            fields = {name: entry for name, entry in previous.items() if name not in args.clear}
            fields.update({name: FieldValue(value=value, quote=None) for name, value in valid.items()})
            ambiguous = [entry for entry in session.result.ambiguous if entry.field not in valid and entry.field not in args.clear]
            result = _empty(schema).model_copy(update={
                "ambiguous": ambiguous,
                "warnings": [warning for warning in session.result.warnings if warning == "confirmation_required"],
            })
            result = _with_fields(result, fields, previous, schema)
            return self._save(session_id, session, result, "active")

    def cancel(self, session_id: str) -> SessionView:
        with self._lock:
            session = self._get(session_id, active=True)
            return self._save(session_id, session, None, "cancelled")

    def undo(self, session_id: str, undo_token: str) -> SessionView:
        with self._lock:
            session = self._get(session_id)
            if not session.undo_token or session.undo_token != undo_token:
                raise AppError("undo_conflict", "The undo token is stale or invalid.", status=409)
            session.undo_token = None
            session.revision += 1
            if session.previous is None:
                del self._sessions[session_id]
                return SessionView(
                    session_id=session_id, state="removed", revision=session.revision,
                    expires_in_s=0, result=None,
                )
            replaced = session.result.fields if session.result is not None else {}
            session.state, session.result = session.previous
            if session.result is not None:
                session.result = _with_fields(
                    session.result, session.result.fields, replaced, session.options.field_schema,
                )
            session.previous = None
            session.expires_at = self.clock() + self.ttl_s
            return self._view(session_id, session)
