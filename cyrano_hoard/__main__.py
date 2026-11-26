"""Run the local voice service on loopback."""

from . import DEFAULT_PORT, SERVICE, display_name
from .hoard_link._hubclient import hub_url
from .hoard_link.service import run_main
from .hub_client import HubClient


def _serve(app, *, host: str, port: int) -> None:
    import uvicorn

    class LocalServer(uvicorn.Server):
        def handle_exit(self, sig, frame):
            # End pending streams before the server waits for them to finish.
            app.state.request_voice_close(force=self.should_exit)
            super().handle_exit(sig, frame)

    config = uvicorn.Config(app, host=host, port=port, log_level="warning", log_config=None)
    LocalServer(config).run()


def main() -> int:
    from .main import create_app

    def production_app(port: int):
        return create_app(port=port, hub_client=HubClient(hub_url()))

    return run_main(
        service=SERVICE, package="cyrano_hoard", default_port=DEFAULT_PORT,
        app_factory=production_app, data_dir_env="CYRANO_DATA_DIR",
        port_env="CYRANO_PORT", open_browser_default=False, title=display_name(), serve=_serve,
    )


if __name__ == "__main__":
    raise SystemExit(main())
