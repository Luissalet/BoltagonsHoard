"""Expose the running dictation service via the family MCP transport."""

from pathlib import Path

from . import APP_ID, DEFAULT_PORT, SERVICE, display_name
from .hoard_link.bridge import CatalogBridge


def main() -> int:
    CatalogBridge(
        app=APP_ID, service=SERVICE, package="cyrano_hoard", default_port=DEFAULT_PORT,
        data_dir_env="CYRANO_DATA_DIR", title=display_name(), root=Path(__file__).resolve().parent.parent, autostart=False,
    ).run_bridge()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
