"""Compatibility imports for the previous dictation package name."""

import logging

from boltagon_hoard import APP_ID, DEFAULT_PORT, SERVICE, VERSION, __version__, display_name, manifest_path

__all__ = ["APP_ID", "DEFAULT_PORT", "SERVICE", "VERSION", "__version__", "display_name", "manifest_path"]

logging.getLogger(__name__).warning("cyrano_hoard is deprecated; use boltagon_hoard")
