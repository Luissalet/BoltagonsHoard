"""From activity every 10 ms to people: turns, one voice per person, and what each one sounds like."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from .activity import RATE, VOICES
from .embedding import VoicePrinter

FPS = 100
#: A voice starts above ``ON`` and goes on until it falls below ``OFF``.
ON, OFF = 0.5, 0.35
#: The network cuts at every breath: the same voice coming back within this time never stopped.
JOIN_S = 0.9
PAD_S = 0.1
SHORTEST_TURN_S = 0.2
#: A stretch says who someone is when only that voice sounds in it.
CLEAN_MIN_S, CLEAN_MAX_S = 1.0, 6.0


@dataclass(frozen=True)
class Turn:
    start: float
    end: float
    voice: str

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass
class Window:
    """A stretch where one voice sounds alone, and its print."""

    start: int                  # in 10 ms rows
    end: int
    slot: int
    vector: np.ndarray
    level: float = 0.0

    @property
    def seconds(self) -> float:
        return (self.end - self.start) / FPS


@dataclass
class Voice:
    id: str
    slots: set[int] = field(default_factory=set)
    windows: list[Window] = field(default_factory=list)
    vector: np.ndarray | None = None
    seconds: float = 0.0

    def settle(self) -> None:
        """The print of the voice: the mean of its stretches, leaving out the ones that do not sound like the rest."""
        self.seconds = sum(item.seconds for item in self.windows)
        if not self.windows:
            self.vector = None
            return
        vectors = np.stack([item.vector for item in self.windows])
        weight = np.array([min(item.seconds, 4.0) for item in self.windows], np.float32)
        centre = unit((vectors * weight[:, None]).sum(0))
        if len(vectors) >= 4:
            near = vectors @ centre
            keep = near >= np.median(near) - 0.2
            centre = unit((vectors[keep] * weight[keep, None]).sum(0))
        self.vector = centre


def unit(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    return (vector / length if length else vector).astype(np.float32)


def runs(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[False], mask, [False]]).astype(np.int8)))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def speaking(row: np.ndarray, on: float = ON, off: float = OFF) -> list[tuple[int, int]]:
    """Stretches of one voice with hysteresis: they need to pass ``on`` once and last while above ``off``."""
    return [(a, b) for a, b in runs(row > off) if row[a:b].max() > on]


def joined(pieces: list[tuple[int, int]], gap: int) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in pieces:
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def turns_of(activity: np.ndarray, names: dict[int, str], first: int = 0) -> list[Turn]:
    """The turns in ``activity`` (rows from ``first`` on). ``names`` says which voice each slot is; slots of one voice
    count as one."""
    out = []
    pad, last = round(PAD_S * FPS), len(activity)
    for name in dict.fromkeys(names.values()):
        slots = [slot for slot, value in names.items() if value == name]
        row = activity[:, slots].max(1)
        for a, b in joined(speaking(row), round(JOIN_S * FPS)):
            if b - a >= SHORTEST_TURN_S * FPS:
                out.append(Turn((first + max(0, a - pad)) / FPS, (first + min(last, b + pad)) / FPS, name))
    return sorted(out, key=lambda turn: (turn.start, turn.end))


def clean_stretches(activity: np.ndarray, *, last: bool = True) -> list[tuple[int, int, int]]:
    """``(start, end, slot)`` where a single voice sounds, cut to at most ``CLEAN_MAX_S``. Without ``last`` the stretch
    still growing at the end is left for later."""
    order = np.sort(activity, axis=1)
    alone = (order[:, -1] > 0.6) & (order[:, -2] < 0.3)
    who = np.where(alone, activity.argmax(1), -1)
    out = []
    longest, shortest = round(CLEAN_MAX_S * FPS), round(CLEAN_MIN_S * FPS)
    for slot in np.unique(who[who >= 0]).tolist():
        for a, b in joined(runs(who == slot), 25):
            if not last and b >= len(activity) - 25:
                continue
            # Inside the joined stretch nobody else may have spoken.
            if ((who[a:b] >= 0) & (who[a:b] != slot)).any() or (np.delete(activity[a:b], slot, 1) > 0.4).any():
                pieces = runs(who[a:b] == slot)
                pieces = [(a + c, a + d) for c, d in pieces]
            else:
                pieces = [(a, b)]
            for c, d in pieces:
                parts = max(1, round((d - c) / longest + 0.25))
                size = (d - c) / parts
                out += [(round(c + i * size), round(c + (i + 1) * size), slot) for i in range(parts) if size >= shortest]
    return sorted(out)


def windows_of(activity: np.ndarray, sound, printer: VoicePrinter, first: int = 0, *, last: bool = True,
               known: Sequence[Window] = ()) -> list[Window]:
    """The clean stretches with their prints. ``sound(start_s, end_s)`` gives the samples; a stretch that is almost one of
    the ``known`` ones takes its print."""
    out = []
    for a, b, slot in clean_stretches(activity, last=last):
        near = next((w for w in known if min(w.end, first + b) - max(w.start, first + a) > 0.9 * max(w.end - w.start, b - a)), None)
        if near is not None:
            out.append(Window(first + a, first + b, slot, near.vector, near.level))
            continue
        samples = sound((first + a) / FPS, (first + b) / FPS)
        vector = printer.print_of(samples)
        if vector is not None:
            level = float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0
            out.append(Window(first + a, first + b, slot, vector, level))
    return out


def together(activity: np.ndarray, a: set[int], b: set[int]) -> float:
    """Seconds two groups of slots sound at once."""
    return float(((activity[:, list(a)].max(1) > ON) & (activity[:, list(b)].max(1) > ON)).sum() / FPS)
