"""The people whose voice is known. Everything stays in one file of this computer, is listed and can be forgotten."""

from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

import numpy as np

from .voices import unit

#: How a likeness between two prints becomes "it is the same person", measured in docs/SPEAKERS.md.
SLOPE, MIDDLE = 14.0, 0.52
#: A name is only written by itself above ``SURE``; from ``MAYBE`` on it is asked.
SURE, MAYBE = 0.9, 0.35
#: Prints kept for each person: how someone sounds changes with the room, the microphone and the line.
KEPT = 10
#: With less voice than this nobody is recognised and nothing is learnt.
ENOUGH_S = 4.0


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Match:
    person: str
    name: str
    uri: str | None
    confidence: float           # 0..1: how far the name can be trusted
    likeness: float

    @property
    def state(self) -> str:
        return "known" if self.confidence >= SURE else "maybe"


def trust(likeness: float, seconds: float) -> float:
    """Chance that two voices this alike are one person. Little voice says little: it pulls towards not knowing.
    Only the person can be certain, so it never says so."""
    middle = MIDDLE + 0.10 * math.exp(-seconds / 6.0)
    return min(0.98, 1 / (1 + math.exp(-SLOPE * (likeness - middle))))


def doubt(mine: float, other: float) -> float:
    """What is left of the confidence when somebody else sounds almost as alike: half when they cannot be told apart."""
    return min(1.0, 0.5 + 5 * max(0.0, mine - other))


class KnownVoices:
    def __init__(self, path: Path, model: str):
        self.path, self.model = Path(path), model
        self._lock = RLock()
        self._ready = False
        self._cache: list[dict] | None = None

    @contextmanager
    def _db(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                if not self._ready:
                    db.executescript("""
                        PRAGMA journal_mode=WAL;
                        PRAGMA secure_delete=ON;
                        CREATE TABLE IF NOT EXISTS people(
                            id TEXT PRIMARY KEY, name TEXT NOT NULL, uri TEXT, created_at TEXT NOT NULL, heard_at TEXT,
                            heard_s REAL NOT NULL DEFAULT 0, times INTEGER NOT NULL DEFAULT 0);
                        CREATE UNIQUE INDEX IF NOT EXISTS people_uri ON people(uri) WHERE uri IS NOT NULL;
                        CREATE TABLE IF NOT EXISTS prints(
                            id INTEGER PRIMARY KEY, person TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
                            model TEXT NOT NULL, vector BLOB NOT NULL, seconds REAL NOT NULL, source TEXT, created_at TEXT NOT NULL);
                    """)
                    self._ready = True
                with db:
                    yield db
            finally:
                db.close()

    # ------------------------------------------------------------------ reading
    def _people(self) -> list[dict]:
        with self._lock:
            if self._cache is None:
                if not self.path.is_file():
                    return []
                with self._db() as db:
                    people = {row["id"]: {**dict(row), "prints": []} for row in db.execute("SELECT * FROM people ORDER BY name COLLATE NOCASE")}
                    for row in db.execute("SELECT id, person, vector, seconds FROM prints WHERE model=? ORDER BY id", (self.model,)):
                        people[row["person"]]["prints"].append(
                            (row["id"], np.frombuffer(row["vector"], "<f4"), row["seconds"]))
                self._cache = list(people.values())
            return self._cache

    def listing(self) -> list[dict]:
        return [{"id": item["id"], "name": item["name"], "uri": item["uri"], "prints": len(item["prints"]),
                 "seconds": round(sum(row[2] for row in item["prints"]), 1), "times": item["times"],
                 "heard_at": item["heard_at"], "created_at": item["created_at"]} for item in self._people()]

    def get(self, person: str) -> dict | None:
        return next((item for item in self.listing() if item["id"] == person), None)

    def match(self, vector: np.ndarray | None, seconds: float, without: set[str] = frozenset()) -> list[Match]:
        """The people this voice may be, the likeliest first; nobody when there is too little of it."""
        if vector is None or seconds < ENOUGH_S:
            return []
        found = []
        for item in self._people():
            if item["id"] in without or not item["prints"]:
                continue
            # The closest print decides: it is likely to come from the same room or line.
            likeness = max(float(vector @ row[1]) for row in item["prints"])
            found.append(Match(item["id"], item["name"], item["uri"], trust(likeness, seconds), likeness))
        found = [replace(one, confidence=one.confidence * doubt(one.likeness, max((x.likeness for x in found if x is not one), default=-1.0))) for one in found]
        return sorted((item for item in found if item.confidence >= MAYBE), key=lambda item: -item.confidence)

    # ------------------------------------------------------------------ writing
    def person(self, name: str, uri: str | None = None) -> str:
        """The person with that address or that name, added when new."""
        name = " ".join(name.split())[:80]
        with self._db() as db:
            row = db.execute("SELECT id FROM people WHERE uri=?", (uri,)).fetchone() if uri else None
            row = row or db.execute("SELECT id FROM people WHERE name=? COLLATE NOCASE AND (uri IS NULL OR ? IS NULL OR uri=?)",
                                    (name, uri, uri)).fetchone()
            if row is None:
                person = uuid4().hex[:12]
                db.execute("INSERT INTO people(id, name, uri, created_at) VALUES (?,?,?,?)", (person, name, uri, now()))
            else:
                person = row["id"]
                db.execute("UPDATE people SET name=?, uri=COALESCE(?, uri) WHERE id=?", (name, uri, person))
            self._cache = None
            return person

    def learn(self, person: str, vector: np.ndarray, seconds: float, source: str | None = None) -> bool:
        """Remember how this person sounded. A second time with the same ``source`` takes the place of the first."""
        if seconds < ENOUGH_S:
            return False
        with self._db() as db:
            if source:
                db.execute("DELETE FROM prints WHERE source=? AND model=?", (source, self.model))
            db.execute("INSERT INTO prints(person, model, vector, seconds, source, created_at) VALUES (?,?,?,?,?,?)",
                       (person, self.model, unit(vector).astype("<f4").tobytes(), seconds, source, now()))
            rows = [(row["id"], np.frombuffer(row["vector"], "<f4"), row["seconds"]) for row in db.execute(
                "SELECT id, vector, seconds FROM prints WHERE person=? AND model=? ORDER BY id", (person, self.model))]
            while len(rows) > KEPT:
                # Of the two most alike goes the shorter: what is kept covers the different ways they sound.
                near = np.stack([row[1] for row in rows]) @ np.stack([row[1] for row in rows]).T
                np.fill_diagonal(near, -1)
                a, b = divmod(int(near.argmax()), len(rows))
                gone = rows.pop(a if rows[a][2] <= rows[b][2] else b)
                db.execute("DELETE FROM prints WHERE id=?", (gone[0],))
            self._cache = None
        return True

    def heard(self, person: str, seconds: float) -> None:
        with self._db() as db:
            db.execute("UPDATE people SET heard_at=?, heard_s=heard_s+?, times=times+1 WHERE id=?", (now(), seconds, person))
            self._cache = None

    def unlearn(self, source: str) -> None:
        """Forget what was learnt there; a person of whom nothing is left is not known any more."""
        with self._db() as db:
            touched = [row["person"] for row in db.execute("SELECT DISTINCT person FROM prints WHERE source=?", (source,))]
            db.execute("DELETE FROM prints WHERE source=?", (source,))
            for person in touched:
                db.execute("DELETE FROM people WHERE id=? AND NOT EXISTS (SELECT 1 FROM prints WHERE person=people.id)", (person,))
            self._cache = None

    def rename(self, person: str, name: str | None = None, uri: str | None = None) -> dict | None:
        with self._db() as db:
            if name and name.strip():
                db.execute("UPDATE people SET name=? WHERE id=?", (" ".join(name.split())[:80], person))
            if uri is not None:
                db.execute("UPDATE people SET uri=? WHERE id=?", (uri or None, person))
            self._cache = None
        return self.get(person)

    def forget(self, person: str | None = None) -> int:
        """Delete one person and their prints, or everybody. What is deleted is overwritten on disk."""
        if not self.path.is_file():
            return 0
        with self._db() as db:
            gone = db.execute("DELETE FROM people" + (" WHERE id=?" if person else ""), (person,) if person else ()).rowcount
            self._cache = None
        with self._lock:
            db = sqlite3.connect(self.path, timeout=10)
            try:
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                db.close()
        return gone
