"""Receive live speech on a WebSocket and finalize independently of its lifetime."""

from __future__ import annotations

import asyncio
import io
import wave
from threading import Event
from time import monotonic
from typing import Literal

from anyio import create_task_group
from anyio.to_thread import run_sync
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import Field, ValidationError

from .contract import SpeechOptions, SpeechResult, WireModel
from .hoard_link.agentkit import AppError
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


def _webm_pcm(content: bytes) -> bytes:
    try:
        import av
    except ImportError as exc:
        raise AppError("decoder_unavailable", "Install the optional speech dependencies for WebM/Opus.") from exc
    if not content.startswith(b"\x1a\x45\xdf\xa3"):
        raise AppError("invalid_audio", "A WebM utterance must begin with its container header.")
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    pcm = bytearray()

    def append(frame):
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


def _transcribe(
    speech: SpeechTranscription, content: bytes, options: StreamStart, final: bool, stop: Event | None,
) -> SpeechResult:
    pcm = _webm_pcm(content) if options.encoding == "webm_opus" else content
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        wav.writeframes(pcm)
    return speech.audio_bytes(
        output.getvalue(), ".wav", options, initial_prompt=options.initial_prompt, vad=options.vad,
        fallback=final and options.fallback, timeout_s=8 if final else 2, streaming=True, stop=stop,
    )


class SpeechConnection:
    def __init__(self, socket: WebSocket, speech: SpeechTranscription, decoder: asyncio.Lock, options: StreamStart):
        self.socket = socket
        self.speech = speech
        self.decoder = decoder
        self.options = options
        self.audio = bytearray()
        self.boundary: Boundary | None = None
        self.partial: tuple[int, Event] | None = None
        self.ended = False
        self.changed = asyncio.Event()
        self.texts: list[str] = []
        self.utterance = 1

    async def run(self) -> None:
        failure = None
        async with create_task_group() as tasks:
            async def run_peer(handler):
                nonlocal failure
                try:
                    await handler()
                except (AppError, TimeoutError, WebSocketDisconnect) as exc:
                    failure = exc
                finally:
                    tasks.cancel_scope.cancel()

            tasks.start_soon(run_peer, self._write)
            await run_peer(self._read)
        if failure is not None:
            raise failure

    async def _read(self) -> None:
        while True:
            frame = await asyncio.wait_for(self.socket.receive(), timeout=IDLE_SECONDS)
            if frame["type"] == "websocket.disconnect":
                if self.partial is not None:
                    self.partial[1].set()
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
                if self.partial is not None and self.partial[0] != len(self.audio):
                    self.partial[1].set()
            self.changed.set()

    def _partial_due(self, size: int, previous_size: int, previous_time: float) -> bool:
        if self.options.encoding == "pcm_s16le":
            return size - previous_size >= PCM_BYTES_PER_SECOND * PARTIAL_SECONDS
        return size > previous_size and monotonic() - previous_time >= PARTIAL_SECONDS

    async def _write(self) -> None:
        attempted_size = 0
        attempted_at = monotonic()
        recognized_size = 0
        result = None
        while True:
            await self.changed.wait()
            self.changed.clear()
            size = len(self.audio)
            if self.options.encoding == "pcm_s16le":
                size -= size % 2
            if self.boundary is not None and (size == 0 or recognized_size == size):
                await self._finish(result if size else None)
                attempted_size = recognized_size = 0
                attempted_at = monotonic()
                result = None
                continue
            if not size or (self.boundary is None and not self._partial_due(size, attempted_size, attempted_at)):
                continue

            # Take the latest snapshot only when the single live inference slot is available.
            async with self.decoder:
                snapshot = bytes(self.audio)
                if self.options.encoding == "pcm_s16le" and len(snapshot) % 2:
                    snapshot = snapshot[:-1]
                if not snapshot:
                    continue
                final = self.boundary is not None
                attempted_at, attempted_size = monotonic(), len(snapshot)
                stop = None if final else Event()
                if stop is not None:
                    self.partial = len(snapshot), stop
                try:
                    decoded = await run_sync(_transcribe, self.speech, snapshot, self.options, final, stop)
                except AppError:
                    if final:
                        raise
                    # A growing WebM may not yet have a complete packet; a final may use the family fallback.
                    continue
                finally:
                    self.partial = None
            recognized_size, result = len(snapshot), decoded
            if self.boundary is not None and recognized_size == len(self.audio):
                await self._finish(result)
                attempted_size = recognized_size = 0
                attempted_at = monotonic()
                result = None
            elif self.boundary is None and result.text:
                await self._send_result("partial", result, recognized_size)

    async def _send_result(self, event_type: str, result: SpeechResult, size: int) -> None:
        event = {
            "type": event_type, "scope": "utterance", "utterance": self.utterance,
            "audio_bytes": size, **result.model_dump(mode="json"),
        }
        await self.socket.send_json(event)

    async def _finish(self, result: SpeechResult | None) -> None:
        closing = self.boundary == "end_input"
        size = len(self.audio)
        event = None
        if result is not None:
            self.texts.append(result.text)
            event = {
                "type": "final", "scope": "utterance", "utterance": self.utterance,
                "audio_bytes": size, **result.model_dump(mode="json"),
            }
        self.audio.clear()
        self.boundary = None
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
    decoder = asyncio.Lock()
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
