"""Expose the running dictation service via the family MCP transport."""

from pathlib import Path

from . import APP_ID, DEFAULT_PORT, SERVICE, display_name
from .hoard_link.bridge import CatalogBridge


class _DisplayNameBridge(CatalogBridge):
    def build_server(self):
        server = super().build_server()
        # The SDK uses this separate protocol name for the label presented to clients.
        server._mcp_server.name = self.title
        return server


def main() -> int:
    _DisplayNameBridge(
        app=APP_ID, service=SERVICE, package="cyrano_hoard", default_port=DEFAULT_PORT,
        data_dir_env="CYRANO_DATA_DIR", title=display_name(), root=Path(__file__).resolve().parent.parent, autostart=False,
    ).run_bridge()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
