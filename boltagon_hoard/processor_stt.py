"""Recognise speech on the processor, for a machine without a free GPU. One model, loaded when somebody needs it."""

from __future__ import annotations

import io
import logging
import os
import wave
from collections.abc import Iterable
from functools import lru_cache
from importlib.util import find_spec
from math import exp
from pathlib import Path
from threading import Event, Lock, Timer
from time import monotonic

import numpy as np

from .config import setting

log = logging.getLogger(__name__)
MODEL = "parakeet-tdt-0.6b-ultra"
ENGINE = "parakeet"
FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
RATE = 16_000
#: How much a name of the vocabulary is favoured, per token.
NAME_SCORE = 2.0
MAX_NAMES = 200
_SPACE = "\u2581"
_ENGLISH = frozenset("the and of to is that it this with what for my you are on".split())
_SPANISH = frozenset("el la los las de que y en un una lo con para por mi es se al del qué".split())


class ProcessorUnavailable(Exception):
    pass


def model_dir(data_dir: Path) -> Path:
    return Path(setting("CPU_STT_DIR") or Path(data_dir) / "models" / MODEL).expanduser()


def language_of(text: str, asked: str = "auto") -> str:
    """The model writes the language it hears without naming it: Spanish or English by their commonest words."""
    if asked and asked != "auto":
        return asked
    words = text.lower().replace(",", " ").replace(".", " ").split()
    return "en" if sum(w in _ENGLISH for w in words) > sum(w in _SPANISH for w in words) else "es"


class _Pieces:
    """Split a name as the recogniser would write it: the vocabulary is in merge order, so its ids are the ranks."""

    def __init__(self, tokens: Path):
        self.rank = {}
        for line in tokens.read_text(encoding="utf-8").splitlines():
            piece, _, number = line.rpartition(" ")
            if piece:
                self.rank[piece] = int(number)
        self.split = lru_cache(maxsize=4096)(self._split)

    def _split(self, text: str) -> str:
        out = list(_SPACE + _SPACE.join(text.split()))
        while len(out) > 1:
            best, at = min((self.rank.get(out[i] + out[i + 1], 1 << 30), i) for i in range(len(out) - 1))
            if best == 1 << 30:
                break
            out[at:at + 2] = [out[at] + out[at + 1]]
        return " ".join(out) if all(piece in self.rank for piece in out) else ""


def load_recogniser(folder: Path, threads: int):
    import sherpa_onnx

    return sherpa_onnx.OfflineRecognizer.from_transducer(
        **{part: str(folder / f"{part}.int8.onnx") for part in ("encoder", "decoder", "joiner")},
        tokens=str(folder / "tokens.txt"), num_threads=threads, model_type="nemo_transducer",
        decoding_method="modified_beam_search", hotwords_score=NAME_SCORE,
    )


def _samples(source: bytes) -> np.ndarray:
    try:
        with wave.open(io.BytesIO(source)) as audio:
            if (audio.getframerate(), audio.getsampwidth(), audio.getnchannels()) == (RATE, 2, 1):
                return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
    except (wave.Error, EOFError):
        pass
    from .longform import pcm_blocks

    blocks = list(pcm_blocks(io.BytesIO(source)))
    return np.concatenate(blocks) if blocks else np.zeros(0, np.int16)


def _words(result) -> list[dict]:
    pieces, starts = list(result.tokens), list(result.timestamps)
    lengths = list(getattr(result, "durations", None) or [0.08] * len(pieces))
    scores = list(getattr(result, "ys_log_probs", None) or [0.0] * len(pieces))
    if not len(pieces) == len(starts) == len(lengths) == len(scores):
        return []
    words: list[dict] = []
    for piece, start, length, score in zip(pieces, starts, lengths, scores):
        text = piece.replace(_SPACE, " ")
        if text.startswith(" ") or not words:
            words.append({"word": text.strip(), "start": float(start), "end": 0.0, "scores": []})
        else:
            words[-1]["word"] += text
        words[-1]["end"] = float(start) + max(0.04, float(length))
        words[-1]["scores"].append(float(score))
    found = []
    for word in words:
        scores = word.pop("scores")
        word["probability"] = min(1.0, max(0.0, exp(sum(scores) / len(scores))))
        if word["word"].strip():
            found.append(word)
    return found


class ProcessorSpeech:
    def __init__(self, folder: Path, *, threads: int | None = None, keep_s: float = 600.0, loader=load_recogniser):
        self.folder = Path(folder)
        # More threads gain little on a phrase and lose a lot when the machine is busy.
        self.threads = threads or min(4, max(1, (os.cpu_count() or 4) // 2))
        self.keep_s = keep_s
        self.loader = loader
        self._lock = Lock()
        self._recogniser = None
        self._pieces: _Pieces | None = None
        self._timer: Timer | None = None
        self._used = 0.0
        self._error = ""

    @classmethod
    def from_env(cls, data_dir: Path) -> ProcessorSpeech | None:
        if setting("STT_ENABLED", "1") == "0" or setting("STT_ENGINE", "auto").strip().lower() == "gpu":
            return None
        threads, keep = setting("CPU_STT_THREADS"), setting("CPU_STT_KEEP_S", "600")
        return cls(model_dir(data_dir), threads=int(threads) if threads.isdigit() else None,
                   keep_s=float(keep) if keep.replace(".", "", 1).isdigit() else 600.0)

    @property
    def available(self) -> bool:
        return self._recogniser is not None or (
            all((self.folder / name).is_file() for name in FILES)
            and (self.loader is not load_recogniser or find_spec("sherpa_onnx") is not None)
        )

    def health(self) -> dict:
        state = "ready" if self._recogniser is not None else "cold" if self.available else "not_installed"
        return {"engine": ENGINE, "model": MODEL, "gpu": None, "warm": state == "ready", "state": state,
                "threads": self.threads, **({"reason": self._error} if self._error else {})}

    def _ready(self):
        if self._recogniser is None:
            if not self.available:
                raise ProcessorUnavailable("processor_not_installed")
            started = monotonic()
            try:
                self._pieces = _Pieces(self.folder / "tokens.txt")
                self._recogniser = self.loader(self.folder, self.threads)
            except Exception as exc:
                self._error = type(exc).__name__
                log.warning("The processor speech model could not be loaded (%s)", exc)
                raise ProcessorUnavailable("processor_model_load_failed") from exc
            self._error = ""
            log.info("Processor speech model ready in %.1f s", monotonic() - started)
        self._used = monotonic()
        if self._timer is None and self.keep_s > 0:
            self._wait(self.keep_s)
        return self._recogniser

    def _wait(self, seconds: float) -> None:
        self._timer = Timer(seconds, self._rest)
        self._timer.daemon = True
        self._timer.start()

    def _rest(self) -> None:
        with self._lock:
            self._timer = None
            if self._recogniser is None:
                return
            left = self.keep_s - (monotonic() - self._used)
            if left > 0.05:
                self._wait(left)
            else:
                self._recogniser = self._pieces = None

    def warm(self) -> None:
        """Load the model now, so it is ready when the person stops talking."""
        with self._lock:
            self._ready()

    def _names(self, names: Iterable[str]) -> str:
        assert self._pieces is not None
        out = []
        for name in dict.fromkeys(" ".join(name.split()) for name in names):
            # The recogniser writes a name in the middle of a sentence with or without its capital.
            for form in dict.fromkeys((name, name[:1].lower() + name[1:])):
                if name and (pieces := self._pieces.split(form)):
                    out.append(pieces)
            if len(out) >= MAX_NAMES:
                break
        return "/".join(out)

    def recognize(
        self, audio: bytes, *, names: Iterable[str] = (), words: bool = False, stop: Event | None = None,
    ) -> tuple[str, list[dict] | None, float]:
        """``(text, timed words or None, seconds)``."""
        samples = _samples(audio)
        peak = int(np.abs(samples.astype(np.int32)).max()) if samples.size else 0
        if peak < 32 or samples.size < RATE // 20:
            return "", [] if words else None, samples.size / RATE
        # Quiet recordings lose words in the model's first stage.
        gain = min(30.0, 0.7 * 32768 / peak)
        with self._lock:
            if stop is not None and stop.is_set():
                raise ProcessorUnavailable("processor_superseded")
            recogniser = self._ready()
            hints = self._names(names)
            stream = recogniser.create_stream(hotwords=hints) if hints else recogniser.create_stream()
            stream.accept_waveform(RATE, samples.astype(np.float32) * (gain / 32768))
            recogniser.decode_stream(stream)
            result = stream.result
        return result.text.strip(), _words(result) if words else None, samples.size / RATE

    def close(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._recogniser = self._pieces = None
