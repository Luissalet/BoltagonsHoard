"""Read the locally published revision. Paths, prompts and vectors never travel through the API."""

import json
import math
from pathlib import Path
import re

from .config import setting


def artifact(kind, profile=None):
    root = setting("LEARNING_DIR")
    if not root:
        return None
    try:
        index = json.loads((Path(root) / "active.json").read_text(encoding="utf-8"))
        record = index[kind]
        if kind == "voice" and (not profile or record["profile"] != profile):
            return None
        revision = record["id"]
        if not re.fullmatch("[a-f0-9]{32}", revision):
            return None
        directory = Path(root) / revision
        if directory.is_symlink() or directory.resolve().parent != Path(root).resolve():
            return None
        if kind == "asr":
            return directory if all((directory / f).is_file() for f in ("model.bin", "config.json",
                "tokenizer.json", "preprocessor_config.json")) else None
        path = directory / "speaker.json"
        if path.is_file() and path.stat().st_size <= 200_000:
            return path
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return None


def voice_revision(reference):
    path = artifact("voice", reference.profile_id)
    return "/speaker-" + path.parent.name if path else ""


def prompt_options(model, reference, wav, transcript):
    if reference is None:
        return {}
    path = artifact("voice", reference.profile_id)
    if path:
        try:
            speaker = json.loads(path.read_text(encoding="utf-8"))
            vector = speaker["vector"]
            if (speaker["profile"] != reference.profile_id or not isinstance(vector, list)
                    or not vector or not all(math.isfinite(x) and abs(x) < 1000 for x in vector)):
                return {}
            # Copy the dictionary. The cached grant-bound ICL prompt remains pristine for rollback.
            prompt, _, _ = model._resolve_voice_clone_prompt_from_reference(
                [None], wav, transcript, False, True)
            source = prompt["ref_spk_embedding"][0]
            if len(vector) == source.numel():
                value = source.new_tensor(vector).reshape_as(source)
                return {"voice_clone_prompt": {**prompt, "ref_spk_embedding": [value]}}
        except (OSError, KeyError, TypeError, IndexError, ValueError, AttributeError, RuntimeError, OverflowError):
            pass
    return {}
