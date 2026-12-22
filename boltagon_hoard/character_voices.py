"""The voice each character of a world speaks with.

A character comes with its card as it is at one moment of the story. The voice is chosen from what the card says of how
they sound, their temper and their age, apart from the voices the others of the same world already have. It keeps the
moment it was made of, so that the family can say when a later chapter leaves it behind.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

from . import APP_ID
from .listening_text import guess_language
from .reading import DELIVERIES, Line, ReadingError, ReadingStudio, one_line
from .reading_voices import catalogue, read_traits, suggest
from .transcripts import KEEP_DELETED, now, problem

READS = ("voice", "age", "temper")
SAMPLES = {"es": "No me mires así. La carta la trajo el cartero esta mañana, y yo no la he abierto.",
           "en": "Do not look at me like that. The postman brought the letter this morning, and I have not opened it."}
SEXES = {"f": "female", "m": "male", "female": "female", "male": "male", "mujer": "female", "hombre": "male"}
FIELDS = ("name", "voice", "lang", "speed", "delivery", "sample")


def words(value) -> str:
    """The text of a card field, whatever shape it has: a phrase, a list, or names with their values."""
    if isinstance(value, dict):
        return ". ".join(text for item in value.values() if (text := words(item)))
    if isinstance(value, (list, tuple)):
        return ". ".join(text for item in value if (text := words(item)))
    return one_line(str(value)) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def used(card: dict) -> dict[str, str]:
    """What the card says of the parts a voice is made of."""
    traits = card.get("traits") if isinstance(card.get("traits"), dict) else {}
    found = {part: words((traits.get(part) or {}).get("values")) if isinstance(traits.get(part), dict) else "" for part in READS}
    return {"voice": found["voice"] or words([card.get("voice"), card.get("speech")]), "age": words(card.get("age")) or found["age"],
            "temper": found["temper"] or words(card.get("personality"))}


def about(card: dict) -> dict:
    parts = used(card)
    text = ". ".join(part for part in (parts["voice"], parts["temper"], words(card.get("summary")), words(card.get("description"))) if part)
    return {"name": words(card.get("name"))[:200], "gender": SEXES.get(words(card.get("sex")).casefold(), words(card.get("sex"))) or None,
            "age": parts["age"][:200] or None, "about": text[:8000]}


def spoken(card: dict) -> str:
    """One of their own lines, short enough to be a sample."""
    for quote in card.get("quotes") or ():
        text = words(quote.get("text") if isinstance(quote, dict) else quote).strip("«»“”\"—– ")
        if 12 <= len(text) <= 300:
            return text
    return ""


class CharacterVoices:
    def __init__(self, folder: Path, studio: ReadingStudio):
        self.path = Path(folder) / "character-voices.sqlite3"
        self.studio = studio
        self._lock = RLock()
        self._ready = False

    @contextmanager
    def _db(self):
        with self._lock:
            if not self._ready:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                if not self._ready:
                    db.executescript("""
                        PRAGMA journal_mode=WAL;
                        CREATE TABLE IF NOT EXISTS voices(
                            id TEXT PRIMARY KEY, name TEXT NOT NULL, voice TEXT NOT NULL, lang TEXT NOT NULL, speed REAL NOT NULL,
                            delivery TEXT NOT NULL, sample TEXT NOT NULL, source TEXT, at TEXT, world TEXT, parts TEXT NOT NULL,
                            reasons TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
                            updated_at TEXT NOT NULL, deleted_at TEXT);
                        CREATE INDEX IF NOT EXISTS voices_source ON voices(source);
                    """)
                    self._ready = True
                with db:
                    yield db
            finally:
                db.close()

    def start(self) -> None:
        if self.path.exists():
            limit = (datetime.now(timezone.utc) - timedelta(days=KEEP_DELETED.days)).isoformat()
            with self._db() as db:
                db.execute("DELETE FROM voices WHERE deleted_at < ?", (limit,))

    # ---------------------------------------------------------------- rows --
    def _rows(self, where: str = "1", values: tuple = ()) -> list[dict]:
        if not self.path.exists():
            return []
        with self._db() as db:
            return [dict(row) for row in db.execute(f"SELECT * FROM voices WHERE {where} ORDER BY name COLLATE NOCASE, created_at DESC", values)]

    def _row(self, voice_id: str, *, deleted: bool = False) -> dict:
        rows = self._rows("id=?", (voice_id,))
        if not rows or (rows[0]["deleted_at"] and not deleted):
            raise problem("character_voice_missing", "This voice does not exist or was deleted.", "Esta voz no existe o se ha eliminado.", 404)
        return rows[0]

    @staticmethod
    def uri(voice_id: str) -> str:
        return f"hoard://{APP_ID}/voice/{voice_id}"

    def wire(self, row: dict) -> dict:
        voice = catalogue().get(row["voice"])
        return {
            "id": row["id"], "uri": self.uri(row["id"]), "name": row["name"], "voice": row["voice"], "voice_name": voice.name if voice else row["voice"],
            "gender": voice.gender if voice else None, "lang": row["lang"], "speed": row["speed"], "delivery": row["delivery"], "sample": row["sample"],
            "character": row["source"], "at": json.loads(row["at"] or "null"), "parts": json.loads(row["parts"]),
            "reasons": json.loads(row["reasons"]), "revision": row["revision"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def view(self, voice_id: str) -> dict:
        return self.wire(self._row(voice_id))

    def listing(self, query: str = "", character: str | None = None, limit: int = 200) -> dict:
        rows = self._rows("deleted_at IS NULL" + (" AND source=?" if character else ""), (character.partition("#")[0],) if character else ())
        needles = query.casefold().split()
        found = [row for row in rows if all(word in f"{row['name']} {row['voice']}".casefold() for word in needles)]
        return {"items": [self.wire(row) for row in found[:limit]], "total": len(found)}

    # ---------------------------------------------------------------- choosing --
    def _choose(self, card: dict, source: str | None, world: str | None) -> tuple[str, dict]:
        """The voice that fits the card best, unlike the ones the others have. The same card keeps the voice it had."""
        person = about(card)
        others: dict[str, dict] = {}
        previous = None
        for row in sorted(self._rows("deleted_at IS NULL"), key=lambda item: item["created_at"]):
            if source and row["source"] == source:
                previous = row
            elif world is None or row["world"] in (None, world):
                others[row["source"] or row["id"]] = {"id": row["id"], "name": row["name"], "voice": row["voice"], "lines": 5}
        found = suggest([*others.values(), {"id": "new", **person}])[-1]
        # ``heard`` is what the card says; ``traits``, what of it the chosen voice has.
        reasons = {**{key: found["reasons"].get(key) for key in ("gender", "age", "traits")}, "heard": read_traits(person["about"])}
        if previous and previous["voice"] in catalogue():
            before = json.loads(previous["reasons"])
            if before.get("chosen") or all(before.get(key) == reasons[key] for key in ("gender", "age", "heard")):
                return previous["voice"], {**before, "kept": True}
        return found["voice"], reasons

    def create(self, character: dict, *, source: str | None = None, voice: str | None = None, sample: str | None = None,
               lang: str | None = None, speed: float = 1.0, delivery: str = "neutral") -> dict:
        person = about(character)
        if not person["name"]:
            raise problem("character_without_name", "The character needs a name.", "El personaje necesita un nombre.")
        source = (source or words(character.get("uri"))).partition("#")[0] or None
        world = words(character.get("project") or character.get("world")) or None
        self._check(voice=voice, delivery=delivery)
        chosen, reasons = (voice, {"chosen": True}) if voice else self._choose(character, source, world)
        sample = one_line(sample or spoken(character))[:500]
        lang = lang or guess_language(" ".join(part for part in (sample, person["about"]) if part) or person["name"])
        at = character.get("at") if isinstance(character.get("at"), dict) else None
        voice_id, stamp = uuid4().hex[:16], now()
        with self._db() as db:
            db.execute("INSERT INTO voices(id, name, voice, lang, speed, delivery, sample, source, at, world, parts, reasons, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (voice_id, person["name"], chosen, lang, speed, delivery, sample or SAMPLES["en" if lang.startswith("en") else "es"], source,
                        json.dumps(at, ensure_ascii=False) if at else None, world, json.dumps(used(character), ensure_ascii=False),
                        json.dumps(reasons, ensure_ascii=False), stamp, stamp))
        return self.view(voice_id)

    @staticmethod
    def _check(*, voice: str | None = None, delivery: str | None = None) -> None:
        if voice is not None and voice not in catalogue():
            raise problem("reading_voice_unknown", "That voice is not in the reading catalogue.", "Esa voz no está en el catálogo de lectura.")
        if delivery is not None and delivery not in DELIVERIES:
            raise problem("reading_delivery", "That delivery does not exist.", "Esa forma de decirlo no existe.")

    # ---------------------------------------------------------------- changes --
    def _write(self, voice_id: str, **values) -> None:
        values["updated_at"] = now()
        with self._db() as db:
            db.execute(f"UPDATE voices SET {', '.join(f'{key}=?' for key in values)}, revision=revision+1 WHERE id=?", (*values.values(), voice_id))

    def edit(self, voice_id: str, **values) -> dict:
        row = self._row(voice_id)
        self._check(voice=values.get("voice"), delivery=values.get("delivery"))
        fresh = {key: one_line(value) if isinstance(value, str) else value for key, value in values.items()
                 if key in FIELDS and value is not None and value != row[key]}
        fresh = {key: value for key, value in fresh.items() if value != ""}
        if "voice" in fresh:
            fresh["reasons"] = json.dumps({"chosen": True})
        if fresh:
            self._write(voice_id, **fresh)
        return self.view(voice_id)

    def delete(self, voice_id: str) -> dict:
        self._row(voice_id)
        self._write(voice_id, deleted_at=now())
        return {"ok": True, "id": voice_id, "deleted": True, "restorable_days": KEEP_DELETED.days}

    def restore(self, voice_id: str) -> dict:
        self._row(voice_id, deleted=True)
        self._write(voice_id, deleted_at=None)
        return self.view(voice_id)

    # ---------------------------------------------------------------- sound --
    def sound(self, voice_id: str, text: str | None = None, *, wait_ms: int = 60_000) -> Path:
        """The sample, or any phrase, in this voice. A phrase already spoken is served from what is kept."""
        row = self._row(voice_id)
        line = Line(one_line(text or row["sample"])[:4000], row["voice"], row["lang"], row["speed"], row["delivery"])
        try:
            [clip] = self.studio.prepare([line], session=f"character-{voice_id}", wait_ms=wait_ms)["lines"]
            if clip["state"] == "error":
                raise problem("character_voice_silent", clip["error"]["message"], clip["error"]["message_es"], 503)
            return self.studio.audio(clip["clip"], wait_ms=wait_ms)
        except ReadingError as exc:
            raise problem(exc.code, exc.en, exc.es, exc.status) from exc
