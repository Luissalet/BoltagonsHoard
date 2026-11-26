"""Explicit access to the Hub for Boltagon's resident engines and voice tools."""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Any

from .hoard_link._hubclient import fetch_detailed
from .hoard_link.agentkit import AppError
from .hoard_link.lease import lease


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

    def call_app(self, app: str, tool: str, arguments: dict[str, Any], *, token: str, timeout_s: float) -> dict:
        if not self.available:
            raise AppError("no_hub", "No Hub configured / Sin Hub", status=503)
        status, response, reason = fetch_detailed(
            f"{self.url.rstrip('/')}/api/apps/{app}/call",
            {"tool": tool, "arguments": arguments, "timeout_s": timeout_s},
            headers={"Authorization": f"Bearer {token}"}, timeout=timeout_s + 3,
        )
        if status is None:
            code = "timeout" if reason == "timeout" else "hub_down"
            raise _tool_error(code, app, tool)
        if not isinstance(response, dict):
            raise _tool_error("invalid_provider_response", app, tool)
        if response.get("ok") is True and 200 <= status < 300:
            result = response.get("result")
            if isinstance(result, dict):
                return result
            raise _tool_error("invalid_provider_response", app, tool)

        provider_status = response.get("status", status)
        error = response.get("error") or response.get("result") or response
        report = error.get("detail", error) if isinstance(error, dict) else {}
        if not isinstance(report, dict):
            report = {}
        message = report.get("message")
        code = report.get("code") or response.get("code") or (report.get("error") if message else "")
        message = message or report.get("error") or (error if isinstance(error, str) else "")
        raise _provider_error(
            app, tool, provider_status if isinstance(provider_status, int) else None,
            code if isinstance(code, str) else "", str(message),
        )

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
            return {"ok": False, "kind": exc.code, "job_id": job_id, "still_running": job_id is not None}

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


def _tool_error(code: str, app: str, tool: str, message: str = "", *, status: int | None = None) -> AppError:
    http_status = {
        "timeout": 504, "hub_down": 503, "app_down": 503, "app_missing": 503,
        "tool_missing": 404, "auth": 502,
    }.get(code, 502)
    details: dict[str, Any] = {"provider": app, "kind": code}
    if code == "timeout" and tool in {"transcribe_file", "voice_tts"}:
        details["outcome_unknown"] = True
    return AppError(code, message or f"{app}.{tool}: {code}", status=status or http_status,
                    details={**details, "details": details})


def _provider_error(app: str, tool: str, status: int | None, code: str, message: str) -> AppError:
    lower = message.lower()
    if status in (408, 504) or code in {"timeout", "app_timeout"} or (status is None and "timed out" in lower):
        return _tool_error("timeout", app, tool, message)
    if code in {"unknown_app", "app_missing"} or (status == 404 and "unknown app" in lower):
        return _tool_error("app_missing", app, tool, message)
    if code in {"app_down", "app_not_running", "not_running", "offline"} or status is None or (
        status in (502, 503) and any(mark in lower for mark in ("not running", "unreachable", "connection refused"))
    ):
        return _tool_error("app_down", app, tool, message)
    if code in {"tool_missing", "tool_not_found", "unknown_tool"} or (
        status == 404 and (lower in {"", "not found", "http 404"} or "unknown tool" in lower
                           or "no such tool" in lower or "tool not found" in lower)
    ):
        return _tool_error("tool_missing", app, tool, message)
    if status in (401, 403):
        return _tool_error("auth", app, tool)
    if status == 503 and code in {"no_model", "unavailable"}:
        return _tool_error(code, app, tool, message, status=status)
    if code and status is not None and 400 <= status < 500:
        return _tool_error(code, app, tool, message, status=status)
    if status == 404:
        return _tool_error("not_found", app, tool, message, status=404)
    if status in (400, 422):
        return _tool_error("invalid_arguments", app, tool, message, status=status)
    return _tool_error("inference_failed", app, tool, message)


NO_HUB = HubClient(None)
