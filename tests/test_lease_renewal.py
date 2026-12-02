"""Renewal of a GPU lease: which 404 means the hub reaped it."""
import asyncio
import threading

import pytest

from boltagon_hoard.hoard_link.lease import Lease


def _granted(monkeypatch):
    lease = Lease(1024, "synthetic", autostart=False)
    lease.lease_id, lease.via, lease.state = "L1", "hub", "granted"
    monkeypatch.setattr(lease, "_renew_every", lambda: 0.01)
    return lease


CASES = [
    ({"ok": False, "error": "not found"}, "granted", True),  # a 404 that is not the hub's answer for this lease
    ({"ok": False, "error": "unknown or expired lease", "lease_id": "L1"}, "lost", False),  # reaped by the hub
]


@pytest.mark.parametrize("reply, state, released", CASES, ids=["other-404", "reaped"])
def test_a_renewal_404_is_lost_only_when_the_hub_names_the_lease(monkeypatch, reply, state, released):
    lease = _granted(monkeypatch)
    posts, renewed = [], threading.Event()

    def post(path, body, timeout=None):
        posts.append(path)
        if path.endswith("/renew"):
            renewed.set()
            return 404, reply
        return 200, {"ok": True}

    monkeypatch.setattr(lease, "_post", post)
    lease._start_renewer_thread()
    assert renewed.wait(3)
    lease._thread.join(3)
    assert lease.state == state
    lease.release()
    assert ("/api/lease/release" in posts) is released


@pytest.mark.parametrize("reply, state, released", CASES, ids=["other-404", "reaped"])
def test_an_async_renewal_404_is_lost_only_when_the_hub_names_the_lease(monkeypatch, reply, state, released):
    lease = _granted(monkeypatch)
    posts = []

    async def apost(path, body, timeout=None):
        posts.append(path)
        if path.endswith("/renew"):
            return 404, reply
        return 200, {"ok": True}

    monkeypatch.setattr(lease, "_apost", apost)

    async def run():
        await asyncio.wait_for(lease._arenew_loop(), 3)
        assert lease.state == state
        await lease.arelease()

    asyncio.run(run())
    assert ("/api/lease/release" in posts) is released