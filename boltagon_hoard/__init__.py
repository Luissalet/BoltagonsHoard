"""Local dictation for the Hoard family."""

import json
import sysconfig
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

__version__ = "0.1.0"
APP_ID = "boltagon"
LEGACY_APP_ID = "cyrano"
# Existing health probes and v0 clients match this service discriminator.
SERVICE = "cyrano-hoard"
DEFAULT_PORT = 5253
VERSION = "cyrano.dictation/v0"


def manifest_path() -> Path:
    prefix = Path(__file__).resolve().parent.parent
    share_path = Path("share/boltagon-hoard/faustus-plugin.json")
    for candidate in (prefix / "faustus-plugin.json", prefix / share_path):
        if candidate.is_file():
            return candidate
    try:
        package = distribution("boltagon-hoard")
    except PackageNotFoundError:
        package = None
    if package and package.files:
        for entry in package.files:
            if entry.name == "faustus-plugin.json" and entry.parent.name == "boltagon-hoard":
                installed = Path(package.locate_file(entry))
                if installed.is_file():
                    return installed
    return Path(sysconfig.get_path("data")) / share_path


def display_name() -> str:
    return json.loads(manifest_path().read_text(encoding="utf-8"))["name"]
