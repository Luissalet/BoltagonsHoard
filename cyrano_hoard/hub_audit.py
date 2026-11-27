"""Per-app health and audit delivery for the shared agent router."""

from __future__ import annotations

import os
from threading import Thread
from typing import Any

from .hoard_link import __version__ as link_version
from .hoard_link._hubclient import fetch
from .hoard_link.family import FAMILY_VERSION
from .hub_client import HubClient


def env_enabled(name: str) -> bool:
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "no", "off")


class HubAudit:
    def __init__(self, app_id: str, hub: HubClient, token: str) -> None:
        self.app_id = app_id
        self.url = hub.url.rstrip("/") if hub.available else None
        self.token = token
        self.enabled = self.url is not None and env_enabled("HOARD_EVENTS")

    def health(self) -> dict[str, Any]:
        return {"version": link_version, "family": FAMILY_VERSION, "events": self.enabled,
                "app": self.app_id, "hub": self.url or "no_hub"}

    def record_call(
        self, tool: str, ok: bool, ms: int, *, caller: str = "", error: str = "", session: str = "",
    ) -> None:
        if not self.enabled:
            return
        data = {"tool": tool, "ok": ok, "ms": ms}
        for name, value, limit in (("caller", caller, 80), ("session", session, 120), ("error", error, 200)):
            if value:
                data[name] = value[:limit]
        Thread(
            target=fetch, args=(self.url + "/api/events", {"type": "agent.call", "source": self.app_id, "data": data}),
            kwargs={"timeout": 3, "headers": {"Authorization": f"Bearer {self.token}"}},
            name="hoard-family-emit", daemon=True,
        ).start()
