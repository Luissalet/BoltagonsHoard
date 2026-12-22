"""What Boltagon has for the rest of the family: transcripts with their recording, readings to listen to, and voices of characters."""

from __future__ import annotations

from pathlib import Path

from . import APP_ID
from .character_voices import CharacterVoices
from .hoard_link import fam_materials as fm
from .hoard_link.agentkit import AppError
from .hoard_link.media.ffmpeg import FFmpeg
from .listening import ListeningLibrary
from .reading_voices import catalogue
from .transcripts import TranscriptLibrary

SOUND = {"audio/wav": ".wav", "audio/mp3": ".mp3", "audio/ogg": ".ogg"}
TEXTS = {"text/markdown": "md", "text/plain": "txt", "text/srt": "srt", "text/vtt": "vtt"}


def clock(ms: int | None) -> str:
    total = round((ms or 0) / 1000)
    hours, minutes, seconds = total // 3600, total // 60 % 60, total % 60
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def followed(block: dict, lines: list[dict], chapters: list[dict] = ()) -> dict:
    """Sound whose words can be followed: a line is lit while it is heard, and it can be jumped to."""
    told = [{"at": round(item["start_ms"] / 1000, 2), "to": round(item["end_ms"] / 1000, 2),
             **({"who": item["speaker"]} if item.get("speaker") else {}), "text": item["text"]}
            for item in lines if item.get("end_ms") and item["end_ms"] > item.get("start_ms", 0)]
    marks = [{"at": round(item["start_ms"] / 1000, 2), "title": item["title"]} for item in chapters if item.get("title")]
    return {**block, **({"lines": told} if told else {}), **({"chapters": marks} if marks else {})}


def install(app, transcripts: TranscriptLibrary, listening: ListeningLibrary, characters: CharacterVoices):
    def recorded(info: dict) -> list[str]:
        """The formats a transcript can be exported to: only the ones with sound when it has a recording."""
        texts = list(TEXTS) if info["segments_count"] else ["text/markdown", "text/plain"]
        return [*texts, *(SOUND if info["media"] and FFmpeg().available() else ("audio/wav",) if (info["media"] or {}).get("mime") == "audio/wav" else ())]

    def transcript_row(info: dict) -> dict:
        people = info.get("speakers") or []
        summary = " · ".join(part for part in (
            clock(info["duration_ms"]) if info["duration_ms"] else "", ", ".join(people[:4]), info["excerpt"]) if part)
        return fm.thing("transcript", info["id"], info["title"], updated=info["updated_at"], created=info["created_at"],
                        revision=f"r{info['revision']}", summary=summary, formats=recorded(info), matched=True)

    def reading_row(info: dict) -> dict:
        source = info["source"] or {}
        summary = " · ".join(part for part in (clock(info["duration_ms"]) if info["duration_ms"] else "", info["voice_name"],
                                               info["excerpt"]) if part)
        ready = ["audio/m4a", "text/markdown", "text/plain", "text/srt"] if info["kind"] == "sound" else None
        return fm.thing("reading", info["id"], info["title"], updated=info["updated_at"], created=info["created_at"],
                        revision=f"r{info['revision']}", summary=summary, matched=True,
                        formats=ready if info["state"] == "done" else ["text/markdown", "text/plain"],
                        **({"made_from": source["uri"]} if source.get("uri") else {}))

    def voice_row(info: dict) -> dict:
        moment = (info["at"] or {}).get("label") or {}
        summary = ", ".join(part for part in (info["voice_name"], moment.get("es")) if part)
        return fm.thing("voice", info["id"], info["name"], updated=info["updated_at"], created=info["created_at"],
                        revision=f"r{info['revision']}", summary=summary, matched=True, **({"made_from": info["character"]} if info["character"] else {}))

    def things(q: fm.Query) -> list[dict]:
        rows: list[dict] = []
        if q.id:
            for kind, library, row in (("transcript", transcripts, transcript_row), ("reading", listening, reading_row),
                                       ("voice", characters, voice_row)):
                if q.wants(kind):
                    try:
                        rows.append(row(library.view(q.id)))
                    except AppError:
                        continue
            return rows
        if q.wants("transcript"):
            rows += [transcript_row(item) for item in transcripts.listing(q.text, q.limit)["items"] if item["status"] == "done"]
        if q.wants("reading"):
            rows += [reading_row(item) for item in listening.listing(q.text, q.limit)["items"]]
        if q.wants("voice"):
            rows += [voice_row(item) for item in characters.listing(q.text, limit=q.limit)["items"]]
        return rows

    def preview(ref: fm.Ref) -> list[dict] | None:
        try:
            if ref.kind == "transcript":
                view = transcripts.view(ref.id)
                blocks = []
                try:
                    path, media = transcripts.media_file(ref.id)
                    sound = fm.video(path, seconds=(view["duration_ms"] or 0) / 1000) if media["mime"].startswith("video/") else fm.audio(path)
                    blocks.append(followed(sound, view["segments"]))
                except AppError:
                    pass
                text = view["document"] or transcripts.export(ref.id, "txt")[0]
                return [*blocks, *([fm.text(text)] if text.strip() else [])]
            if ref.kind == "reading":
                view = listening.view(ref.id, text=True)
                names = {"a": view["voice_name"], "b": catalogue()[view["voice_b"]].name} if view["kind"] == "talk" else {}
                for line in view["lines"]:
                    if line.get("speaker"):
                        line["speaker"] = names.get(line["speaker"], line["speaker"])
                sound = [followed(fm.audio(listening.audio(ref.id), seconds=view["duration_ms"] / 1000), view["lines"], view["chapters"])] if view["state"] == "done" else []
                return [*sound, fm.text(view["text"], format="markdown")]
            if ref.kind == "voice":
                view = characters.view(ref.id)
                try:
                    sound = [fm.audio(characters.sound(ref.id, wait_ms=20_000))]
                except AppError:
                    sound = []
                return [*sound, fm.text(view["sample"])]
        except AppError:
            return None
        return None

    def material(ref: fm.Ref, wanted: str):
        try:
            if ref.kind == "transcript":
                if wanted in TEXTS:
                    return fm.content(transcripts.export(ref.id, TEXTS[wanted])[0])
                path, media = transcripts.media_file(ref.id)
                return fm.file(sound_as(path, transcripts.folder / "sound", ref.id, wanted), name=Path(media["name"]).stem + SOUND[wanted])
            if ref.kind == "reading":
                kind = {"audio/m4a": "m4a" if listening.audio(ref.id).suffix != ".wav" else "m4b", "audio/ogg": "opus"}.get(wanted) or TEXTS.get(wanted) or wanted.partition("/")[2]
                content, name, _ = listening.file(ref.id, kind)
                return fm.file(content, name=name) if isinstance(content, Path) else fm.content(content)
            if ref.kind == "voice":
                if wanted == "voice/json":
                    return fm.content(characters.view(ref.id))
                return fm.file(characters.sound(ref.id), name=f"{characters.view(ref.id)['name']}.wav")
        except AppError:
            return None
        return None

    return fm.install_fastapi(app, APP_ID, things=things, preview=preview, material=material)


def sound_as(source: Path, folder: Path, name: str, wanted: str) -> Path:
    """The sound of a recording in the format that was asked for. A copy is made once per version of the recording."""
    suffix = SOUND[wanted]
    if source.suffix.lower() == suffix:
        return source
    info = source.stat()
    target = folder / f"{name}-{info.st_size:x}-{int(info.st_mtime):x}{suffix}"
    if not target.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        partial = target.with_name("part-" + target.name)
        codec = {".wav": ["-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le"], ".mp3": ["-c:a", "libmp3lame", "-b:a", "128k"],
                 ".ogg": ["-c:a", "libopus", "-b:a", "48k", "-f", "ogg"]}[suffix]
        FFmpeg().run(["-i", str(source), "-vn", "-map", "0:a:0", *codec, str(partial)])
        partial.replace(target)
        for old in folder.glob(f"{name}-*{suffix}"):
            if old != target:
                old.unlink(missing_ok=True)
    return target
