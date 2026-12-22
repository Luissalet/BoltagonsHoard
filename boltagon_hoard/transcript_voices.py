"""Who says each phrase of a kept transcript. The voices are told apart by ``speakers``; here they are written into the
phrases as one change that can be undone, and a likely name waits beside them until the person says yes."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from fastapi import APIRouter
from pydantic import Field

from .hoard_link.agentkit import AppError, Tool, ann
from .hoard_link.atomic import write_text_atomic
from .speakers import Speakers
from .transcripts import ACTIVE, TranscriptLibrary, problem
from .transcripts_api import Model, TranscriptId

log = logging.getLogger(__name__)
#: A voice nobody has named, in either language of the page.
UNNAMED = re.compile(r"(?:Voz|Voice) \d+$")


class TranscriptVoices:
    def __init__(self, folder: Path, library: TranscriptLibrary, speakers: Speakers):
        self.folder, self.library, self.speakers = Path(folder), library, speakers
        self._lock = Lock()
        self._working: dict[str, str] = {}      # transcript -> conversation in the engine
        self._failed: dict[str, dict] = {}

    def _file(self, transcript_id: str) -> Path:
        return self.folder / f"{re.sub(r'[^A-Za-z0-9_-]', '', transcript_id)}.json"

    def _kept(self, transcript_id: str) -> dict:
        try:
            return json.loads(self._file(transcript_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _keep(self, transcript_id: str, value: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        write_text_atomic(self._file(transcript_id), json.dumps(value, ensure_ascii=False))

    def view(self, transcript_id: str) -> dict:
        data = self.library.view(transcript_id)
        talk = self._working.get(transcript_id)
        kept = {} if talk else self._kept(transcript_id)
        progress = 0.0
        if talk:
            try:
                progress = self.speakers.get(talk).progress
            except AppError:
                pass
        said = {item.get("speaker") for item in data["segments"]}
        return {"transcript_id": transcript_id, "state": "working" if talk else "done" if kept else "failed" if transcript_id in self._failed else "none",
                "progress": progress, "error": self._failed.get(transcript_id), "installed": self.speakers.networks.installed,
                "can": bool(data["media"] and data["segments"]) and data["status"] not in ACTIVE,
                "voices": [voice for voice in kept.get("voices", []) if voice["label"] in said]}

    # ------------------------------------------------------------------ the work
    def separate(self, transcript_id: str, label: str = "Voz") -> dict:
        path, _ = self.library.media_file(transcript_id)
        data = self.library.view(transcript_id, words=True)
        if not data["segments"] or data["status"] in ACTIVE:
            raise problem("transcript_busy", "Wait for the transcription to finish.", "Espera a que termine la transcripción.", 409)
        with self._lock:
            if transcript_id not in self._working:
                lines = [{"id": item["key"], "start_s": item["start_ms"] / 1000, "end_s": item["end_ms"] / 1000, "text": item["text"], "words": [
                    {"word": word["word"], "start_s": word["start_ms"] / 1000, "end_s": word["end_ms"] / 1000} for word in item["words"]]} for item in data["segments"]]
                talk = self.speakers.recording(path, lines=lines, language=data["language"] or "auto", title=data["title"], source=f"boltagon/{transcript_id}")
                self._working[transcript_id] = talk["id"]
                self._failed.pop(transcript_id, None)
                Thread(target=self._finish, args=(transcript_id, talk["id"], data, label), name="boltagon-transcript-voices", daemon=True).start()
        return self.view(transcript_id)

    def _finish(self, transcript_id: str, talk: str, data: dict, label: str) -> None:
        try:
            self.speakers.get(talk).finished.wait()
            result = self.speakers.view(talk)
            if result["state"] != "done":
                raise problem("speakers_failed", result.get("error") or "The voices could not be told apart.", result.get("error_es") or "No se han podido separar las voces.")
            self._write(transcript_id, talk, data, result, label)
        except AppError as exc:
            self._failed[transcript_id] = {"message": exc.message, "message_es": (exc.details.get("details") or {}).get("message_es")}
        except Exception as exc:  # noqa: BLE001 - the transcript stays as it was and the page says so
            log.exception("The voices of a transcript could not be written")
            self._failed[transcript_id] = {"message": f"{type(exc).__name__}: {exc}"[:200], "message_es": "No se han podido separar las voces."}
        finally:
            self._working.pop(transcript_id, None)

    def _write(self, transcript_id: str, talk: str, data: dict, result: dict, label: str) -> None:
        parts = {row["id"]: [part for part in row["parts"] if part.get("text")] for row in result["lines"]}
        given: dict[str, dict[str, float]] = {}      # a phrase that already had a name says whose voice it is
        for item in data["segments"]:
            for part in parts[item["key"]] if item.get("speaker") and not UNNAMED.match(item["speaker"]) else []:
                if part["voice"]:
                    names = given.setdefault(part["voice"], {})
                    names[item["speaker"]] = names.get(item["speaker"], 0.0) + part["end_s"] - part["start_s"]
        voices, labels = [], {}
        for voice in result["voices"]:
            names = given.get(voice["id"])
            labels[voice["id"]] = max(names, key=names.get) if names else f"{label} {1 + sum(UNNAMED.match(name) is not None for name in labels.values())}"
            voices.append({"label": labels[voice["id"]], "voice": voice["id"], "seconds": voice["seconds"],
                           **({"maybe": {key: voice[key] for key in ("name", "uri", "confidence")}} if voice["name"] and not names else {})})
        phrases = []
        for item in data["segments"]:
            pieces, first = parts[item["key"]], 0
            if item.get("speaker") and not UNNAMED.match(item["speaker"]) or not any(piece["voice"] for piece in pieces):
                phrases.append(item)
                continue
            aligned = len(item["words"]) == len(item["text"].split())
            for index, piece in enumerate(pieces):
                count = len(piece["text"].split())
                phrases.append({**item, "key": item["key"] if not index else uuid4().hex[:8], "text": piece["text"], "speaker": labels.get(piece["voice"], ""),
                                "start_ms": round(1000 * piece["start_s"]), "end_ms": max(round(1000 * piece["end_s"]), round(1000 * piece["start_s"]) + 1),
                                "words": item["words"][first:first + count] if aligned else []})
                first += count
        self.library.replace_segments(transcript_id, phrases, data["revision"])
        self._keep(transcript_id, {"talk": talk, "voices": voices})
        for voice, names in given.items():
            self._remember(talk, voice, max(names, key=names.get), None, transcript_id)

    # ------------------------------------------------------------------ names
    def name(self, transcript_id: str, speaker: str, name: str, *, uri: str | None = None, remember: bool = True) -> dict:
        """A name for a voice in the whole transcript. Its print is kept with it, so that it is known next time."""
        name = " ".join(name.split())
        result = self.library.replace_text(transcript_id, speaker, name, speaker=True)
        kept = self._kept(transcript_id)
        voice = next((item for item in kept.get("voices", []) if item["label"] == speaker), None)
        if voice is not None:
            maybe = voice.pop("maybe", None) or {}
            voice["label"] = name
            self._keep(transcript_id, kept)
            if remember and name and not UNNAMED.match(name):
                self._remember(kept["talk"], voice["voice"], name, uri or (maybe.get("uri") if maybe.get("name") == name else None), transcript_id)
        return result

    def _remember(self, talk: str, voice: str, name: str, uri: str | None, transcript_id: str) -> None:
        try:
            item = self.speakers.get(talk)
        except AppError:
            return                              # hours later its sound is gone; the name stays in the transcript
        if voice in item.talk.voices:
            item.talk.name(voice, name, uri=uri, source=f"boltagon/{transcript_id}")

    def refuse(self, transcript_id: str, speaker: str) -> dict:
        kept = self._kept(transcript_id)
        voice = next((item for item in kept.get("voices", []) if item["label"] == speaker and "maybe" in item), None)
        if voice is None:
            raise problem("voice_missing", "Nobody has been proposed for that voice.", "A esa voz no se le ha propuesto nadie.", 404)
        voice.pop("maybe")
        self._keep(transcript_id, kept)
        try:
            self.speakers.get(kept["talk"]).talk.refuse(voice["voice"])
        except (AppError, KeyError):
            pass
        return self.view(transcript_id)


class SeparateVoices(Model):
    label: str = Field("Voz", pattern="^(Voz|Voice)$", description="How the voices without a name are called: Voz or Voice")


class NameVoice(Model):
    speaker: str = Field(min_length=1, max_length=80)
    name: str = Field("", max_length=80)
    uri: str | None = Field(None, max_length=400, pattern=r"^hoard://")
    remember: bool = True


class TranscriptVoicesArgs(NameVoice):
    transcript_id: str = TranscriptId
    speaker: str = Field("", max_length=80, description="A voice as the transcript calls it, to give it a name")
    not_person: bool = Field(False, description="The name proposed for that voice is wrong")
    separate: bool = Field(False, description="Tell the voices apart now")
    wait_s: float = Field(60, ge=0, le=110)


def transcript_voice_entry_points(voices: TranscriptVoices) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/transcripts/{transcript_id}/voices")

    @router.get("")
    def view(transcript_id: str):
        return voices.view(transcript_id)

    @router.post("", status_code=202)
    def separate(transcript_id: str, args: SeparateVoices):
        return voices.separate(transcript_id, args.label)

    @router.post("/name")
    def name(transcript_id: str, args: NameVoice):
        return {**voices.name(transcript_id, args.speaker, args.name, uri=args.uri, remember=args.remember), "voices": voices.view(transcript_id)}

    @router.post("/refuse")
    def refuse(transcript_id: str, args: NameVoice):
        return voices.refuse(transcript_id, args.speaker)

    def tool(_, args: TranscriptVoicesArgs) -> dict:
        if args.speaker and args.not_person:
            return voices.refuse(args.transcript_id, args.speaker)
        if args.speaker:
            voices.name(args.transcript_id, args.speaker, args.name, uri=args.uri, remember=args.remember)
            return voices.view(args.transcript_id)
        if args.separate:
            voices.separate(args.transcript_id)
            talk = voices._working.get(args.transcript_id)
            if talk and args.wait_s:
                voices.speakers.get(talk).finished.wait(args.wait_s)
        return voices.view(args.transcript_id)

    return router, (
        Tool("transcript_voices", "Tell the voices of a kept recording apart, see who each may be and give them their name / Separar las voces de una "
             "transcripción y poner nombre a quien habla. Phrases become «Voz 1», «Voz 2»…, cut where people change. `maybe` is a guess with its "
             "confidence: ask the person, never state it. A name given once is remembered for other recordings and calls. transcript_edit undo puts it back.",
             TranscriptVoicesArgs, ann(), tool, timeout_s=120, capped=False),
    )
