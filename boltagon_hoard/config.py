"""Settings shared by the application and its local bridge."""

import logging
import os

log = logging.getLogger(__name__)


def setting(name: str, default: str | None = "") -> str:
    key = f"BOLTAGON_{name}"
    if key in os.environ:
        return os.environ[key]
    alias = f"CYRANO_{name}"
    if alias in os.environ:
        log.warning("%s is deprecated; use %s", alias, key)
        return os.environ[alias]
    return default


def forward_legacy_settings(*names: str) -> None:
    """Supply the canonical environment keys expected by Hoard Link."""
    for name in names:
        key = f"BOLTAGON_{name}"
        if key not in os.environ and f"CYRANO_{name}" in os.environ:
            os.environ[key] = setting(name)
