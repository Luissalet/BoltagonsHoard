"""Transcribe long recordings on the resident recogniser, one quiet-bounded window at a time."""

from __future__ import annotations

import io
import re
import wave
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from time import monotonic, sleep
from uuid import uuid4

import numpy as np

from .contract import SpeechOptions
from .hoard_link.agentkit import AppError
from .hoard_link.media.stt import is_hallucination
from .processor_stt import MODEL as PROCESSOR_MODEL
from .transcription import SpeechTranscription

RATE = 16_000
WINDOW_S = 24.0
MIN_WINDOW_S = 10.0
QUIET_S = 0.3
# A live turn keeps the recogniser to itself until the person has been silent for this long.
LIVE_HOLD_S = 2.0
SEGMENT_GAP_S = 0.9
SEGMENT_MAX_S = 14.0
SEGMENT_MAX_CHARS = 220
RETRY_CAUSES = {"resident_prewarming", "resident_queue_timeout", "resident_timeout", "resident_superseded"}
RETRY_LIMIT_S = 90.0
RESIDENT_WAIT_S = 40.0
_SENTENCE_END = re.compile(r"[.!?…][\"'»”)\]]*$")


class Cancelled(Exception):
    pass


def _unreadable(exc: Exception | None = None) -> AppError:
    return AppError("invalid_audio", "The file has no audio that can be decoded.", status=422, details={
        "details": {"message_es": "El archivo no contiene audio que se pueda decodificar."}})


def pcm_blocks(source: Path | io.BytesIO, start_s: float = 0.0, end_s: float | None = None) -> Iterator[np.ndarray]:
    """Decode any supported media as mono 16 kHz samples, limited to ``[start_s, end_s)``."""
    try:
        import av
    except ImportError as exc:
        yield from _wav_blocks(source, start_s, end_s, exc)
        return
    first = int(round(start_s * RATE))
    last = None if end_s is None else int(round(end_s * RATE))
    position = 0
    try:
        with av.open(source if isinstance(source, io.BytesIO) else str(source)) as media:
            if not media.streams.audio:
                raise _unreadable()
            resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            stream = media.streams.audio[0]

            def frames():
                for packet in media.demux(stream):
                    try:
                        yield from packet.decode()
                    except av.error.InvalidDataError:
                        # A damaged packet loses its own samples, not the recording.
                        continue
                yield None

            for frame in frames():
                for part in resampler.resample(frame):
                    block = part.to_ndarray().reshape(-1)
                    begin, position = position, position + block.size
                    if position <= first:
                        continue
                    if last is not None and begin >= last:
                        return
                    stop = None if last is None else last - begin
                    yield block[max(0, first - begin):stop]
    except (av.error.FFmpegError, OSError, ValueError) as exc:
        raise _unreadable(exc) from exc


def _wav_blocks(source: Path | io.BytesIO, start_s: float, end_s: float | None, cause: Exception) -> Iterator[np.ndarray]:
    try:
        with wave.open(source if isinstance(source, io.BytesIO) else str(source), "rb") as audio:
            if audio.getframerate() != RATE or audio.getsampwidth() != 2 or audio.getnchannels() != 1:
                raise AppError("decoder_unavailable", "Install the optional speech dependencies to read this file.",
                               status=503) from cause
            audio.setpos(min(audio.getnframes(), int(round(start_s * RATE))))
            left = None if end_s is None else max(0, int(round(end_s * RATE)) - audio.tell())
            while data := audio.readframes(RATE if left is None else min(RATE, left)):
                block = np.frombuffer(data, dtype="<i2")
                if left is not None:
                    left -= block.size
                yield block
    except (wave.Error, EOFError, OSError) as exc:
        raise AppError("decoder_unavailable", "Install the optional speech dependencies to read this file.",
                       status=503) from exc


def _quiet_cut(samples: np.ndarray) -> int:
    """The middle of the quietest stretch in the last part of a full window."""
    frame = int(QUIET_S * RATE / 3)
    start = int(MIN_WINDOW_S * RATE)
    tail = samples[start:]
    count = tail.size // frame
    if count < 3:
        return samples.size
    power = np.square(tail[:count * frame].astype(np.float32)).reshape(count, frame).mean(axis=1)
    smooth = np.convolve(power, np.ones(3) / 3, mode="valid")
    # On equal silence prefer the longest window.
    best = smooth.size - 1 - int(np.argmin(smooth[::-1]))
    return start + best * frame + frame + frame // 2


def windows(blocks: Iterator[np.ndarray]) -> Iterator[tuple[int, np.ndarray]]:
    """Yield ``(offset in samples, samples)`` and cut at silence, never inside a loud stretch when there is a pause."""
    limit = int(WINDOW_S * RATE)
    pending: list[np.ndarray] = []
    size = offset = 0
    for block in blocks:
        pending.append(block)
        size += block.size
        while size >= limit:
            joined = np.concatenate(pending)
            cut = _quiet_cut(joined[:limit])
            yield offset, joined[:cut]
            offset += cut
            pending, size = [joined[cut:]], joined.size - cut
    if size:
        yield offset, np.concatenate(pending)


def wav_bytes(samples: np.ndarray) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", ""))
        audio.writeframes(samples.astype("<i2").tobytes())
    return output.getvalue()


def build_segments(words: list[dict]) -> list[dict]:
    """Group timed words into phrases: a sentence end, a pause or an excessive length closes one."""
    groups: list[list[dict]] = []
    for word in words:
        if not word["word"].strip():
            continue
        group = groups[-1] if groups else None
        if group is not None:
            last = group[-1]
            length = sum(len(item["word"].strip()) + 1 for item in group)
            closed = (
                _SENTENCE_END.search(last["word"].strip())
                or word["start_s"] - last["end_s"] > SEGMENT_GAP_S
                or word["end_s"] - group[0]["start_s"] > SEGMENT_MAX_S
                or length > SEGMENT_MAX_CHARS
                or word.get("language") != last.get("language")
            )
            if not closed:
                group.append(word)
                continue
        groups.append([word])
    result = []
    for group in groups:
        start_ms = max(0, round(group[0]["start_s"] * 1000))
        if result:
            start_ms = max(start_ms, result[-1]["end_ms"])
        result.append({
            "start_ms": start_ms, "end_ms": max(start_ms + 1, round(group[-1]["end_s"] * 1000)),
            "text": " ".join(item["word"].strip() for item in group),
            "language": group[0].get("language") or "",
            "words": [{"word": item["word"].strip(), "start_ms": round(item["start_s"] * 1000),
                       "end_ms": round(item["end_s"] * 1000), "p": item.get("p")} for item in group],
        })
    return result


class LongTranscriber:
    def __init__(self, speech: SpeechTranscription, *, pause: Callable[[float], None] = sleep):
        self.speech = speech
        self.pause = pause

    @property
    def available(self) -> bool:
        if self.speech.processor is not None and self.speech.processor.available:
            return True
        resident = self.speech.resident
        return resident is not None and resident.enabled and resident.health()["state"] not in (
            "disabled", "no_hub", "unavailable",
        )

    def _wait_for_live(self, cancel: Event | None) -> None:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled
            idle = monotonic() - self.speech.last_live_at
            if idle >= LIVE_HOLD_S:
                return
            self.pause(min(0.25, LIVE_HOLD_S - idle))

    def _window(self, samples: np.ndarray, options: SpeechOptions, settings: dict, cancel: Event | None):
        started = monotonic()
        while True:
            self._wait_for_live(cancel)
            try:
                return self.speech.audio_bytes(
                    wav_bytes(samples), ".wav", options, fallback=False, word_timestamps=True, batch=True,
                    resident_wait_s=RESIDENT_WAIT_S, **settings,
                )
            except AppError as exc:
                cause = exc.details.get("cause")
                if cause not in RETRY_CAUSES or monotonic() - started > RETRY_LIMIT_S:
                    raise
                self.pause(1.0)

    def run(
        self, source: Path, options: SpeechOptions, *, start_s: float = 0.0, end_s: float | None = None,
        total_s: float | None = None, initial_prompt: str = "", vad: bool = True, cancel: Event | None = None,
        on_progress: Callable[[float, list[dict]], None] | None = None,
    ) -> dict:
        """Return phrases with times measured from the start of the media, whatever interval was asked for."""
        words: list[dict] = []
        plain: list[dict] = []
        heard: dict[str, float] = {}
        model = None
        position = 0
        settings = {"initial_prompt": initial_prompt, "vad": vad}
        for offset, samples in windows(pcm_blocks(source, start_s, end_s)):
            base = start_s + offset / RATE
            position = offset + samples.size
            if samples.size >= RATE // 10:
                result = self._window(samples, options, settings, cancel)
                model = result.model or model
                timed = [{"word": item.word, "start_s": base + item.start, "end_s": base + item.end,
                          "p": item.probability, "language": result.language}
                         for item in getattr(result, "words", ())]
                if result.text.strip():
                    heard[result.language] = heard.get(result.language, 0.0) + len(result.text)
                if timed:
                    words.extend(timed)
                elif result.text.strip():
                    # The recogniser answered without alignment: keep the text on its own window.
                    plain.append({"start_ms": round(base * 1000), "end_ms": round((base + samples.size / RATE) * 1000),
                                  "text": result.text.strip(), "language": result.language, "words": []})
            if on_progress is not None:
                span = (total_s if total_s is not None else 0.0) - start_s
                fraction = min(0.99, position / RATE / span) if span > 0 else 0.0
                on_progress(fraction, self._merge(words, plain))
        if cancel is not None and cancel.is_set():
            raise Cancelled
        segments = self._merge(words, plain)
        return {
            "language": max(heard, key=heard.get) if heard else options.language.partition("-")[0],
            "duration_s": start_s + position / RATE, "model": model, "segments": segments,
            "text": " ".join(item["text"] for item in segments),
        }

    @staticmethod
    def _merge(words: list[dict], plain: list[dict]) -> list[dict]:
        # Phrases the model is known to invent over silence never reach the transcript.
        found = (item for item in (*build_segments(words), *plain) if not is_hallucination(item["text"], deny_weak=False))
        return sorted(found, key=lambda item: (item["start_ms"], item["end_ms"]))


def subtitle_cues(segments: list[dict], *, max_chars: int = 84, max_s: float = 6.5) -> list[dict]:
    """Short cues for subtitles. Edited phrases keep their interval and share it out by length."""
    cues = []
    for item in segments:
        text = " ".join(item["text"].split())
        if not text:
            continue
        tokens = text.split(" ")
        words = item.get("words") or []
        start, end = item["start_ms"], item["end_ms"]
        if [word["word"] for word in words] == tokens:
            times = [(word["start_ms"], word["end_ms"]) for word in words]
        else:
            total = sum(len(token) + 1 for token in tokens)
            times, used = [], 0
            for token in tokens:
                left = start + (end - start) * used / total
                used += len(token) + 1
                times.append((round(left), round(start + (end - start) * used / total)))
        chunk: list[int] = []
        for index, token in enumerate(tokens):
            length = sum(len(tokens[i]) + 1 for i in chunk) + len(token)
            if chunk and (length > max_chars or times[index][1] - times[chunk[0]][0] > max_s * 1000):
                cues.append((chunk, times, tokens, item))
                chunk = []
            chunk.append(index)
        cues.append((chunk, times, tokens, item))
    return [{"start_s": times[chunk[0]][0] / 1000, "end_s": max(times[chunk[-1]][1], times[chunk[0]][0] + 1) / 1000,
             "text": " ".join(tokens[i] for i in chunk), "speaker": item.get("speaker") or ""}
            for chunk, times, tokens, item in cues]


KEEP_JOBS_S = 3600.0
MAX_WAITING = 50


@dataclass
class _FileJob:
    id: str
    status: str = "queued"
    progress: float = 0.0
    result: dict | None = None
    error: str = ""
    error_es: str = ""
    cancel: Event = field(default_factory=Event)
    finished: Event = field(default_factory=Event)
    finished_at: float = 0.0


class FileJobs:
    """The family's ``transcribe_file`` work on the resident recogniser: kept in memory, with nothing stored."""

    prefix = "boltagon-file-"

    def __init__(self, transcriber: LongTranscriber):
        self.transcriber = transcriber
        self._lock = Lock()
        self._jobs: dict[str, _FileJob] = {}
        self._executor: ThreadPoolExecutor | None = None

    def owns(self, job_id: str) -> bool:
        return job_id.startswith(self.prefix)

    def submit(
        self, path: Path, *, language: str, initial_prompt: str, vad: bool, word_timestamps: bool,
        vocabulary: tuple[str, ...] = (), owned: bool = False,
    ) -> dict:
        """``owned``: the file is ours and goes when the work ends."""
        job = _FileJob(self.prefix + uuid4().hex[:12])
        with self._lock:
            limit = monotonic() - KEEP_JOBS_S
            self._jobs = {key: item for key, item in self._jobs.items()
                          if not item.finished.is_set() or item.finished_at > limit}
            if sum(not item.finished.is_set() for item in self._jobs.values()) >= MAX_WAITING:
                raise AppError("queue_full", "Too many recordings are waiting. Try again in a moment.", status=429)
            self._jobs[job.id] = job
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="boltagon-files")
            self._executor.submit(self._run, job, path, SpeechOptions(language=language, vocabulary=list(vocabulary)),
                                  initial_prompt, vad, word_timestamps, owned)
        return self.view(job.id)

    def _run(self, job: _FileJob, path: Path, options: SpeechOptions, prompt: str, vad: bool, word_timestamps: bool,
             owned: bool) -> None:
        try:
            if job.cancel.is_set():
                raise Cancelled
            job.status = "running"
            total = media_seconds(path)
            result = self.transcriber.run(
                path, options, initial_prompt=prompt, vad=vad, total_s=total, cancel=job.cancel,
                on_progress=lambda fraction, _: setattr(job, "progress", fraction),
            )
            segments = []
            for item in result["segments"]:
                segment = {"start_s": item["start_ms"] / 1000, "end_s": item["end_ms"] / 1000, "text": item["text"]}
                if word_timestamps:
                    segment["words"] = [{"start_s": word["start_ms"] / 1000, "end_s": word["end_ms"] / 1000,
                                         "word": word["word"], "p": word["p"]} for word in item["words"]]
                segments.append(segment)
            job.result = {"language": result["language"], "duration_s": result["duration_s"], "text": result["text"],
                          "segments": segments, "model": result["model"], "note": "", "stats": {},
                          "device": "cpu" if result["model"] == PROCESSOR_MODEL else "cuda"}
            job.status = "done"
        except Cancelled:
            job.status = "cancelled"
        except AppError as exc:
            job.status, job.error = "error", exc.message
            details = exc.details.get("details")
            job.error_es = str(details.get("message_es") or "") if isinstance(details, dict) else ""
        except Exception as exc:  # noqa: BLE001 - the job reports every failure
            job.status, job.error = "error", f"{type(exc).__name__}: {exc}"[:300]
        finally:
            if owned:
                path.unlink(missing_ok=True)
            job.finished_at = monotonic()
            job.finished.set()

    def view(self, job_id: str, wait_s: float = 0) -> dict:
        job = self._jobs.get(job_id)
        if job is None:
            raise AppError("not_found", "This transcription job has expired or never existed.", status=404)
        if wait_s > 0:
            job.finished.wait(wait_s)
        engine = "parakeet" if job.result is not None and job.result["model"] == PROCESSOR_MODEL else "whisper"
        view = {"job_id": job.id, "status": job.status, "progress": round(job.progress, 3), "engine": engine}
        if job.status == "done" and job.result is not None:
            view.update(job.result, progress=1.0)
        if job.error:
            view["error"] = job.error
            if job.error_es:
                view["error_es"] = job.error_es
        return view

    def cancel(self, job_id: str) -> dict:
        self.view(job_id)
        job = self._jobs[job_id]
        job.cancel.set()
        if job.status == "queued":
            job.status = "cancelled"
        return self.view(job_id)

    def close(self) -> None:
        for job in list(self._jobs.values()):
            job.cancel.set()
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)


def media_seconds(path: Path) -> float | None:
    try:
        import av

        with av.open(str(path)) as media:
            return media.duration / 1_000_000 if media.duration else None
    except Exception:  # noqa: BLE001 - only the progress needs it
        return None
