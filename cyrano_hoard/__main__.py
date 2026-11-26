"""Run the local voice service on loopback."""

from . import DEFAULT_PORT, SERVICE, display_name
from .hoard_link.service import run_main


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
    return run_main(
        service=SERVICE, package="cyrano_hoard", default_port=DEFAULT_PORT,
        app_factory="cyrano_hoard.main:create_app", data_dir_env="CYRANO_DATA_DIR",
        port_env="CYRANO_PORT", open_browser_default=False, title=display_name(), serve=_serve,
    )


if __name__ == "__main__":
    raise SystemExit(main())
