"""One conversation being listened to: sound in, who said what out, live and then once more when it is over."""

from __future__ import annotations

import io
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import RLock

import numpy as np

from .activity import RATE, VOICES, Activity
from .embedding import VoicePrinter
from .people import SURE, KnownVoices, Match
from .voices import FPS, Turn, Voice, Window, runs, turns_of, unit, windows_of

#: Two slots of the network are one person when they sound this alike and never at once.
SAME = 0.62
#: A slot has changed hands when what it says now sounds this unlike what it said before.
OTHER = 0.22
SAMPLE_S = 6.0
#: A voice that has said less than this in all only agreed along the way («ajá», «vale»).
LISTENER_S = 2.0
#: Moments at which the conversation is gone over again while it goes on: with little heard the network takes two people
#: for one, and what it decided about a voice at the start it keeps.
AGAIN_S = (32.0, 48.0, 90.0, 180.0)
#: Sound of the past taken with each new piece, so that going over it never delays what is being said.
AGAIN_STEP = 31 * RATE


@dataclass
class Named:
    """A name the person has given to a voice."""

    name: str
    uri: str | None = None
    person: str | None = None
    source: str | None = None


@dataclass
class Piece:
    """Rows of one slot that belong to one voice."""

    slot: int
    start: int
    end: int | None = None

    def rows(self, total: int) -> slice:
        return slice(self.start, total if self.end is None else min(self.end, total))


@dataclass
class Result:
    turns: list[Turn] = field(default_factory=list)
    through: float = 0.0
    final: bool = False


class Conversation:
    """``feed`` returns what changed, or ``None``. Times are seconds of the sound it has been given."""

    def __init__(self, open_activity: Callable[[str], Activity], printer: Callable[[], VoicePrinter], people: KnownVoices | None = None):
        self._open, self._printer, self.people = open_activity, printer, people
        self._lock = RLock()
        self._live: Activity | None = None
        self._second: Activity | None = None           # the same conversation from the start, catching up with the live one
        self._second_rows: list[np.ndarray] = []
        self._second_at = 0
        self._again = list(AGAIN_S)
        self._sound = bytearray()                      # 16-bit samples at 16 kHz
        self._rows = np.zeros((0, VOICES), np.uint8)   # activity, 0..255
        self._looked = 0                               # rows already searched for clean stretches
        self.voices: dict[str, Voice] = {}
        self.pieces: dict[str, list[Piece]] = {}
        self.matches: dict[str, list[Match]] = {}
        self.named: dict[str, Named] = {}
        self.refused: dict[str, set[str]] = {}
        self.mine: np.ndarray | None = None            # the print of whoever sits at this computer
        self._mine_s = 0.0
        self.result = Result()
        self._kept: tuple[Result, list[str], np.ndarray] | None = None
        self._chosen: dict[str, Match] = {}
        self._count = 0

    # ------------------------------------------------------------------ sound
    @property
    def seconds(self) -> float:
        return len(self._sound) / (2 * RATE)

    def sound(self, start: float, end: float) -> np.ndarray:
        a, b = max(0, round(start * RATE)) * 2, max(0, round(end * RATE)) * 2
        with self._lock:
            return np.frombuffer(bytes(self._sound[a:b]), "<i2").astype(np.float32) / 32768.0

    def wav(self, start: float, end: float) -> bytes:
        a, b = max(0, round(start * RATE)) * 2, max(0, round(end * RATE)) * 2
        out = io.BytesIO()
        with wave.open(out, "wb") as audio, self._lock:
            audio.setparams((1, 2, RATE, 0, "NONE", ""))
            audio.writeframes(bytes(self._sound[a:b]))
        return out.getvalue()

    # ------------------------------------------------------------------ live
    def feed(self, pcm: bytes) -> dict | None:
        """16-bit mono samples at 16 kHz, in pieces of any size."""
        if self._live is None:
            self._live = self._open("live")
        samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2")
        with self._lock:
            self._sound += samples.tobytes()
        rows = self._live.feed(samples.astype(np.float32) / 32768.0)
        if len(rows):
            with self._lock:
                self._rows = np.concatenate([self._rows, np.round(rows * 255).astype(np.uint8)])
                self._follow(last=False)
        again = self._look_back()
        if not len(rows) and not again:
            return None
        with self._lock:
            return self._publish(final=False)

    def _windows(self) -> list[Window]:
        with self._lock:
            return [item for voice in self.voices.values() for item in voice.windows]

    def _look_back(self) -> bool:
        """Go over the start again a little at a time; once it has caught up, it takes the place of the live pass."""
        if self._second is None:
            if not self._again or self.seconds < self._again[0]:
                return False
            self._again = [moment for moment in self._again if moment > self.seconds]
            self._second, self._second_rows, self._second_at = self._open("live"), [], 0
        at, total = self._second_at, len(self._sound) // 2
        self._second_at = min(total, at + AGAIN_STEP)
        self._second_rows.append(self._second.feed(self.sound(at / RATE, self._second_at / RATE)))
        if self._second_at < total:
            return False
        rows = np.concatenate(self._second_rows)
        self._live, self._second, self._second_rows = self._second, None, []
        fresh = windows_of(rows, self.sound, self._printer(), last=False, known=self._windows())
        with self._lock:
            self._regroup(rows, fresh)
            self._looked = max([item.end for item in fresh] + [len(rows) - 8 * FPS, 0])
        return True

    def skip(self, seconds: float) -> dict | None:
        """Time that passed without sound: a pause, or a channel that dropped."""
        out = None
        left = int(max(0.0, seconds) * RATE)
        while left > 0:
            part = min(left, RATE * 10)
            out = self.feed(bytes(part * 2)) or out
            left -= part
        return out

    def _new_voice(self) -> Voice:
        self._count += 1
        voice = Voice(f"v{self._count}")
        self.voices[voice.id], self.pieces[voice.id] = voice, []
        return voice

    def _owner(self, slot: int) -> str | None:
        return next((name for name, items in self.pieces.items() if any(p.slot == slot and p.end is None for p in items)), None)

    def _follow(self, *, last: bool) -> None:
        """Give each slot that starts speaking a voice, listen to what is new and put right what the network mixed."""
        activity = self._rows.astype(np.float32) / 255
        total = len(activity)
        for slot in range(VOICES):
            if self._owner(slot) is None and (activity[:, slot] > 0.5).sum() >= 0.2 * FPS:
                voice = self._new_voice()
                voice.slots.add(slot)
                self.pieces[voice.id].append(Piece(slot, 0))
        first = self._looked
        fresh = windows_of(activity[first:], self.sound, self._printer(), first, last=last)
        # What was still growing is looked at again next time, from where it began.
        ended = max((item.end for item in fresh), default=first)
        self._looked = total if last else max(ended, total - 8 * FPS)
        touched = set()
        for item in fresh:
            name = self._owner(item.slot)
            if name is None:
                continue
            name = self._changed_hands(name, item)
            self.voices[name].windows.append(item)
            touched.add(name)
        for name in touched:
            self.voices[name].settle()
        self._unite(activity)
        self._recognise(touched)

    def _changed_hands(self, name: str, item: Window) -> str:
        """The voice this stretch belongs to. After eight people the network gives a slot to someone else."""
        voice = self.voices[name]
        if voice.vector is None or voice.seconds < 8:
            return name
        doubts = [w for w in voice.windows[-3:] if w.slot == item.slot and float(w.vector @ voice.vector) < OTHER]
        if float(item.vector @ voice.vector) >= OTHER or len(doubts) < 2:
            return name
        since = doubts[0].start
        voice.windows = [w for w in voice.windows if w.start < since or w.slot != item.slot]
        voice.settle()
        for piece in self.pieces[name]:
            if piece.slot == item.slot and piece.end is None:
                piece.end = since
        centre = unit(np.sum([w.vector for w in doubts] + [item.vector], axis=0))
        near = [(float(centre @ other.vector), key) for key, other in self.voices.items() if other.vector is not None and key != name]
        best = max(near, default=(0.0, ""))
        target = self.voices[best[1]] if best[0] >= SAME else self._new_voice()
        target.slots.add(item.slot)
        target.windows += doubts
        self.pieces[target.id].append(Piece(item.slot, since))
        return target.id

    def _unite(self, activity: np.ndarray) -> None:
        """One voice for each person: the network sometimes gives two slots to somebody who came back later."""
        while True:
            known = [v for v in self.voices.values() if v.vector is not None and v.seconds >= 3]
            pairs = [(float(a.vector @ b.vector), a.id, b.id) for i, a in enumerate(known) for b in known[i + 1:]]
            pairs = [p for p in sorted(pairs, reverse=True) if p[0] >= SAME and not self._at_once(activity, p[1], p[2])
                     and not (p[1] in self.named and p[2] in self.named and self.named[p[1]].name != self.named[p[2]].name)]
            if not pairs:
                return
            self.unite(pairs[0][1], pairs[0][2])

    def _at_once(self, activity: np.ndarray, a: str, b: str) -> bool:
        one, two = self.track(a, activity), self.track(b, activity)
        return float(((one > 0.6) & (two > 0.6)).sum()) > 0.8 * FPS

    def unite(self, a: str, b: str) -> str:
        keep, gone = (a, b) if int(a[1:]) < int(b[1:]) else (b, a)
        voice, other = self.voices[keep], self.voices.pop(gone)
        voice.slots |= other.slots
        voice.windows = sorted(voice.windows + other.windows, key=lambda w: w.start)
        voice.settle()
        self.pieces[keep] += self.pieces.pop(gone)
        if gone in self.named:
            self.named.setdefault(keep, self.named[gone])
            del self.named[gone]
        self.refused.setdefault(keep, set()).update(self.refused.pop(gone, set()))
        self.matches.pop(gone, None)
        return keep

    def track(self, name: str, activity: np.ndarray | None = None) -> np.ndarray:
        """How much that voice sounds in each row, 0..1."""
        if activity is None:
            activity = self._rows.astype(np.float32) / 255
        out = np.zeros(len(activity), np.float32)
        for piece in self.pieces.get(name, []):
            where = piece.rows(len(activity))
            out[where] = np.maximum(out[where], activity[where, piece.slot])
        return out

    def tracks(self) -> tuple[list[str], np.ndarray]:
        names = list(self.voices)
        activity = self._rows.astype(np.float32) / 255
        return names, np.stack([self.track(name, activity) for name in names], 1) if names else np.zeros((len(activity), 0), np.float32)

    # ------------------------------------------------------------------ names
    def _recognise(self, touched) -> None:
        """Each known person is at most one of the voices of a conversation: the pair that agrees best goes first."""
        if self.people is None:
            return
        taken = {item.person for item in self.named.values() if item.person}
        options = []
        for name in touched:
            voice = self.voices.get(name)
            if voice is None or name in self.named:
                continue
            self.matches[name] = self.people.match(voice.vector, voice.seconds, self.refused.get(name, set()) | taken)
        for name, found in self.matches.items():
            if name in self.voices and name not in self.named:
                options += [(match.confidence, name, match) for match in found if match.person not in taken]
        self._chosen = {}
        used: set[str] = set()
        for _, name, match in sorted(options, key=lambda item: -item[0]):
            if name not in self._chosen and match.person not in used:
                self._chosen[name] = match
                used.add(match.person)

    def is_mine(self, name: str) -> bool:
        """The person at this computer, heard back through someone else's loudspeaker."""
        voice = self.voices[name]
        return self.mine is not None and self._mine_s >= 6 and voice.vector is not None and voice.seconds >= 2 \
            and float(voice.vector @ self.mine) >= SAME

    def own_voice(self, pcm: bytes) -> None:
        """Sound of the microphone of this computer while its owner speaks."""
        samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2").astype(np.float32) / 32768.0
        if self._mine_s >= 40 or len(samples) < RATE:
            return
        vector = self._printer().print_of(samples[:RATE * 10])
        if vector is None:
            return
        with self._lock:
            weight = min(len(samples) / RATE, 10.0)
            self.mine = unit(vector * weight + (self.mine * self._mine_s if self.mine is not None else 0))
            self._mine_s += weight

    def name(self, voice: str, name: str, *, uri: str | None = None, remember: bool = True, source: str | None = None) -> None:
        """The person says who a voice is. It holds for the whole conversation, and the voice is remembered."""
        with self._lock:
            item = self.voices[voice]
            for other, given in list(self.named.items()):      # the same person said twice: it is one voice
                if other != voice and given.name.casefold() == name.casefold() and (given.uri or uri) == (uri or given.uri):
                    voice = self.unite(voice, other)
                    item = self.voices[voice]
            person = None
            if self.people is not None and remember and item.vector is not None:
                person = self.people.person(name, uri)
                source = source and f"{source}/{voice}"
                self.people.learn(person, item.vector, item.seconds, source)
            self.named[voice] = Named(" ".join(name.split())[:80], uri, person, source)
            self._recognise(list(self.voices))
            self._publish(final=self.result.final)

    def join(self, a: str, b: str) -> str:
        """The person says that two voices are one."""
        with self._lock:
            keep = self.unite(a, b) if a != b else a
            self._recognise(list(self.voices))
            self._publish(final=self.result.final)
            return keep

    def refuse(self, voice: str, person: str | None = None) -> None:
        """«It is not her»: the name is taken back, and that person is not offered again for this voice."""
        with self._lock:
            person = person or (self.named[voice].person if voice in self.named else None) or \
                (self._chosen[voice].person if voice in self._chosen else None)
            given = self.named.pop(voice, None)
            if given is not None and given.source and self.people is not None:
                self.people.unlearn(given.source)       # what was learnt with that name was not theirs
            if person:
                self.refused.setdefault(voice, set()).add(person)
            self._recognise(list(self.voices))

    def describe(self) -> list[dict]:
        """The voices in order of arrival, with what is known about who they are."""
        with self._lock:
            names, tracks = self.tracks()
            chosen = self._chosen
            out = []
            for index, name in enumerate(names):
                voice = self.voices[name]
                spoken = float((tracks[:, index] > 0.5).sum() / FPS)
                heard = np.flatnonzero(tracks[:, index] > 0.5)
                row = {"id": name, "seconds": round(spoken, 1), "first_s": round(float(heard[0]) / FPS, 2) if len(heard) else None,
                       "last_s": round(float(heard[-1]) / FPS, 2) if len(heard) else None,
                       "listener": spoken < LISTENER_S, "own": self.is_mine(name), "name": None, "uri": None, "person": None,
                       "confidence": None, "state": "unknown", "options": []}
                if name in self.named:
                    given = self.named[name]
                    row.update(name=given.name, uri=given.uri, person=given.person, confidence=1.0, state="confirmed")
                elif name in chosen:
                    match = chosen[name]
                    row.update(name=match.name, uri=match.uri, person=match.person, confidence=round(match.confidence, 2),
                               state="known" if match.confidence >= SURE else "maybe")
                row["options"] = [{"person": m.person, "name": m.name, "uri": m.uri, "confidence": round(m.confidence, 2)}
                                  for m in self.matches.get(name, [])[:4]] if name not in self.named else []
                out.append(row)
            return sorted(out, key=lambda row: (row["first_s"] is None, row["first_s"] or 0))

    def best_sample(self, voice: str) -> tuple[float, float] | None:
        """Where that voice is heard alone, clearly and for a few seconds."""
        with self._lock:
            item = self.voices[voice]
            if item.vector is not None and item.windows:
                def worth(w: Window) -> float:
                    return min(w.seconds, SAMPLE_S) / SAMPLE_S + float(w.vector @ item.vector) + min(w.level, 0.1) * 3
                best = max(item.windows, key=worth)
                return best.start / FPS, min(best.end / FPS, best.start / FPS + SAMPLE_S)
            pieces = runs(self.track(voice) > 0.5)
            if not pieces:
                return None
            a, b = max(pieces, key=lambda p: p[1] - p[0])
            return max(0.0, a / FPS - 0.2), min(b / FPS + 0.2, a / FPS + SAMPLE_S)

    # ------------------------------------------------------------------ result
    def _publish(self, final: bool) -> dict:
        names, tracks = self.tracks()
        turns = turns_of(tracks, dict(enumerate(names)))
        before = self.result.turns
        same = 0
        while same < min(len(before), len(turns)) and before[same] == turns[same]:
            same += 1
        since = min((turn.start for turn in (*before[same:], *turns[same:])), default=self.result.through)
        self.result = Result(turns, len(self._rows) / FPS, final)
        return self.view(since if not final else 0.0)

    def view(self, since: float = 0.0) -> dict:
        """What there is from ``since`` on: whoever follows it throws away its turns from there and puts these."""
        with self._lock:
            return {"from_s": round(since, 2), "through_s": round(self.result.through, 2), "final": self.result.final,
                    "turns": [{"voice": t.voice, "start_s": round(t.start, 2), "end_s": round(t.end, 2)}
                              for t in self.result.turns if t.start >= since], "voices": self.describe()}

    # ------------------------------------------------------------------ once more, with everything heard
    def finish(self, on_progress: Callable[[float], None] | None = None, cancelled: Callable[[], bool] = lambda: False) -> dict:
        """The second pass: the whole conversation again, knowing how it went on. Names and voices keep their place."""
        with self._lock:
            sound = bytes(self._sound)
        activity = self._open("whole")
        rows, step = [], RATE * 30
        samples = np.frombuffer(sound, "<i2")
        for at in range(0, len(samples), step):
            if cancelled():
                return self.view()
            rows.append(activity.feed(samples[at:at + step].astype(np.float32) / 32768.0))
            if on_progress is not None:
                on_progress(0.8 * min(1.0, activity.frames * 160 / max(1, len(samples))))
        rows.append(activity.finish())
        whole = np.concatenate(rows)
        fresh = windows_of(whole, self.sound, self._printer())
        if on_progress is not None:
            on_progress(0.95)
        with self._lock:
            self._regroup(whole, fresh)
            return self._publish(final=True)

    def _regroup(self, activity: np.ndarray, fresh: list[Window]) -> None:
        """A new pass over the conversation takes the place of the last one; each voice keeps its name and its number."""
        names, tracks = self.tracks() if self.voices else ([], None)
        self._rows = np.round(activity * 255).astype(np.uint8)
        activity = activity.astype(np.float32)
        groups = settle_voices(activity, fresh)
        self.voices, self.pieces, self.matches = {}, {}, {}
        links = self._links(groups, activity, names, tracks)
        for index, group in enumerate(groups):
            name = links.get(index)
            if name is None:
                self._count += 1
                name = f"v{self._count}"
            voice = Voice(name, {piece.slot for piece in group.pieces}, group.windows)
            voice.settle()
            self.voices[name], self.pieces[name] = voice, group.pieces
        self.voices = dict(sorted(self.voices.items(), key=lambda item: min((p.start for p in self.pieces[item[0]]), default=0)))
        self.named = {name: given for name, given in self.named.items() if name in self.voices}
        for name, given in self.named.items():      # what is remembered of them is how they sound now that they are told apart
            voice = self.voices[name]
            if given.person and given.source and self.people is not None and voice.vector is not None:
                self.people.learn(given.person, voice.vector, voice.seconds, given.source)
        self._recognise(list(self.voices))

    def _links(self, groups, whole, names, tracks) -> dict[int, str]:
        """Which voice of the last pass each group of the new one is: the one it shares most time with."""
        if tracks is None or not names or not groups:
            return {}
        rows = min(len(whole), len(tracks))
        shared = np.zeros((len(groups), len(names)))
        for i, group in enumerate(groups):
            mine = group.track(whole)[:rows] > 0.5
            for j in range(len(names)):
                shared[i, j] = float((mine & (tracks[:rows, j] > 0.5)).sum()) / FPS
                if names[j] in self.named:          # what the person said weighs more than the clock
                    shared[i, j] *= 1.5
        out: dict[int, str] = {}
        for i, j in sorted(np.ndindex(*shared.shape), key=lambda ij: -shared[ij]):
            if shared[i, j] > 0.3 and i not in out and names[j] not in out.values():
                out[i] = names[j]
        return out

    def take(self, pcm: bytes) -> None:
        """Sound of a recording: it only has to be kept until ``finish`` goes over it."""
        with self._lock:
            self._sound += pcm[:len(pcm) // 2 * 2]

    # ------------------------------------------------------------------ who said each line
    def _told(self) -> tuple[list[str], np.ndarray]:
        """The tracks of the last result, worked out once for all the lines that are asked about it."""
        with self._lock:
            if self._kept is None or self._kept[0] is not self.result:
                self._kept = (self.result, *self.tracks())
            return self._kept[1], self._kept[2]

    def changes(self, start: float, end: float) -> bool:
        """Whether more than one person carries the word in that stretch, not counting a «sí» in passing."""
        names, tracks = self._told()
        part = tracks[max(0, int(start * FPS)):int(np.ceil(end * FPS))]
        if len(names) < 2 or not len(part):
            return False
        leads = part.argmax(1)
        carried = [float(((leads == k) & (part[:, k] > 0.5)).sum()) / FPS for k in range(len(names))]
        return sorted(carried)[-2] >= 0.6

    def attribute(self, start: float, end: float, words: list[dict] | None = None) -> list[dict]:
        """Who says what lies between two moments. With timed ``words`` a line of several people is cut where they change:
        ``[{voice, from, to, start_s, end_s, sure, over}]``, ``from``/``to`` being word positions."""
        names, tracks = self._told()
        a, b = max(0, int(start * FPS)), min(len(tracks), int(np.ceil(end * FPS)))
        count = len(words) if words else 0
        nobody = {"voice": None, "from": 0, "to": count, "start_s": start, "end_s": end, "sure": 0.0, "over": []}
        if not names or b <= a:
            return [nobody]
        part = tracks[a:b]
        if not words:
            weight = np.maximum(part - 0.25, 0).sum(0)
            if weight.max() <= 0:
                return [nobody]
            return [self._line(names, part, int(weight.argmax()), start, end, 0, 0)]
        scores = np.zeros((count, len(names)), np.float32)
        for i, word in enumerate(words):
            c, d = max(0, int((word["start_s"] - 0.04) * FPS)), min(len(tracks), int(np.ceil((word["end_s"] + 0.04) * FPS)))
            scores[i] = tracks[c:d].mean(0) if d > c else 0
        path = follow(scores, words)
        out, i = [], 0
        while i < count:
            j = i
            while j < count and path[j] == path[i]:
                j += 1
            s, e = (start if i == 0 else words[i]["start_s"]), (end if j == count else words[j]["start_s"])
            out.append(self._line(names, tracks[max(0, int(s * FPS)):int(np.ceil(e * FPS))], path[i], s, e, i, j))
            i = j
        return out

    @staticmethod
    def _line(names: list[str], part: np.ndarray, who: int, start: float, end: float, first: int, last: int) -> dict:
        total = np.maximum(part - 0.25, 0).sum(0)
        others = [names[k] for k in range(len(names)) if k != who and float((part[:, k] > 0.5).sum()) >= 0.5 * FPS]
        sure = float(total[who] / total.sum()) if len(part) and total.sum() > 0 else 0.0
        return {"voice": names[who], "from": first, "to": last, "start_s": round(start, 2), "end_s": round(end, 2),
                "sure": round(sure, 2), "over": others}


@dataclass
class Group:
    pieces: list[Piece]
    windows: list[Window]

    def track(self, activity: np.ndarray) -> np.ndarray:
        out = np.zeros(len(activity), np.float32)
        for piece in self.pieces:
            where = piece.rows(len(activity))
            out[where] = np.maximum(out[where], activity[where, piece.slot])
        return out


def settle_voices(activity: np.ndarray, windows: list[Window]) -> list[Group]:
    """One group for each person: slots that sound alike together, and the stretches the network gave to the wrong one
    moved to the voice they sound like."""
    slots = [slot for slot in range(VOICES) if (activity[:, slot] > 0.5).sum() >= 0.2 * FPS]
    mine: dict[int, list[Window]] = {slot: [w for w in windows if w.slot == slot] for slot in slots}
    centre: dict[int, np.ndarray | None] = {}

    def centres() -> None:
        for slot in slots:
            voice = Voice("", windows=mine[slot])
            voice.settle()
            centre[slot] = voice.vector if voice.seconds >= 3 else None

    centres()
    moved: list[Window] = []
    for _ in range(2):
        changed = False
        for slot in slots:
            if centre[slot] is None:
                continue
            for item in list(mine[slot]):
                if item.seconds < 1.5:
                    continue
                own = float(item.vector @ centre[slot])
                other = max(((float(item.vector @ centre[k]), k) for k in slots if k != slot and centre[k] is not None), default=(0.0, -1))
                if other[0] >= 0.55 and own < 0.35 and other[0] - own > 0.3:
                    mine[slot].remove(item)
                    mine[other[1]].append(item)
                    moved.append(item)
                    changed = True
        if not changed:
            break
        centres()
    groups = [Group([Piece(slot, 0)], mine[slot]) for slot in slots]
    # The rows of a moved stretch change hands too.
    for item in moved:
        target = next(k for k in slots if any(w is item for w in mine[k]))
        if target == item.slot:
            continue
        a, b = item.start, item.end
        activity[a:b, target] = np.maximum(activity[a:b, target], activity[a:b, item.slot])
        activity[a:b, item.slot] = 0
        item.slot = target
    while True:
        best = None
        for i, one in enumerate(groups):
            for j in range(i + 1, len(groups)):
                a, b = Voice("", windows=one.windows), Voice("", windows=groups[j].windows)
                a.settle(), b.settle()
                if a.vector is None or b.vector is None or min(a.seconds, b.seconds) < 2:
                    continue
                near = float(a.vector @ b.vector)
                if near >= SAME and (best is None or near > best[0]) and \
                        ((one.track(activity) > 0.6) & (groups[j].track(activity) > 0.6)).sum() <= 0.8 * FPS:
                    best = (near, i, j)
        if best is None:
            return [g for g in groups if (g.track(activity) > 0.5).any()]
        _, i, j = best
        groups[i].pieces += groups[j].pieces
        groups[i].windows += groups.pop(j).windows


def follow(scores: np.ndarray, words: list[dict]) -> list[int]:
    """The likeliest speaker of each word when people do not change at every word: cheap to change after a full stop or
    a pause, dear in the middle of a phrase."""
    count, people = scores.shape
    logs = np.log(np.clip(scores, 0.03, 1.0))
    length = np.array([min(1.0, max(0.12, word["end_s"] - word["start_s"])) for word in words])
    gain = logs * (0.6 + 2.0 * length)[:, None]
    best, back = gain[0].copy(), np.zeros((count, people), np.int64)
    for i in range(1, count):
        gap = words[i]["start_s"] - words[i - 1]["end_s"]
        ended = str(words[i - 1].get("word", "")).rstrip("\"'»”)")[-1:] in ".?!…"
        price = 0.7 if ended else 1.3 if gap > 0.25 or str(words[i - 1].get("word", ""))[-1:] in ",;:" else 3.0
        jump = int(best.argmax())
        stay = best >= best[jump] - price
        back[i] = np.where(stay, np.arange(people), jump)
        best = np.where(stay, best, best[jump] - price) + gain[i]
    path = [int(best.argmax())]
    for i in range(count - 1, 0, -1):
        path.append(int(back[i, path[-1]]))
    return path[::-1]
