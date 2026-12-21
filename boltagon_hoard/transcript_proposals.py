"""An agent's corrections of a transcript, kept apart until the person keeps or discards each one."""

from __future__ import annotations

from pathlib import Path

from . import APP_ID
from .hoard_link import fam_proposals
from .hoard_link.agentkit import AppError, call_tool
from .transcripts import TranscriptLibrary

FIELDS = ("text", "speaker", "language", "start_ms", "end_ms")
NAMES = {"text": "texto", "speaker": "hablante", "language": "idioma", "start_ms": "comienzo", "end_ms": "final"}


def clock(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


def load(library: TranscriptLibrary, transcript_id: str) -> dict | None:
    try:
        view = library.view(transcript_id)
    except AppError:
        return None
    return {"title": view["title"], "document": view["document"], "segments": [
        {"id": item["key"], **{name: item.get(name) or (0 if name.endswith("_ms") else "") for name in FIELDS}}
        for item in view["segments"]]}


def apply(library: TranscriptLibrary, ref: fam_proposals.Ref, value) -> str | None:
    parts = ref.parts
    if parts in (("title",), ("document",)):
        library.rename(ref.id, **{parts[0]: value})
    elif parts[:1] == ("segments",) and len(parts) == 2:
        if value is fam_proposals.MISSING:
            library.remove_segment(ref.id, parts[1])
        else:
            library.add_segment(ref.id, {**{name: value.get(name) for name in FIELDS}, "key": parts[1]})
    elif parts[:1] == ("segments",) and len(parts) == 3 and parts[2] in FIELDS:
        library.edit(ref.id, parts[1], **{parts[2]: value})
    else:
        raise AppError("unsupported", "That place of a transcript cannot be changed.")
    return None


def label(doc: dict, path: str) -> str:
    parts = fam_proposals.split_path(path)
    if parts[:1] != ("segments",) or len(parts) < 2:
        return {"title": "Título", "document": "Texto final"}.get(path, path)
    item = next((item for item in doc.get("segments", ()) if item["id"] == parts[1]), None)
    where = f"Frase {clock(item['start_ms'])}" if item else "Frase"
    return f"{where} · {NAMES[parts[2]]}" if len(parts) == 3 and parts[2] in NAMES else where


def transcript_proposals(folder: Path, library: TranscriptLibrary) -> fam_proposals.Proposals:
    proposals = fam_proposals.Proposals(folder, app=APP_ID, ctx=lambda: library, sandbox=lambda _: library.tx())
    proposals.kind("transcript", load=load, apply=apply, label=label, title=lambda _, key: library.view(key)["title"],
                   url=lambda key, _: f"/#/t/{key}")
    return proposals


def rehearse(proposals: fam_proposals.Proposals, tools) -> None:
    proposals.tools(tools, call=lambda _, name, args: call_tool(tools, None, name, args, cap=False),
                    rehearse={"transcript_edit", "transcript_get", "transcript_export"}, covers={"transcripts", "history"})
