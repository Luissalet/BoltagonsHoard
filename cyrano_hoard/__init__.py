"""Local dictation for the Hoard family."""

import json
import os
from pathlib import Path

__version__ = "0.1.0"
APP_ID = "cyrano"
SERVICE = "cyrano-hoard"
DEFAULT_PORT = 5253
VERSION = "cyrano.dictation/v0"


def display_name() -> str:
    override = os.environ.get("CYRANO_NAME", "").strip()
    if override:
        return override
    manifest = Path(__file__).resolve().parent.parent / "faustus-plugin.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["name"]
