"""Receive live speech on a WebSocket and finalize independently of its lifetime."""

from __future__ import annotations

import asyncio
import io
import wave
from dataclasses import asdict, dataclass, field
from threading import Event
from time import monotonic
from typing import Literal

from anyio import CapacityLimiter, create_task_group
from anyio.to_thread import run_sync
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import Field, ValidationError

from .contract import SpeechOptions, SpeechResult, WireModel
from .hoard_link.agentkit import AppError
from .resident_stt import LiveSpeechPhases
from .transcription import SpeechTranscription

VERSION = "cyrano.speech.stream/v0"
SAMPLE_RATE = 16_000
PCM_BYTES_PER_SECOND = SAMPLE_RATE * 2
MAX_UTTERANCE_SECONDS = 30
MAX_UTTERANCE_BYTES = PCM_BYTES_PER_SECOND * MAX_UTTERANCE_SECONDS
MAX_FRAME_BYTES = 256 * 1024
MAX_CONTROL_BYTES = 32 * 1024
MAX_UTTERANCES = 100
MAX_CONNECTIONS = 4
IDLE_SECONDS = 60
PARTIAL_SECONDS = 1.0
Encoding = Literal["pcm_s16le", "webm_opus"]
Boundary = Literal["end_utterance", "end_input"]


class StreamStart(SpeechOptions):
    type: Literal["start"]
    version: Literal["cyrano.speech.stream/v0"]
    encoding: Encoding
    initial_prompt: str = Field(default="", max_length=1000)
    vad: bool = True
    fallback: bool = True


class StreamBoundary(WireModel):
    type: Boundary


def _check_partial(stop: Event | None) -> None:
    if stop is not None and stop.is_set():
        raise AppError("resident_superseded", "A confirmed utterance superseded this partial.")


def _webm_pcm(content: bytes, stop: Event | None) -> bytes:
    try:
        import av
    except ImportError as exc:
        raise AppError("decoder_unavailable", "Install the optional speech dependencies for WebM/Opus.") from exc
    if not content.startswith(b"\x1a\x45\xdf\xa3"):
        raise AppError("invalid_audio", "A WebM utterance must begin with its container header.")
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    pcm = bytearray()

    def append(frame):
        _check_partial(stop)
        pcm.extend(bytes(frame.planes[0])[:frame.samples * 2])
        if len(pcm) > MAX_UTTERANCE_BYTES:
            raise AppError("audio_too_long", "An utterance may contain at most 30 seconds of audio.")

    try:
        with av.open(io.BytesIO(content), format="webm") as container:
            if len(container.streams) != 1 or not container.streams.audio or container.streams.audio[0].codec_context.name != "opus":
                raise AppError("invalid_audio", "Provide WebM with one Opus audio stream.")
            for frame in container.decode(audio=0):
                for converted in resampler.resample(frame):
                    append(converted)
            for converted in resampler.resample(None):
                append(converted)
    except (av.FFmpegError, ValueError) as exc:
        raise AppError("invalid_audio", "Could not decode the WebM/Opus audio.") from exc
    if not pcm:
        raise AppError("invalid_audio", "The WebM container contains no decodable audio.")
    return bytes(pcm)


@dataclass
class StreamTiming:
    requested_at: float
    partial: bool = False
    dispatched_at: float = 0.0
    worker_at: float = 0.0
    normalized_at: float = 0.0
    resident: LiveSpeechPhases = field(default_factory=LiveSpeechPhases)

    def final_fields(self, boundary_at: float, partial_drain_ms: float | None) -> dict:
        return {
            "boundary_to_final_ms": (monotonic() - boundary_at) * 1000,
            "boundary_to_dispatch_ms": max(0.0, self.dispatched_at - boundary_at) * 1000,
            "slot_wait_ms": (self.dispatched_at - self.requested_at) * 1000,
            "worker_wait_ms": (self.worker_at - self.dispatched_at) * 1000,
            "audio_prepare_ms": (self.normalized_at - self.worker_at) * 1000,
            "partial_drain_ms": partial_drain_ms,
            "reused_partial": self.partial,
            "resident": asdict(self.resident),
        }


class LiveDecoder:
    def __init__(self):
        self.slot = asyncio.Lock()
        self.worker = CapacityLimiter(1)
        self.finals: set[SpeechConnection] = set()
        self.partial: tuple[SpeechConnection, int, Event] | None = None

    def prioritize(self, connection: SpeechConnection) -> None:
        self.finals.add(connection)
        if self.partial is not None:
            owner, size, stop = self.partial
            if owner not in self.finals or size != len(owner.audio):
                stop.set()

    def cancel_partial(self, connection: SpeechConnection) -> None:
        if self.partial is not None and self.partial[0] is connection:
            self.partial[2].set()


def _transcribe(
    speech: SpeechTranscription, content: bytes, options: StreamStart, final: bool, stop: Event | None,
    timing: StreamTiming,
) -> SpeechResult:
    timing.worker_at = monotonic()
    _check_partial(stop)
    pcm = _webm_pcm(content, stop) if options.encoding == "webm_opus" else content
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        wav.writeframes(pcm)
    timing.normalized_at = monotonic()
    _check_partial(stop)
    return speech.audio_bytes(
        output.getvalue(), ".wav", options, initial_prompt=options.initial_prompt, vad=options.vad,
        fallback=final and options.fallback, timeout_s=8 if final else 2, streaming=True, stop=stop,
        live_phases=timing.resident,
    )


class SpeechConnection:
    def __init__(self, socket: WebSocket, speech: SpeechTranscription, decoder: LiveDecoder, options: StreamStart):
        self.socket = socket
        self.speech = speech
        self.decoder = decoder
        self.options = options
        self.audio = bytearray()
        self.boundary: Boundary | None = None
        self.boundary_at: float | None = None
        self.partial_drain_ms: float | None = None
        self.partial_interval = PARTIAL_SECONDS
        self.ended = False
        self.changed = asyncio.Event()
        self.texts: list[str] = []
        self.utterance = 1

    async def run(self) -> None:
        failure = None
        try:
            async with create_task_group() as tasks:
                async def run_peer(handler):
                    nonlocal failure
                    try:
                        await handler()
                    except (AppError, TimeoutError, WebSocketDisconnect) as exc:
                        failure = exc
                    finally:
                        self.decoder.cancel_partial(self)
                        tasks.cancel_scope.cancel()

                tasks.start_soon(run_peer, self._write)
                await run_peer(self._read)
        finally:
            self.decoder.finals.discard(self)
        if failure is not None:
            raise failure

    async def _read(self) -> None:
        while True:
            frame = await asyncio.wait_for(self.socket.receive(), timeout=IDLE_SECONDS)
            if frame["type"] == "websocket.disconnect":
                return
            if self.ended:
                raise AppError("input_ended", "The session has already received end_input.")
            if self.boundary is not None:
                raise AppError("utterance_finalizing", "Wait for the final utterance before sending more input.")
            if (audio := frame.get("bytes")) is not None:
                if self.utterance > MAX_UTTERANCES or len(self.audio) + len(audio) > MAX_UTTERANCE_BYTES:
                    raise AppError("audio_too_long", "The audio exceeds the utterance or session limit.")
                if not 0 < len(audio) <= MAX_FRAME_BYTES:
                    raise AppError("invalid_audio", "An audio message must contain between 1 byte and 256 KiB.")
                self.audio.extend(audio)
            else:
                self.boundary = _control(frame, StreamBoundary).type
                if self.boundary == "end_utterance" and not self.audio:
                    raise AppError("invalid_audio", "Send audio before ending an utterance.")
                if self.options.encoding == "pcm_s16le" and len(self.audio) % 2:
                    raise AppError("invalid_audio", "PCM audio must end on a complete 16-bit sample.")
                self.boundary_at = monotonic()
                self.decoder.prioritize(self)
            self.changed.set()

    def _partial_due(self, size: int, previous_size: int, previous_time: float) -> bool:
        if self.options.encoding == "pcm_s16le":
            return size - previous_size >= PCM_BYTES_PER_SECOND * self.partial_interval
        return size > previous_size and monotonic() - previous_time >= self.partial_interval

    async def _write(self) -> None:
        attempted_size = 0
        attempted_at = monotonic()
        recognized_size = 0
        result = None
        result_timing = None
        while True:
            await self.changed.wait()
            self.changed.clear()
            size = len(self.audio)
            if self.options.encoding == "pcm_s16le":
                size -= size % 2
            if self.boundary is not None and (size == 0 or recognized_size == size):
                await self._finish(result if size else None, result_timing)
                attempted_size = recognized_size = 0
                attempted_at = monotonic()
                result = result_timing = None
                continue
            if not size or (self.boundary is None and not self._partial_due(size, attempted_size, attempted_at)):
                continue

            final = self.boundary is not None
            # A speculative read may use a free slot but never queues ahead of a final.
            if not final and (self.decoder.finals or self.decoder.slot.locked()):
                continue
            timing = StreamTiming(monotonic())
            async with self.decoder.slot:
                final = self.boundary is not None
                if not final and self.decoder.finals:
                    continue
                timing.partial = not final
                snapshot = bytes(self.audio)
                if self.options.encoding == "pcm_s16le" and len(snapshot) % 2:
                    snapshot = snapshot[:-1]
                if not snapshot:
                    continue
                timing.dispatched_at = monotonic()
                attempted_at, attempted_size = timing.dispatched_at, len(snapshot)
                stop = None if final else Event()
                if stop is not None:
                    self.decoder.partial = self, len(snapshot), stop
                try:
                    decoded = await run_sync(
                        _transcribe, self.speech, snapshot, self.options, final, stop, timing,
                        limiter=self.decoder.worker,
                    )
                except AppError:
                    if final:
                        raise
                    # A growing WebM may not yet have a complete packet; a final may use the family fallback.
                    continue
                finally:
                    if stop is not None:
                        self.decoder.partial = None
                        if stop.is_set() and self.boundary_at is not None:
                            self.partial_drain_ms = (monotonic() - self.boundary_at) * 1000
                        elif not stop.is_set():
                            # Leave time for finals when speculative native work starts to run behind.
                            elapsed = monotonic() - timing.dispatched_at
                            self.partial_interval = max(PARTIAL_SECONDS, 2 * elapsed)
            recognized_size, result, result_timing = len(snapshot), decoded, timing
            if self.boundary is not None and recognized_size == len(self.audio):
                await self._finish(result, result_timing)
                attempted_size = recognized_size = 0
                attempted_at = monotonic()
                result = result_timing = None
            elif self.boundary is None and result.text:
                await self._send_result("partial", result, recognized_size)

    async def _send_result(self, event_type: str, result: SpeechResult, size: int) -> None:
        event = {
            "type": event_type, "scope": "utterance", "utterance": self.utterance,
            "audio_bytes": size, **result.model_dump(mode="json"),
        }
        await self.socket.send_json(event)

    async def _finish(self, result: SpeechResult | None, timing: StreamTiming | None) -> None:
        closing = self.boundary == "end_input"
        size = len(self.audio)
        event = None
        if result is not None:
            assert timing is not None and self.boundary_at is not None
            self.texts.append(result.text)
            event = {
                "type": "final", "scope": "utterance", "utterance": self.utterance,
                "audio_bytes": size, **result.model_dump(mode="json"),
                "stream_timing": timing.final_fields(self.boundary_at, self.partial_drain_ms),
            }
        self.audio.clear()
        self.boundary = None
        self.boundary_at = self.partial_drain_ms = None
        self.partial_interval = PARTIAL_SECONDS
        self.decoder.finals.discard(self)
        self.utterance += 1
        self.ended = closing
        if event is not None:
            await self.socket.send_json(event)
        if closing:
            await self.socket.send_json({
                "type": "final", "scope": "session", "utterances": len(self.texts),
                "text": " ".join(text for text in self.texts if text),
            })


def _control(frame, model):
    text = frame.get("text")
    if text is None or len(text.encode("utf-8")) > MAX_CONTROL_BYTES:
        raise AppError("invalid_message", "Provide a JSON control message of at most 32 KiB.")
    try:
        return model.model_validate_json(text)
    except ValidationError as exc:
        raise AppError("invalid_message", "The control message does not match the speech stream protocol.") from exc


def speech_stream_routes(speech: SpeechTranscription) -> APIRouter:
    router = APIRouter()
    decoder = LiveDecoder()
    active = 0

    @router.websocket("/api/speech/stream")
    async def stream(socket: WebSocket):
        nonlocal active
        if active >= MAX_CONNECTIONS:
            await socket.close(code=1013)
            return
        active += 1
        try:
            await socket.accept()
            start = await asyncio.wait_for(socket.receive(), timeout=IDLE_SECONDS)
            if start["type"] == "websocket.disconnect":
                return
            options = _control(start, StreamStart)
            await socket.send_json({"type": "ready", "version": VERSION})
            await SpeechConnection(socket, speech, decoder, options).run()
        except WebSocketDisconnect:
            pass
        except TimeoutError:
            await socket.close(code=1000, reason="idle")
        except AppError as exc:
            await socket.send_json({"type": "error", "code": exc.code, "message": exc.message, **exc.details})
            await socket.close(code=1011 if exc.status >= 500 else 1008)
        finally:
            active -= 1

    return router
