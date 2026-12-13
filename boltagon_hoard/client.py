"""Python client for the versioned dictation service."""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from . import APP_ID, DEFAULT_PORT, LEGACY_APP_ID, SERVICE, VERSION
from .transcription import MAX_AUDIO_BYTES, MIME_SUFFIX


log = logging.getLogger(__name__)


class DictationError(Exception):
    def __init__(self, code: str, message: str, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


def _encode_audio(audio: bytes | str | Path, mime_type: str | None) -> dict[str, str]:
    if isinstance(audio, (str, Path)):
        path = Path(audio)
        mime_type = mime_type or next(
            (name for name, suffix in MIME_SUFFIX.items() if suffix == path.suffix.lower()), None,
        )
        with path.open("rb") as file:
            audio = file.read(MAX_AUDIO_BYTES + 1)
    if not mime_type or not 0 < len(audio) <= MAX_AUDIO_BYTES:
        raise DictationError("invalid_audio", "Choose supported audio between 1 byte and 12 MiB.")
    return {"mime_type": mime_type, "data_base64": base64.b64encode(audio).decode("ascii")}


def _session_path(session_id: str) -> str:
    return "/api/dictation/sessions/" + quote(session_id, safe="")


class DictationClient:
    """Call Boltagon directly or through a local, compatible HTTP proxy."""

    def __init__(self, base_url: str = f"http://127.0.0.1:{DEFAULT_PORT}", *, timeout: float = 70,
                 transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            base_url=base_url, timeout=timeout, transport=transport, trust_env=False,
        )

    def __enter__(self) -> DictationClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = self._http.request(method, path, json=body)
        except httpx.TimeoutException as exc:
            raise DictationError("timeout", "The dictation service did not answer in time.") from exc
        except httpx.RequestError as exc:
            raise DictationError("service_unavailable", "The dictation service is unavailable.") from exc
        try:
            result = response.json()
        except ValueError as exc:
            raise DictationError("invalid_response", "The dictation service returned invalid JSON.", response.status_code) from exc
        if not isinstance(result, dict):
            raise DictationError("invalid_response", "The dictation service returned an invalid object.", response.status_code)
        if not response.is_success:
            detail = result.get("detail")
            if not isinstance(detail, dict):
                detail = result
            raise DictationError(
                detail.get("code", "request_failed"),
                detail.get("message") or detail.get("error") or f"Dictation HTTP {response.status_code}.",
                response.status_code,
            )
        return result

    def health(self) -> dict[str, Any]:
        result = self._request("GET", "/api/health")
        app_id = result.get("id", LEGACY_APP_ID)
        if (app_id not in (APP_ID, LEGACY_APP_ID) or result.get("service") != SERVICE
                or result.get("dictation_version") != VERSION):
            raise DictationError("incompatible_service", "The configured service does not support dictation v0.")
        if app_id == LEGACY_APP_ID:
            log.warning("The dictation endpoint still identifies as %s; use %s", LEGACY_APP_ID, APP_ID)
        return result

    def understand_text(self, text: str, **options: Any) -> dict[str, Any]:
        return self._request("POST", "/api/dictation/understand", {**options, "version": VERSION, "text": text})

    def understand_audio(self, audio: bytes | str | Path, *, mime_type: str | None = None, **options: Any) -> dict[str, Any]:
        return self._request("POST", "/api/dictation/understand",
                             {**options, "version": VERSION, "audio": _encode_audio(audio, mime_type)})

    def transcribe_audio(self, audio: bytes | str | Path, *, mime_type: str | None = None, **options: Any) -> dict[str, Any]:
        return self._request("POST", "/api/speech/transcribe", {**options, "audio": _encode_audio(audio, mime_type)})

    def open_session(self, **options: Any) -> dict[str, Any]:
        return self._request("POST", "/api/dictation/sessions", {**options, "version": VERSION})

    def read_session(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", _session_path(session_id))

    def session_text(self, session_id: str, text: str, **options: Any) -> dict[str, Any]:
        return self._request("POST", _session_path(session_id) + "/turn",
                             {**options, "version": VERSION, "text": text})

    def session_audio(
        self, session_id: str, audio: bytes | str | Path, *, mime_type: str | None = None, **options: Any,
    ) -> dict[str, Any]:
        return self._request("POST", _session_path(session_id) + "/turn",
                             {**options, "version": VERSION, "audio": _encode_audio(audio, mime_type)})

    def fix_fields(self, session_id: str, **options: Any) -> dict[str, Any]:
        return self._request("PATCH", _session_path(session_id) + "/fields", options)

    def cancel_session(self, session_id: str) -> dict[str, Any]:
        return self._request("DELETE", _session_path(session_id))

    def undo_session(self, session_id: str, undo_token: str) -> dict[str, Any]:
        return self._request("POST", _session_path(session_id) + "/undo", {"undo_token": undo_token})
