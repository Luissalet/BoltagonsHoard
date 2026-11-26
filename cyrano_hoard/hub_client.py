"""Explicit access to the Hub for Boltagon's resident engines."""

from __future__ import annotations

from dataclasses import dataclass

from .hoard_link import fam_media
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

    def transcribe(self, path: str, **options):
        if not self.available:
            return {"ok": False, "kind": "no_hub"}
        return fam_media.transcribe(path, **options)

    def cancel_transcription(self, job_id: str):
        if self.available:
            return fam_media.transcribe_cancel(job_id)


NO_HUB = HubClient(None)
