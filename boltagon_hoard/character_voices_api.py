"""HTTP routes and agent tools of the voices of the characters of a world."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import Field

from .character_voices import CharacterVoices
from .hoard_link.agentkit import Tool, ann
from .listening_api import Speed, Voiced
from .reading_api import Delivery
from .transcripts_api import Model

VoiceId = Annotated[str, Field(min_length=1, max_length=64)]


class VoiceFromCharacter(Voiced):
    character: dict[str, Any] = Field(description="The card (character/json): name, sex, age, personality, speech, quotes and traits by part.")
    source: str | None = Field(None, max_length=2000, description="Address of the character, hoard://writer/character/…")
    voice: str | None = Field(None, max_length=40, description="Voice id from reading_voices. Without it, the one that fits the card.")
    sample: str | None = Field(None, max_length=500, description="The phrase to hear them with. By default, one of their quotes.")
    speed: Speed = 1.0
    delivery: Delivery = "neutral"


class CharacterVoicesList(Model):
    query: str = Field("", max_length=200)
    character: str | None = Field(None, max_length=2000, description="Only the voices of this character.")
    limit: int = Field(60, ge=1, le=200)


class CharacterVoicePatch(Voiced):
    name: str | None = Field(None, min_length=1, max_length=200)
    sample: str | None = Field(None, min_length=1, max_length=500)
    speed: Speed | None = None
    delivery: Delivery | None = None


class CharacterVoiceEdit(CharacterVoicePatch):
    voice_id: VoiceId
    action: Literal["edit", "delete", "restore"] = "edit"


class CharacterVoiceSay(Model):
    voice_id: VoiceId
    text: str | None = Field(None, min_length=1, max_length=4000, description="Without it, their sample phrase.")


def character_voice_entry_points(voices: CharacterVoices) -> tuple[APIRouter, tuple[Tool, ...]]:
    router = APIRouter(prefix="/api/character-voices")

    def create(args: VoiceFromCharacter) -> dict:
        return voices.create(args.character, source=args.source, voice=args.voice, sample=args.sample, lang=args.lang, speed=args.speed,
                             delivery=args.delivery)

    def edit(voice_id: str, args: CharacterVoicePatch) -> dict:
        return voices.edit(voice_id, **args.model_dump(include={"name", "voice", "lang", "speed", "delivery", "sample"}, exclude_unset=True))

    def edit_tool(_, args: CharacterVoiceEdit) -> dict:
        return edit(args.voice_id, args) if args.action == "edit" else getattr(voices, args.action)(args.voice_id)

    def say_tool(_, args: CharacterVoiceSay) -> dict:
        view = voices.view(args.voice_id)
        return {"id": view["id"], "name": view["name"], "voice": view["voice"], "text": args.text or view["sample"], "mime": "audio/wav",
                "path": str(voices.sound(args.voice_id, args.text))}

    router.post("", status_code=201)(create)

    @router.get("")
    def listing(query: str = Query("", max_length=200), character: str | None = Query(None, max_length=2000), limit: int = Query(200, ge=1, le=200)):
        return voices.listing(query, character, limit)

    @router.get("/{voice_id}")
    def view(voice_id: str):
        return voices.view(voice_id)

    router.patch("/{voice_id}")(edit)

    @router.delete("/{voice_id}")
    def delete(voice_id: str):
        return voices.delete(voice_id)

    @router.post("/{voice_id}/restore")
    def restore(voice_id: str):
        return voices.restore(voice_id)

    @router.get("/{voice_id}/audio")
    def audio(voice_id: str):
        return FileResponse(voices.sound(voice_id), media_type="audio/wav", headers={"Cache-Control": "no-cache"})

    return router, (
        Tool("voice_from_character", "Give a character of a world the voice that fits their card, apart from the voices the others have / "
             "Dar a un personaje la voz que le va según su ficha, distinta de las de los demás.", VoiceFromCharacter, ann(draft_safe=True),
             lambda _, args: create(args), capped=False),
        Tool("character_voices", "List the voices of the characters, with the moment of the story each is of / Listar las voces de los personajes.",
             CharacterVoicesList, ann(read_only=True), lambda _, args: voices.listing(args.query, args.character, args.limit), fit_items=True),
        Tool("character_voice_edit", "Change the voice, pace, delivery or sample of a character, delete or restore it / Cambiar la voz de un personaje.",
             CharacterVoiceEdit, ann(), edit_tool, capped=False),
        Tool("character_voice_say", "Say a phrase with the voice of a character and get the WAV / Decir una frase con la voz de un personaje.",
             CharacterVoiceSay, ann(draft_safe=True), say_tool, timeout_s=65, capped=False),
    )
