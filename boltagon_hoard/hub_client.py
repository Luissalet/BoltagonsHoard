"""Explicit access to the Hub for Boltagon's resident engines and voice tools."""

from __future__ import annotations

import re
import shutil
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any

from .hoard_link._hubclient import _opener, fetch_detailed
from .hoard_link.agentkit import AppError
from .hoard_link.lease import lease

SUBMISSION_TOOLS = {"transcribe_file", "voice_tts"}


@dataclass(frozen=True)
class HubClient:
    url: str | None

    @property
    def available(self) -> bool:
        return self.url is not None and bool(self.url.strip())

    def reserve(self, **options):
        if not self.available:
            raise RuntimeError("No Hub configured")
        return lease(hub_url=self.url, **options)

    def request(self, path: str, body: dict[str, Any] | None = None, *, token: str, timeout: float = 15) -> dict:
        """One question or order to the Hub itself. Its own refusals keep their status, message and details."""
        if not self.available:
            raise AppError("no_hub", "No Hub configured / Sin Hub", status=503)
        status, answer, reason = fetch_detailed(self.url.rstrip("/") + path, body, timeout=timeout, headers={"Authorization": f"Bearer {token}"})
        if status is None or not isinstance(answer, dict):
            raise AppError("timeout" if reason == "timeout" else "hub_down", "The Hub does not answer. / El Hub no responde.", status=503)
        if status >= 400 or answer.get("ok") is False:
            raise AppError(str(answer.get("reason") or "hub_refused"), str(answer.get("error") or "The Hub refused it. / El Hub no lo admite."),
                           status=status if status >= 400 else 409, details={key: answer[key] for key in ("types", "blocked") if key in answer})
        return answer

    def download(self, path: str, target: Path, *, token: str, timeout: float = 120) -> Path:
        """The bytes of something the Hub serves, for a thing that lives on another machine."""
        request = urllib.request.Request(self.url.rstrip("/") + path, headers={"Authorization": f"Bearer {token}", "User-Agent": "hoard-link"})
        try:
            with _opener(request).open(request, timeout=timeout) as answer, Path(target).open("wb") as out:
                shutil.copyfileobj(answer, out, 1 << 20)
        except OSError as exc:
            raise AppError("hub_down", "The Hub did not send the file. / El Hub no ha enviado el fichero.", status=502) from exc
        return Path(target)

    def start_app(self, app: str, *, token: str) -> bool:
        """Ask the Hub to open a family app. ``False`` when the Hub did not accept it."""
        if not self.available:
            return False
        status, _, _ = fetch_detailed(f"{self.url.rstrip('/')}/api/apps/{app}/start", {}, timeout=60,
                                      headers={"Authorization": f"Bearer {token}"})
        return status is not None and status < 300

    def open_uri(self, uri: str, *, token: str) -> dict:
        """Open a family address in its own app, starting the app when it is closed."""
        if not self.available:
            return {"ok": False, "reason": "no_hub"}
        status, answer, _ = fetch_detailed(f"{self.url.rstrip('/')}/api/open", {"uri": uri, "start": True}, timeout=60,
                                           headers={"Authorization": f"Bearer {token}"})
        if status is None or not isinstance(answer, dict):
            return {"ok": False, "reason": "hub_unavailable"}
        return {**answer, "ok": status == 200 and answer.get("ok", True) is True}

    def call_app(self, app: str, tool: str, arguments: dict[str, Any], *, token: str, timeout_s: float) -> dict:
        if not self.available:
            raise AppError("no_hub", "No Hub configured / Sin Hub", status=503)
        provider_url = f"{self.url.rstrip('/')}/api/apps/{app}"
        headers = {"Authorization": f"Bearer {token}"}
        try:
            status, response, reason = fetch_detailed(
                provider_url + "/call", {"tool": tool, "arguments": arguments, "timeout_s": timeout_s},
                headers=headers, timeout=timeout_s + 3,
            )
        except RecursionError:
            raise _unreadable_reply(app, tool) from None
        # A reply cut short may still carry an HTTP status: the outcome of a submission is unknown either way.
        if reason == "response_lost" and tool in SUBMISSION_TOOLS:
            raise _tool_error("outcome_unknown", app, tool, "The Hub response was lost", receipt=response)
        if status is None:
            code = "timeout" if reason == "timeout" else "hub_down"
            raise _tool_error(code, app, tool, receipt=response)
        if not isinstance(response, dict):
            if status < 400 or status >= 500:
                raise _unreadable_reply(app, tool)
            raise _provider_error(app, tool, status, "", "")
        if response.get("ok") is True and 200 <= status < 300:
            result = response.get("result")
            if isinstance(result, dict):
                return result
            raise _unreadable_reply(app, tool, receipt=response)

        provider_status = response.get("status", status)
        error = response.get("error") or response.get("result") or response
        report = error.get("detail", error) if isinstance(error, dict) else error
        if isinstance(report, dict):
            message = str(report.get("message") or report.get("error") or "")
            code = report.get("code") or response.get("code") or report.get("error")
        else:
            message = str(report or "")
            code = response.get("code") or message
        code = code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_]*", code) else ""

        if response.get("submission_unknown") is True:
            # The proxy already sent the work. Never submit again or infer a provider failure.
            uncertain = "timeout" if _is_timeout(message) else "outcome_unknown"
            raise _tool_error(uncertain, app, tool, message, outcome_unknown=True, receipt=response)

        if provider_status is None and message.lower() == "voice provider not reachable or tool unavailable":
            raise self._catalogue_error(provider_url, headers, app, tool, message)

        raise _provider_error(app, tool, provider_status if isinstance(provider_status, int) else None, code, message)

    @staticmethod
    def _catalogue_error(provider_url: str, headers: dict, app: str, tool: str, message: str) -> AppError:
        # One read-only check separates a reachable catalogue with missing tools from a stopped provider.
        try:
            status, catalogue, _ = fetch_detailed(provider_url + "/tools", headers=headers, timeout=2)
        except RecursionError:
            return _tool_error("app_down", app, tool, message)
        if status == 200 and isinstance(catalogue, dict) and catalogue.get("ok") is True:
            entries = catalogue.get("tools")
            if isinstance(entries, list):
                required = {"transcribe_file", "transcribe_status", "transcribe_cancel"} if tool == "transcribe_file" else {tool}
                names = {entry["name"] for entry in entries if isinstance(entry, dict) and isinstance(entry.get("name"), str)}
                if required - names:
                    return _tool_error("tool_missing", app, tool, message)
        return _tool_error("app_down", app, tool, message)

    def transcribe(
        self, path: str, *, token: str, language: str, initial_prompt: str, word_timestamps: bool,
        timeout_s: float, local_fallback: bool, vad: bool = True,
    ) -> dict:
        """Start once and keep a known pending job available for cancellation."""
        deadline = monotonic() + timeout_s
        job_id = None
        try:
            result = self.call_app(
                "funes", "transcribe_file",
                {"path": path, "language": language, "initial_prompt": initial_prompt,
                 "word_timestamps": word_timestamps, "vad": vad, "wait_s": 0},
                token=token, timeout_s=min(8, max(0.5, timeout_s)),
            )
            if result.get("status") in ("queued", "running"):
                job_id = result.get("job_id")
                if not isinstance(job_id, str) or not job_id:
                    return {"ok": False, "kind": "invalid_provider_response"}
                remaining = deadline - monotonic()
                if remaining > 0.5:
                    result = self.call_app(
                        "funes", "transcribe_status", {"job_id": job_id, "wait_s": remaining - 0.5},
                        token=token, timeout_s=remaining,
                    )
                    if result.get("job_id") != job_id:
                        return {"ok": False, "kind": "invalid_provider_response", "job_id": job_id, "still_running": True}
        except AppError as exc:
            details = {**exc.details.get("details", {})}
            if job_id is not None:
                details["job_id"] = job_id
            return {**details, "ok": False, "cause": exc.code, "kind": exc.details.get("kind", exc.code),
                    "still_running": job_id is not None}

        status = result.get("status")
        if status == "done":
            return {**result, "ok": True}
        if status in ("queued", "running"):
            return {"ok": False, "kind": "timeout", "job_id": job_id, "still_running": True}
        kind = {"error": "inference_failed", "cancelled": "cancelled"}.get(str(status), "invalid_provider_response")
        return {"ok": False, "kind": kind}

    def cancel_transcription(self, job_id: str, *, token: str) -> None:
        try:
            self.call_app(
                "funes", "transcribe_cancel", {"job_id": job_id, "reason": "Cancel the pending transcription"},
                token=token, timeout_s=8,
            )
        except AppError:
            # Keep the failure which caused the caller to cancel.
            return


def _unreadable_reply(app: str, tool: str, *, receipt: Any = None) -> AppError:
    code = "outcome_unknown" if tool in SUBMISSION_TOOLS else "invalid_provider_response"
    return _tool_error(code, app, tool, "The Hub response could not be read", receipt=receipt)


def _tool_error(
    code: str, app: str, tool: str, message: str = "", *,
    status: int | None = None, kind: str | None = None, outcome_unknown: bool = False,
    receipt: Any = None,
) -> AppError:
    http_status = {
        "timeout": 504, "hub_down": 503, "app_down": 503, "app_missing": 503,
        "tool_missing": 404, "auth": 502,
    }.get(code, 502)
    details: dict[str, Any] = {"provider": app, "kind": kind or code}
    hint = ""
    if outcome_unknown or code == "outcome_unknown" or (code == "timeout" and tool in SUBMISSION_TOOLS):
        details.update(outcome_unknown=True, tool=tool, reconcile_action="read_current_state_before_retry")
        if isinstance(receipt, dict):
            result = receipt.get("result")
            for key in ("job_id", "request_id"):
                value = receipt.get(key) or (result.get(key) if isinstance(result, dict) else None)
                if isinstance(value, str) and 0 < len(value) <= 128:
                    details[key] = value
        hint = "The provider may have accepted the request. Check its state before resubmitting."
    if code == "hub_down" and not message:
        message = "The Hub does not answer. / El Hub no responde."
    return AppError(code, message or f"{app}.{tool}: {code}", status=status or http_status,
                    details={**details, "details": details}, hint=hint)


def _is_timeout(message: str) -> bool:
    lower = message.lower()
    return "timeout" in lower or "timed out" in lower


def _provider_error(app: str, tool: str, status: int | None, code: str, message: str) -> AppError:
    lower = message.lower()
    if status in (408, 504) or code in {"timeout", "app_timeout"} or (status is None and _is_timeout(message)):
        return _tool_error("timeout", app, tool, message)
    if code in {"unknown_app", "app_missing"} or (status == 404 and "unknown app" in lower):
        return _tool_error("app_missing", app, tool, message)
    if code == "module_disabled":
        return _tool_error(code, app, tool, message, status=status or 409, kind="app_down")
    if code in {"app_down", "app_not_running", "not_running", "offline"} or status is None or (
        status in (502, 503) and any(mark in lower for mark in ("not running", "unreachable", "connection refused"))
    ):
        return _tool_error("app_down", app, tool, message)
    if code in {"tool_missing", "tool_not_found", "unknown_tool"} or (
        status == 404 and (lower in {"", "not found", "http 404"} or re.search(r"\bunknown\b.*\btool\b", lower)
                           or "no such tool" in lower or "tool not found" in lower)
    ):
        return _tool_error("tool_missing", app, tool, message)
    if status in (401, 403):
        return _tool_error("auth", app, tool)
    if status == 503 and code in {"no_model", "unavailable"}:
        return _tool_error(code, app, tool, message, status=status)
    if status == 400 and tool == "voice_tts" and not code:
        if "is not an installed speech engine" in lower:
            code = "unknown_engine"
        elif "no text-to-speech engine is installed" in lower:
            code = "tts_not_installed"
    if code and status is not None and 400 <= status < 500:
        return _tool_error(code, app, tool, message, status=status)
    if status == 404:
        return _tool_error("not_found", app, tool, message, status=404)
    if status in (400, 422):
        return _tool_error("invalid_arguments", app, tool, message, status=status)
    return _tool_error("inference_failed", app, tool, message)


NO_HUB = HubClient(None)
