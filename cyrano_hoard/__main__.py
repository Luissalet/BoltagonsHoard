"""Run the dictation service on loopback."""

from . import DEFAULT_PORT, SERVICE, display_name
from .hoard_link.service import run_main


def main() -> int:
    return run_main(
        service=SERVICE, package="cyrano_hoard", default_port=DEFAULT_PORT,
        app_factory="cyrano_hoard.main:create_app", data_dir_env="CYRANO_DATA_DIR",
        port_env="CYRANO_PORT", open_browser_default=False, title=display_name(),
    )


if __name__ == "__main__":
    raise SystemExit(main())
