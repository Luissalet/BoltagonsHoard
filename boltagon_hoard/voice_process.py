"""Service-side proxy for the one owned, blocking inference process."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import os
import subprocess
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic

from .config import setting
from .hub_client import HubClient
from .voice_engine import (MAX_VOICE_IPC_MESSAGE, VoiceDurationExceeded, VoiceHubUnavailable, VoiceSettings, VoiceStopped,
                           VoiceWorkerUnavailable, reserve_voice_gpu)
from .voice_job_object import VoiceJobObject

WORKER = Path(__file__).with_name("voice_worker.py")
CLOSE_GRACE_S = 3.0
CANCEL_GRACE_S = 2.0
EOF_GRACE_S = 2.0
EXIT_WAIT_S = 6.0
LEASE_WATCH_INTERVAL_S = 0.25
LOG = logging.getLogger(__name__)


def configured_timeout(name: str, default: float) -> float:
    seconds = float(setting(name, str(default)))
    if not math.isfinite(seconds) or not 0.1 <= seconds <= 900:
        raise ValueError(f"BOLTAGON_{name} must be between 0.1 and 900 seconds")
    return seconds


class ProcessVoiceEngine:
    def __init__(self, python: Path, *, engine_id: str, sample_rate: int, config, gpu: int,
                 hub_client: HubClient, load_timeout: float, call_timeout: float,
                 worker: Path = WORKER):
        self.python = python
        self.engine_id = engine_id
        self.sample_rate = sample_rate
        self.config = config
        self.gpu = gpu
        self.hub_client = hub_client
        self.load_timeout = load_timeout
        self.call_timeout = call_timeout
        self.worker = worker
        self._process: subprocess.Popen | None = None
        self._job: VoiceJobObject | None = None
        self._held = None
        self._requests: Queue = Queue()
        self._replies: Queue = Queue()
        self._dispose = Lock()
        self._reader: Thread | None = None
        self._writer: Thread | None = None
        self._watcher: Thread | None = None
        self._child_pid: int | None = None
        self._exit_code: int | None = None
        self._memory: dict | None = None
        self._stopping = Event()
        self._finished = Event()
        self._lost_lease = Event()
        self._synthesis_id = 0

    def load(self, stop: Event) -> None:
        if stop.is_set():
            raise VoiceStopped()
        if not self.hub_client.available:
            raise VoiceHubUnavailable("No Hub client configured for voice synthesis")
        from .qwen_voice import GPU_UUID_MASK, cuda_ordinal, qwen_cuda_mask

        visible = qwen_cuda_mask() if self.engine_id == "qwen3-tts" else os.getenv("CUDA_VISIBLE_DEVICES")
        cuda_ordinal(self.gpu, visible)
        mask = str(self.gpu)
        if visible and GPU_UUID_MASK.fullmatch(visible):
            if self.engine_id != "qwen3-tts":
                raise RuntimeError("A voice GPU UUID mask requires Qwen3-TTS")
            mask = visible
        self._held = reserve_voice_gpu(self.config.vram_mb, gpu=self.gpu, hub_client=self.hub_client)
        try:
            if stop.is_set():
                raise VoiceStopped()
            if not getattr(self._held, "lease_id", None):
                raise VoiceWorkerUnavailable("missing_gpu_admission")
            admission = {"lease_id": self._held.lease_id, "gpu": self.gpu, "vram_mb": self.config.vram_mb}
            self._job = VoiceJobObject()
            env = os.environ | {"CUDA_VISIBLE_DEVICES": mask, "HOARD_HUB_AUTOSTART": "0",
                                "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            command = [str(self.python), "-I", "-B", "-u", str(self.worker), self._job.name, str(os.getpid())]
            flags = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == "nt" else 0
            self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             env=env, creationflags=flags)
            self._reader = Thread(target=self._read, name="voice-child-pipe", daemon=True)
            self._writer = Thread(target=self._write, name="voice-child-input", daemon=True)
            self._watcher = Thread(target=self._watch, name="voice-child-exit", daemon=True)
            self._writer.start()
            self._reader.start()
            self._watcher.start()
            config = {key: str(value) if isinstance(value, Path) else value for key, value in asdict(self.config).items()}
            reply = self._exchange({"op": "load", "engine": self.engine_id, "config": config,
                                    "admission": admission}, stop, self.load_timeout)
            if reply.get("sample_rate") != self.sample_rate or not isinstance(reply.get("pid"), int):
                raise VoiceWorkerUnavailable("invalid_worker_ready")
            self._child_pid = reply["pid"]
        except OSError as exc:
            self._finish(graceful=False)
            raise VoiceWorkerUnavailable(type(exc).__name__) from exc
        except BaseException:
            self._finish(graceful=False)
            raise

    def _read(self) -> None:
        process = self._process
        assert process is not None and process.stdout is not None
        try:
            while line := process.stdout.readline(MAX_VOICE_IPC_MESSAGE + 1):
                if len(line) > MAX_VOICE_IPC_MESSAGE or not line.endswith(b"\n"):
                    break
                self._replies.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            try:
                self._finish(graceful=False, from_reader=True)
            except VoiceWorkerUnavailable:
                LOG.exception("Voice pipe closed before process exit could be confirmed")
            finally:
                process.stdout.close()
                self._replies.put(None)

    @property
    def lease_lost(self) -> bool:
        held = self._held
        if held is not None and held.state == "lost":
            self._lost_lease.set()
        return self._lost_lease.is_set()

    def _watch(self) -> None:
        process = self._process
        assert process is not None
        while not self.lease_lost:
            try:
                process.wait(timeout=LEASE_WATCH_INTERVAL_S)
                break
            except subprocess.TimeoutExpired:
                continue
        # A helper retaining a pipe handle cannot delay cleanup after exit or loss of admission.
        self._finish(graceful=False)

    def _write(self) -> None:
        process = self._process
        assert process is not None and process.stdin is not None
        try:
            while request := self._requests.get():
                if self.lease_lost:
                    break
                process.stdin.write(request)
                process.stdin.flush()
        except (OSError, ValueError):
            # The reply reader owns EOF and waits for the actual exit status.
            pass
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass

    def _send(self, request: dict) -> None:
        if self.lease_lost:
            raise VoiceWorkerUnavailable("worker_lease_lost")
        process = self._process
        if process is None or process.stdin is None or process.poll() is not None:
            raise VoiceWorkerUnavailable("worker_exited")
        data = json.dumps(request, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
        if len(data) > MAX_VOICE_IPC_MESSAGE:
            raise VoiceWorkerUnavailable("worker_request_too_large")
        self._requests.put(data)

    def _receive(self, stop: Event | None, deadline: float, *, request_id: int | None = None,
                 accept_error: bool = False) -> dict:
        while True:
            if stop is not None and stop.is_set():
                raise VoiceStopped()
            if self.lease_lost:
                raise VoiceWorkerUnavailable("worker_lease_lost")
            remaining = deadline - monotonic()
            if remaining <= 0:
                self._finish(graceful=False)
                raise VoiceWorkerUnavailable("worker_timeout")
            try:
                reply = self._replies.get(timeout=min(remaining, 0.05))
            except Empty:
                continue
            if self.lease_lost:
                raise VoiceWorkerUnavailable("worker_lease_lost")
            if isinstance(reply, dict) and reply.get("request_id") != request_id:
                self._finish(graceful=False)
                raise VoiceWorkerUnavailable("worker_protocol_error")
            if not isinstance(reply, dict) or (reply.get("ok") is not True and not accept_error):
                cause = reply.get("error") if isinstance(reply, dict) else "worker_exited"
                raise VoiceWorkerUnavailable(cause if isinstance(cause, str) and cause.isidentifier()
                                             else "worker_protocol_error")
            if "memory" in reply:
                self._memory = reply["memory"]
            return reply

    def _exchange(self, request: dict, stop: Event, timeout: float) -> dict:
        if stop.is_set():
            raise VoiceStopped()
        self._send(request)
        return self._receive(stop, monotonic() + timeout)

    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes:
        return b"".join(self._synthesis(text, settings, stop, stream=False))

    def stream_pcm(self, text: str, settings: VoiceSettings, stop: Event) -> Iterator[bytes]:
        return self._synthesis(text, settings, stop, stream=True)

    def _cancel_synthesis(self, request_id: int) -> None:
        deadline = monotonic() + CANCEL_GRACE_S
        try:
            self._send({"op": "cancel", "request_id": request_id})
            # The next synthesis must not see any PCM from this one.
            while self._receive(None, deadline, request_id=request_id, accept_error=True).get("more"):
                pass
        except VoiceWorkerUnavailable:
            self._finish(graceful=False)

    def _synthesis(self, text: str, settings: VoiceSettings, stop: Event, *, stream: bool) -> Iterator[bytes]:
        if stop.is_set():
            raise VoiceStopped()
        wire_settings = asdict(settings)
        if settings.reference is not None:
            wire_settings["reference"]["wav"] = str(settings.reference.wav)
            wire_settings["reference"]["cache_dir"] = str(settings.reference.cache_dir)
        self._synthesis_id += 1
        request_id = self._synthesis_id
        self._send({"op": "synthesize", "request_id": request_id, "text": text,
                    "settings": wire_settings, "engine_stream": stream})
        deadline = monotonic() + self.call_timeout
        terminal = False
        try:
            while True:
                reply = self._receive(stop, deadline, request_id=request_id)
                more = reply.get("more", False)
                terminal = not more
                if stop.is_set() or reply.get("cancelled"):
                    raise VoiceStopped()
                if "pcm" in reply:
                    pcm = base64.b64decode(reply["pcm"], validate=True)
                    if not pcm or len(pcm) % 2:
                        raise ValueError("Invalid PCM16 frame")
                    yield pcm
                elif more:
                    raise ValueError("Missing PCM16 frame")
                if not more:
                    if reply.get("duration_limited") is True:
                        raise VoiceDurationExceeded()
                    return
        except (VoiceStopped, GeneratorExit):
            if not terminal:
                self._cancel_synthesis(request_id)
            raise
        except (binascii.Error, TypeError, ValueError) as exc:
            self._finish(graceful=False)
            raise VoiceWorkerUnavailable("invalid_worker_audio") from exc

    def _finish(self, *, graceful: bool, from_reader: bool = False) -> None:
        with self._dispose:
            if self._finished.is_set():
                return
            self._stopping.set()
            process = self._process
            job, self._job = self._job, None
            if process is not None:
                if graceful and process.poll() is None:
                    try:
                        self._send({"op": "close"})
                        process.wait(timeout=CLOSE_GRACE_S)
                    except (VoiceWorkerUnavailable, subprocess.TimeoutExpired):
                        pass
                if from_reader and process.poll() is None:
                    try:
                        process.wait(timeout=EOF_GRACE_S)
                    except subprocess.TimeoutExpired:
                        pass
            if job is not None:
                job.close()
            if process is not None:
                if process.poll() is None:
                    process.kill()
                try:
                    self._exit_code = process.wait(timeout=EXIT_WAIT_S)
                except subprocess.TimeoutExpired as exc:
                    raise VoiceWorkerUnavailable("worker_exit_timeout") from exc
                self._requests.put(None)
                if process.stdout is not None and (from_reader or self._reader is None):
                    process.stdout.close()
            self._memory = None
            try:
                if self._held is not None:
                    held = self._held
                    # Keep the revocation visible to readers after relinquishing the lease.
                    if held.state == "lost":
                        self._lost_lease.set()
                    self._held = None
                    held.release()
            finally:
                self._finished.set()

    def close(self) -> None:
        self._finish(graceful=True)
        if self._reader is not None:
            self._reader.join(timeout=EXIT_WAIT_S)
            if not self._reader.is_alive() and self._process is not None and self._process.stdout is not None:
                self._process.stdout.close()
        if self._writer is not None:
            self._writer.join(timeout=EXIT_WAIT_S)
        if self._watcher is not None:
            self._watcher.join(timeout=EXIT_WAIT_S)

    def process_status(self) -> dict:
        process = self._process
        code = process.poll() if process is not None else self._exit_code
        running = process is not None and code is None and not self._finished.is_set()
        state = "stopped"
        if running:
            if self.lease_lost or self._stopping.is_set():
                state = "stopping"
            else:
                state = "ready" if self._child_pid else "starting"
        return {"mode": "child", "state": state,
                "pid": (self._child_pid or process.pid) if running else None,
                "last_pid": self._child_pid or (process.pid if process is not None else None),
                "exit_code": code, "gpu": self.gpu, "memory": self._memory if running else None}
