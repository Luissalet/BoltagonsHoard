"""Who is speaking: voices told apart in a call or a recording, and the people already known by their voice."""

from .api import speaker_entry_points
from .service import VERSION, Speakers

__all__ = ["VERSION", "Speakers", "speaker_entry_points"]
