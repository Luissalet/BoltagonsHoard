"""A spoken turn sent in pieces over plain HTTP: the text grows while the person talks and is ready when they stop.

``POST /api/speech/turns`` opens one, ``POST /api/speech/turns/{id}/audio`` adds a piece and answers with the text so
far, and ``final`` closes it. It works through the Hub and any app, where a WebSocket does not reach.
"""

from __future__ import annotations

import base64
import binascii
from threading import Lock, Thread
from time import monotonic
from typing import Literal
from uuid import uuid4

import numpy as np
from fastapi import APIRouter
from pydantic import Field

from .contract import PersonId, SpeechOptions, Term, WireModel
from .hoard_link.agentkit import AppError
from .longform import RATE, wav_bytes, windows
from .transcription import SpeechTranscription

MAX_SECONDS = 180
MAX_TURNS = 16
KEEP_S = 300.0
PARTIAL_SAMPLES = RATE * 6 // 10
#: What a turn holds before its beginning is settled and only the rest is recognised again.
SETTLE_SAMPLES = RATE * 24
_STEPS = tuple(int(x) for x in (
    "7 8 9 10 11 12 13 14 16 17 19 21 23 25 28 31 34 37 41 45 50 55 60 66 73 80 88 97 107 118 130 143 157 173 190 209 230 "
    "253 279 307 337 371 408 449 494 544 598 658 724 796 876 963 1060 1166 1282 1411 1552 1707 1878 2066 2272 2499 2749 "
    "3024 3327 3660 4026 4428 4871 5358 5894 6484 7132 7845 8630 9493 10442 11487 12635 13899 15289 16818 18500 20350 "
    "22385 24623 27086 29794 32767").split())
_MOVES = (-1, -1, -1, -1, 2, 4, 6, 8)


class TurnOpen(WireModel):
    language: str = Field(default="es-ES", min_length=2, max_length=35)
    vocabulary: list[Term] = Field(default_factory=list, max_length=128)
    person_id: PersonId | None = None
    encoding: Literal["pcm_s16le", "adpcm"] = Field(
        "pcm_s16le", description="Mono 16 kHz. adpcm: IMA blocks of a 4-byte header (sample, step index, 0) and 4-bit samples.")


class TurnAudio(WireModel):
    seq: int = Field(ge=0, description="Number of the piece, from 0. Sending one again changes nothing.")
    data_base64: str = Field("", max_length=8_000_000)
    final: bool = False


def adpcm_samples(block: bytes) -> np.ndarray:
    """One IMA ADPCM block: a quarter of the size, which matters on a phone with poor coverage."""
    if len(block) < 4 or block[2] > 88:
        raise ValueError("invalid adpcm block")
    value, index = int.from_bytes(block[:2], "little", signed=True), block[2]
    out = np.empty(2 * (len(block) - 4), dtype="<i2")
    at = 0
    for byte in block[4:]:
        for code in (byte & 15, byte >> 4):
            step = _STEPS[index]
            move = step >> 3
            if code & 1:
                move += step >> 2
            if code & 2:
                move += step >> 1
            if code & 4:
                move += step
            value = max(-32768, min(32767, value - move if code & 8 else value + move))
            index = max(0, min(88, index + _MOVES[code & 7]))
            out[at] = value
            at += 1
    return out


class _Turn:
    def __init__(self, options: SpeechOptions, encoding: str):
        self.id = uuid4().hex
        self.options = options
        self.encoding = encoding
        self.pieces: dict[int, np.ndarray] = {}
        self.audio = np.zeros(0, dtype="<i2")
        self.next = 0
        self.settled: list[str] = []
        self.text = ""
        self.heard = 0
        self.total = 0
        self.touched = monotonic()
        self.data = Lock()
        self.decoding = Lock()
        self.result: dict | None = None

    def add(self, seq: int, samples: np.ndarray) -> None:
        with self.data:
            self.touched = monotonic()
            if seq < self.next or seq in self.pieces:
                return
            self.pieces[seq] = samples
            ready = []
            while self.next in self.pieces:
                ready.append(self.pieces.pop(self.next))
                self.next += 1
            if ready:
                self.audio = np.concatenate([self.audio, *ready])
                self.total += sum(part.size for part in ready)


class LiveTurns:
    def __init__(self, speech: SpeechTranscription):
        self.speech = speech
        self._turns: dict[str, _Turn] = {}
        self._lock = Lock()

    def open(self, args: TurnOpen) -> dict:
        options = SpeechOptions(language=args.language, vocabulary=args.vocabulary, person_id=args.person_id)
        turn = _Turn(options, args.encoding)
        with self._lock:
            now = monotonic()
            self._turns = {key: item for key, item in self._turns.items() if now - item.touched < KEEP_S}
            if len(self._turns) >= MAX_TURNS:
                oldest = min(self._turns.values(), key=lambda item: item.touched)
                del self._turns[oldest.id]
            self._turns[turn.id] = turn
        Thread(target=self.speech.prepare, name="boltagon-turn-warm", daemon=True).start()
        return {"turn_id": turn.id, "encoding": turn.encoding, "max_seconds": MAX_SECONDS}

    def _get(self, turn_id: str) -> _Turn:
        turn = self._turns.get(turn_id)
        if turn is None:
            raise AppError("not_found", "This spoken turn has expired or never existed.", status=404,
                           details={"details": {"message_es": "Este turno de voz ha caducado o no existe."}})
        return turn

    def cancel(self, turn_id: str) -> dict:
        with self._lock:
            return {"cancelled": self._turns.pop(turn_id, None) is not None}

    def _recognise(self, turn: _Turn, audio: np.ndarray, *, final: bool):
        return self.speech.audio_bytes(wav_bytes(audio), ".wav", turn.options, vad=False, fallback=final,
                                       timeout_s=20 if final else 4, streaming=not final)

    def _decode(self, turn: _Turn, *, final: bool) -> dict:
        started = monotonic()
        with turn.data:
            audio, total = turn.audio, turn.total
        while audio.size > SETTLE_SAMPLES:
            # The beginning of a long turn is settled at a pause and never recognised again.
            _, first = next(windows(iter([audio])))
            turn.settled.append(self._recognise(turn, first, final=True).text)
            with turn.data:
                turn.audio = audio = turn.audio[first.size:]
                total = turn.total
        result = self._recognise(turn, audio, final=final) if audio.size else None
        turn.text = " ".join(part for part in (*turn.settled, result.text if result else "") if part)
        turn.heard = total
        return {"ms": round((monotonic() - started) * 1000, 1), "engine": result.engine if result else None,
                "model": result.model if result else None}

    def audio(self, turn_id: str, args: TurnAudio) -> dict:
        turn = self._get(turn_id)
        if turn.result is not None:
            return turn.result
        if args.data_base64:
            try:
                content = base64.b64decode(args.data_base64, validate=True)
                samples = adpcm_samples(content) if turn.encoding == "adpcm" else np.frombuffer(content, dtype="<i2")
            except (ValueError, binascii.Error) as exc:
                raise AppError("invalid_audio", "Each piece is 16 kHz mono audio in the encoding of the turn.", status=422) from exc
            if turn.total + samples.size > MAX_SECONDS * RATE:
                raise AppError("audio_too_long", f"A spoken turn holds up to {MAX_SECONDS} seconds.", status=413,
                               details={"details": {"message_es": f"Un turno de voz admite hasta {MAX_SECONDS} segundos."}})
            turn.add(args.seq, samples)
        done: dict = {"ms": 0.0}
        if args.final:
            with turn.decoding:
                if turn.result is None:
                    done = self._decode(turn, final=True)
                    turn.result = {"turn_id": turn.id, "final": True, "text": turn.text, "audio_ms": round(turn.total * 1000 / RATE),
                                   "missing": len(turn.pieces), **done}
                return turn.result
        if turn.total - turn.heard >= PARTIAL_SAMPLES and turn.decoding.acquire(blocking=False):
            try:
                done = self._decode(turn, final=False)
            except AppError:
                pass     # a partial is a courtesy: the end of the turn says what is wrong
            finally:
                turn.decoding.release()
        return {"turn_id": turn.id, "final": False, "text": turn.text, "audio_ms": round(turn.total * 1000 / RATE), **done}


def live_turn_routes(turns: LiveTurns) -> APIRouter:
    router = APIRouter()

    @router.post("/api/speech/turns", status_code=201)
    def open_turn(args: TurnOpen) -> dict:
        return turns.open(args)

    @router.post("/api/speech/turns/{turn_id}/audio")
    def add_audio(turn_id: str, args: TurnAudio) -> dict:
        return turns.audio(turn_id, args)

    @router.delete("/api/speech/turns/{turn_id}")
    def cancel_turn(turn_id: str) -> dict:
        return turns.cancel(turn_id)

    return router
