"""Run the local voice service on loopback."""

import logging
import sys

from . import APP_ID, DEFAULT_PORT, SERVICE, display_name
from .config import forward_legacy_settings, setting
from .hoard_link import family
from .hoard_link._hubclient import hub_url
from .hoard_link.service import run_main
from .hub_client import HubClient


log = logging.getLogger(__name__)
_WINDOWS_PRIORITIES = {"normal": 0x0020, "above-normal": 0x8000}


def _windows_set_priority(priority: int) -> None:
    from ctypes import WinDLL, WinError
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    kernel32 = WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = HANDLE
    kernel32.SetPriorityClass.argtypes = (HANDLE, DWORD)
    kernel32.SetPriorityClass.restype = BOOL
    if not kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), priority):
        raise WinError()


def _configure_cpu_priority() -> None:
    if sys.platform != "win32":
        return
    configured = setting("CPU_PRIORITY", "above-normal").strip().lower()
    if configured == "inherit":
        return
    priority = _WINDOWS_PRIORITIES.get(configured)
    if priority is None:
        log.warning("Ignoring unknown BOLTAGON_CPU_PRIORITY value; keeping the inherited priority")
        return
    try:
        _windows_set_priority(priority)
    except OSError:
        log.warning("Could not set Boltagon CPU priority to %s", configured, exc_info=True)


def _serve(app, *, host: str, port: int) -> None:
    import uvicorn

    _configure_cpu_priority()

    class LocalServer(uvicorn.Server):
        def handle_exit(self, sig, frame):
            # End pending streams before the server waits for them to finish.
            app.state.request_voice_close(force=self.should_exit)
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        app, host=host, port=port, log_level="warning", log_config=None,
        ws_max_size=256 * 1024, ws_max_queue=8,
    )
    LocalServer(config).run()


def main() -> int:
    forward_legacy_settings("DATA_DIR", "PORT")
    from .main import create_app

    def production_app(port: int):
        hub = hub_url()
        app = create_app(port=port, hub_client=HubClient(hub))
        # The tray, the look and the conversions of the page reach the Hub with this app's own token.
        family.configure(APP_ID, str(app.state.data_folder), hub=hub)
        return app

    return run_main(
        service=SERVICE, package="boltagon_hoard", default_port=DEFAULT_PORT,
        app_factory=production_app, data_dir_env="BOLTAGON_DATA_DIR",
        port_env="BOLTAGON_PORT", open_browser_default=False, title=display_name(), serve=_serve,
    )


if __name__ == "__main__":
    raise SystemExit(main())
