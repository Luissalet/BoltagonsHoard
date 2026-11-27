"""Local reference audio, quality checks and the versioned voice-profile store."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
import re
import shutil
import wave
from array import array
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_urlsafe
from sys import byteorder
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, StringConstraints

from .contract import Audio, SpeechOptions, WireModel
from .hoard_link.agentkit import AppError
from .hoard_link.atomic import write_text_atomic
from .rules.quantities import AMOUNT, CURRENCY_UNIT, cents_value, fold
from .rules.speech import prepare_for_synthesis
from .transcription import SpeechTranscription, _decode_upload
from .voice_engine import VoiceReference

PROFILE_VERSION = "cyrano.voice-profile/v1"
GUIDED_SCRIPT_VERSION = "cyrano.voice-reading/v1"
PROFILE_ENGINE = "qwen3-tts"
REFERENCE_RATE = 24_000
MAX_CLIP_SECONDS = 25
MAX_REFERENCE_SECONDS = 60
PROFILE_PREFIX = "profile:"
ProfileId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
AppId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]
Language = Literal["es-ES", "en"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
SPANISH_AMOUNT = re.compile(AMOUNT)
SPANISH_CURRENCY = re.compile(CURRENCY_UNIT)
SPANISH_HOUR = re.compile(r"(\b(?:(?:a|hacia|sobre)\s+las?|son\s+las)\s+)([01]?[0-9]|2[0-3])\.([0-5][0-9])\b")


class ProfileRequest(WireModel):
    version: Literal["cyrano.voice-profile/v1"] = PROFILE_VERSION


class ProfileAccess(WireModel):
    app_id: AppId
    key: Key = Field(repr=False)


class ProfileGrant(ProfileAccess):
    profile_id: ProfileId


class Consent(WireModel):
    confirmed: Literal[True]
    who: Label
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    source: Literal["synthetic"]


class ReferenceClip(WireModel):
    audio: Audio = Field(repr=False)
    transcript: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ProfileCreate(ProfileRequest):
    name: Label
    consent: Consent
    clips: list[ReferenceClip] = Field(min_length=1, max_length=6)
    language: Language = "es-ES"
    allowed_apps: list[AppId] = Field(default_factory=list, max_length=20)
    guided: bool = False


class ProfileList(ProfileRequest):
    grants: list[ProfileGrant] = Field(default_factory=list, max_length=100)


class ProfileDelete(ProfileRequest):
    profile_id: ProfileId
    undo_token: Key = Field(repr=False)


class GuidedTake(ProfileRequest):
    clip: ReferenceClip
    language: Language = "es-ES"


class ProfileError(AppError):
    def __init__(self, code: str, en: str, es: str, status: int = 422, **details):
        super().__init__(code, en, status=status,
                         details={"details": {"version": PROFILE_VERSION, "message_es": es, **details}})


def access_denied() -> ProfileError:
    return ProfileError("profile_forbidden", "A voice profile grant is required.",
                        "Hace falta un permiso para este perfil de voz.", 403)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _pcm(values: array) -> bytes:
    if byteorder != "little":
        values = values[:]
        values.byteswap()
    return values.tobytes()


def _wave_bytes(values: array) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, REFERENCE_RATE, 0, "NONE", ""))
        wav.writeframes(_pcm(values))
    return output.getvalue()


def _quality(samples: array, rate: int) -> dict:
    step = rate // 50
    levels = sorted(
        math.sqrt(sum(sample * sample for sample in frame) / len(frame)) / 32768
        for start in range(0, len(samples), step)
        if (frame := samples[start:start + step])
    )

    def db(value: float) -> float:
        return round(20 * math.log10(max(0.00001, value)), 1)

    noise = db(levels[len(levels) // 10])
    level = db(levels[len(levels) * 9 // 10])
    clipping = sum(abs(sample) >= 32760 for sample in samples) / len(samples)
    return {
        "duration_s": round(len(samples) / rate, 3), "level_dbfs": level, "noise_dbfs": noise,
        "clipped_fraction": round(clipping, 6),
        "active_s": round(sum(value >= 0.012 for value in levels) * step / rate, 3),
    }


def _read_reference(clip: ReferenceClip) -> tuple[array, int, dict]:
    try:
        data, suffix = _decode_upload(clip.audio)
        if suffix != ".wav":
            raise ValueError("Expected WAV")
        with wave.open(io.BytesIO(data), "rb") as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if (wav.getnchannels(), wav.getsampwidth()) != (1, 2) or not 16_000 <= rate <= 48_000:
                raise ValueError("Expected mono PCM16 at 16–48 kHz")
            if not 0 < frames <= rate * MAX_CLIP_SECONDS:
                raise ValueError("Audio duration outside supported range")
            pcm = wav.readframes(frames)
            if len(pcm) != frames * 2:
                raise ValueError("Truncated WAV")
    except (AppError, OSError, EOFError, ValueError, wave.Error) as exc:
        raise ProfileError("profile_invalid_audio", "Use a mono 16-bit PCM WAV, 16–48 kHz, up to 25 seconds.",
                           "Usa un WAV PCM mono de 16 bits, de 16 a 48 kHz y de hasta 25 segundos.") from exc
    samples = array("h", pcm)
    if byteorder != "little":
        samples.byteswap()
    return samples, rate, _quality(samples, rate)


def _resample(samples: array, rate: int) -> array:
    if rate == REFERENCE_RATE:
        return samples
    result = array("h")
    for index in range(round(len(samples) * REFERENCE_RATE / rate)):
        pos, fractional = divmod(index * rate, REFERENCE_RATE)
        following = samples[min(pos + 1, len(samples) - 1)]
        result.append(samples[pos] + round((following - samples[pos]) * fractional / REFERENCE_RATE))
    return result


def _reading(text: str, language: Language) -> tuple[list[str], list[int]]:
    amounts = []
    if language == "es-ES":
        def mark_amount(match: re.Match[str]) -> str:
            phrase = match.group()
            amount = cents_value(phrase) if SPANISH_CURRENCY.search(phrase) else None
            if amount is None:
                return phrase
            amounts.append(amount)
            return "importe"

        text = SPANISH_HOUR.sub(r"\1\2:\3", fold(text))
        text = SPANISH_AMOUNT.sub(mark_amount, text)
    spoken = prepare_for_synthesis(text, language=language)
    words = re.findall(r"[^\W_]+", fold(spoken) if language == "es-ES" else spoken.casefold())
    return words, amounts


def word_errors(expected: list[str], actual: list[str]) -> int:
    previous = list(range(len(actual) + 1))
    for row, reference in enumerate(expected, 1):
        current = [row]
        for column, recognized in enumerate(actual, 1):
            current.append(min(current[-1] + 1, previous[column] + 1,
                               previous[column - 1] + (reference != recognized)))
        previous = current
    return previous[-1]


def validate_take(
    speech: SpeechTranscription, take: GuidedTake, *, guided: bool = True, quality: dict | None = None,
) -> dict:
    if quality is None:
        _, _, quality = _read_reference(take.clip)
    checks = [
        (quality["clipped_fraction"] >= 0.001, "profile_clipping",
         "The take clips. Lower the level and try again.", "La toma satura. Baja el nivel y vuelve a intentarlo."),
        (quality["active_s"] < 0.55 or quality["level_dbfs"] < -40, "profile_silence",
         "Speech is too quiet or absent.", "No se detecta voz o el nivel es demasiado bajo."),
        (quality["noise_dbfs"] > -30 or (
            quality["noise_dbfs"] > -43 and quality["level_dbfs"] - quality["noise_dbfs"] < 12
        ), "profile_noise", "The background is too loud. Leave a short pause and try again.",
         "Hay demasiado ruido de fondo. Deja una pausa breve y vuelve a intentarlo."),
    ]
    for rejected, code, en, es in checks:
        if rejected:
            raise ProfileError(code, en, es, quality=quality)

    expected, expected_amounts = _reading(take.clip.transcript, take.language)
    if not expected:
        raise ProfileError("profile_empty_transcript", "Enter the words spoken in the clip.",
                           "Indica las palabras que se oyen en el clip.")
    if not guided:
        return {"version": PROFILE_VERSION, "quality": quality}
    try:
        result = speech.upload(take.clip.audio, SpeechOptions(language=take.language), fallback=False)
    except AppError as exc:
        raise ProfileError("profile_transcription_unavailable", "Local transcription is unavailable.",
                           "La transcripción local no está disponible.", 503, quality=quality) from exc
    actual, actual_amounts = _reading(result.text, take.language)
    errors = word_errors(expected, actual)
    if not actual or expected_amounts != actual_amounts or errors:
        raise ProfileError("profile_transcript_mismatch", "The take does not match the reading text.",
                           "La toma no coincide con el texto de lectura.", quality=quality,
                           transcript=result.text, word_errors=errors)
    return {"version": PROFILE_VERSION, "quality": quality, "transcript": result.text, "word_errors": errors}


class VoiceProfiles:
    def __init__(self, folder: Path, app_id: str):
        self.folder = folder.resolve()
        self.app_id = app_id
        self.lock = RLock()

    def path(self, profile_id: str) -> Path:
        return self.folder / profile_id

    def _read(self, profile_id: str) -> dict | None:
        try:
            return json.loads((self.path(profile_id) / "profile.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def _deletion_record(self, profile_id: str) -> Path:
        return self.folder / f".deleting-{profile_id}"

    def _authorized(self, profile_id: str, grant: ProfileAccess) -> dict | None:
        if self._deletion_record(profile_id).exists() or (self.path(profile_id) / "revoked").exists():
            return None
        profile = self._read(profile_id)
        if not profile:
            return None
        hashed = profile["key_hashes"].get(grant.app_id, "")
        return profile if hmac.compare_digest(hashed, _hash(grant.key)) else None

    @staticmethod
    def _public(profile: dict, app_id: str) -> dict:
        return {
            "profile_id": profile["profile_id"], "name": profile["name"], "language": profile["language"],
            "clip_count": profile["clip_count"], "duration_s": profile["duration_s"], "engine": PROFILE_ENGINE,
            **({"consent": profile["consent"], "allowed_apps": sorted(profile["key_hashes"])}
               if app_id == profile["owner_app"] else {}),
        }

    def create(self, args: ProfileCreate, speech: SpeechTranscription) -> dict:
        combined = array("h")
        clips = []
        for index, clip in enumerate(args.clips, 1):
            try:
                samples, rate, quality = _read_reference(clip)
                validate_take(speech, GuidedTake(clip=clip, language=args.language), guided=args.guided, quality=quality)
            except ProfileError as exc:
                exc.details["details"]["clip"] = index
                raise
            if combined:
                combined.extend(array("h", [0]) * (REFERENCE_RATE // 4))
            start = len(combined)
            combined.extend(_resample(samples, rate))
            if len(combined) > REFERENCE_RATE * MAX_REFERENCE_SECONDS:
                raise ProfileError("profile_reference_too_long", "Reference audio is limited to 60 seconds.",
                                   "El audio de referencia admite hasta 60 segundos.")
            clips.append({"start_frame": start, "end_frame": len(combined), "transcript": clip.transcript})
        profile_id = uuid4().hex
        keys = {app: token_urlsafe(32) for app in dict.fromkeys((self.app_id, *args.allowed_apps))}
        undo_token = token_urlsafe(32)
        profile = {
            "version": PROFILE_VERSION, "profile_id": profile_id, "name": args.name, "language": args.language,
            "consent": {**args.consent.model_dump(), "when": datetime.now(timezone.utc).isoformat()},
            "clip_count": len(args.clips), "duration_s": round(len(combined) / REFERENCE_RATE, 3),
            "reference_transcript": " ".join(clip["transcript"] for clip in clips), "clips": clips,
            "owner_app": self.app_id,
            "key_hashes": {app: _hash(key) for app, key in keys.items()}, "undo_hash": _hash(undo_token),
        }
        self.folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.folder, prefix=".creating-") as temporary:
            staged = Path(temporary) / profile_id
            staged.mkdir()
            (staged / "reference.wav").write_bytes(_wave_bytes(combined))
            (staged / "profile.json").write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
            os.rename(staged, self.path(profile_id))
        return {
            "version": PROFILE_VERSION, "profile": self._public(profile, self.app_id),
            "grants": [{"profile_id": profile_id, "app_id": app, "key": key} for app, key in keys.items()],
            "undo_token": undo_token,
        }

    def list(self, args: ProfileList) -> dict:
        visible = {}
        with self.lock:
            for grant in args.grants:
                profile = self._authorized(grant.profile_id, grant)
                if profile and (grant.profile_id not in visible or grant.app_id == self.app_id):
                    visible[grant.profile_id] = self._public(profile, grant.app_id)
        return {"version": PROFILE_VERSION, "profiles": list(visible.values())}

    def reference(self, profile_id: str, grant: ProfileAccess) -> VoiceReference:
        profile = self._authorized(profile_id, grant)
        if profile is None:
            raise access_denied()
        folder = self.path(profile_id)
        return VoiceReference(profile_id, folder / "reference.wav", profile["reference_transcript"], folder / "cache")

    def delete(self, args: ProfileDelete, purge) -> dict:
        deleted = {"version": PROFILE_VERSION, "profile_id": args.profile_id, "deleted": True}
        with self.lock:
            folder = self.path(args.profile_id)
            record = self._deletion_record(args.profile_id)
            try:
                pending = record.exists()
                if pending:
                    undo_hash = record.read_text(encoding="ascii")
                else:
                    if not folder.exists():
                        return deleted
                    profile = self._read(args.profile_id)
                    undo_hash = profile["undo_hash"] if profile else ""
                if not hmac.compare_digest(undo_hash, _hash(args.undo_token)):
                    raise access_denied()
                if not pending:
                    # Keep the deletion credential outside the tree being removed.
                    # Its presence revokes grants before the worker and files are touched.
                    write_text_atomic(record, undo_hash, encoding="ascii")
                if not purge(args.profile_id):
                    raise ProfileError("profile_delete_pending", "The voice worker is stopping. Retry deletion.",
                                       "El motor de voz está parando. Vuelve a intentar el borrado.", 409)
                if folder.exists():
                    shutil.rmtree(folder)
                record.unlink()
            except OSError as exc:
                raise ProfileError("profile_delete_failed", "Deletion failed. Retry to remove the remaining files.",
                                   "No se ha completado el borrado. Reinténtalo para quitar los ficheros restantes.",
                                   503) from exc
        return deleted
