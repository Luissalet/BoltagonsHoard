"""Private stdio engine entry point. The owner publishes the public voice contract."""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import sys
from contextlib import closing
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from queue import Queue
from threading import Event, Lock, Thread

# The configured venv need not contain the service package. The checked-in
# entry point is invoked by absolute path with Python's isolated mode.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boltagon_hoard.voice_job_object import join_voice_job


LOG = logging.getLogger(__name__)


def hide_windows_helpers() -> None:
    if os.name != "nt":
        return
    import _winapi
    from subprocess import CREATE_NEW_CONSOLE, CREATE_NO_WINDOW, DETACHED_PROCESS

    launch = _winapi.CreateProcess

    def hidden(application, command, process_attributes, thread_attributes, inherit, flags, env, cwd, startup):
        flags = (flags & ~(CREATE_NEW_CONSOLE | DETACHED_PROCESS)) | CREATE_NO_WINDOW
        return launch(application, command, process_attributes, thread_attributes, inherit, flags, env, cwd, startup)

    # Some packaged engines invoke SoX or runtime helpers through the
    # standard library. Apply the same launch policy inside this child only.
    _winapi.CreateProcess = hidden

def resident_memory(engine) -> dict:
    memory = {"rss_bytes": None, "cuda_reserved_bytes": None, "cuda_allocated_bytes": None}
    if os.name == "nt":
        from ctypes import wintypes

        class ProcessMemory(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
                        ("other", ctypes.c_size_t * 6)]

        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        query = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD)
        query.restype = wintypes.BOOL
        counters = ProcessMemory()
        counters.size = ctypes.sizeof(counters)
        if query(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.size):
            memory["rss_bytes"] = counters.working_set
    torch = getattr(engine, "_torch", None)
    if torch is not None and torch.cuda.is_initialized():
        memory["cuda_reserved_bytes"] = torch.cuda.memory_reserved()
        memory["cuda_allocated_bytes"] = torch.cuda.memory_allocated()
    return memory


def engine_from_request(request: dict):
    config = request["config"]
    for key in ("model_dir", "reference_wav"):
        config[key] = Path(config[key])
    if request["engine"] == "qwen3-tts":
        from boltagon_hoard.qwen_voice import QwenConfig, QwenVoiceEngine

        settings = QwenConfig(**config)
        engine, gpu = QwenVoiceEngine(settings), settings.gpu
    elif request["engine"] == "voxcpm2":
        from boltagon_hoard.vox_voice import GPU_INDEX, VoxConfig, VoxVoiceEngine

        settings = VoxConfig(**config)
        engine, gpu = VoxVoiceEngine(settings), GPU_INDEX
    else:
        raise ValueError("Unknown child voice engine")
    admission = request["admission"]
    if (admission["gpu"] != gpu or admission["vram_mb"] != settings.vram_mb
            or not admission["lease_id"]):
        raise RuntimeError("The voice owner did not pass matching GPU admission")
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible != str(gpu):
        from boltagon_hoard.qwen_voice import GPU_UUID_MASK, cuda_ordinal

        if request["engine"] != "qwen3-tts" or not visible or not GPU_UUID_MASK.fullmatch(visible):
            raise RuntimeError("The voice owner did not pass matching GPU admission")
        cuda_ordinal(gpu, visible)
    return engine


def read_message(source, max_message: int) -> dict:
    line = source.readline(max_message + 1)
    if not line:
        # On non-Windows the owner's pipe also serves as a liveness check.
        os._exit(0)
    if len(line) > max_message or not line.endswith(b"\n"):
        raise ValueError("Invalid IPC frame")
    message = json.loads(line)
    if not isinstance(message, dict):
        raise ValueError("Invalid IPC message")
    return message


def read_requests(source, requests: Queue, stops: dict[int, Event], lock: Lock, max_message: int) -> None:
    with source:
        while True:
            try:
                message = read_message(source, max_message)
                operation = message["op"]
                if operation not in {"cancel", "synthesize", "close"}:
                    raise ValueError("Unexpected voice request")
                request_id = None if operation == "close" else message["request_id"]
                if operation != "close" and type(request_id) is not int:
                    raise ValueError("Invalid synthesis request ID")
            except (KeyError, OSError, TypeError, ValueError):
                os._exit(2)
            with lock:
                if operation == "cancel":
                    if stop := stops.get(request_id):
                        stop.set()
                    continue
                stop = Event()
                if operation == "synthesize":
                    if stops:
                        os._exit(2)
                    stops[request_id] = stop
            requests.put((message, stop))
            del message
            if operation == "close":
                return


def synthesis_blocks(engine, engine_id: str, message: dict, settings, stop: Event):
    from boltagon_hoard.voice_engine import VoiceDurationExceeded, VoiceStopped, decode_frame_budget, resample_pcm16
    from boltagon_hoard.voice_runaway import EarlyRunawayDetector, expected_frame_count

    text = message["text"]
    rate = engine.sample_rate
    frame_budget = decode_frame_budget(text, rate)
    byte_budget = frame_budget * 2
    early_guard = EarlyRunawayDetector(rate, expected_frame_count(text, rate))
    if engine_id == "qwen3-tts":
        native = engine.stream_pcm(text, replace(settings, speed=1.0), stop)
    elif settings.style is not None or settings.demo_description is not None:
        native = engine.pcm_chunks(text, stop, seed=settings.seed, settings=settings)
    else:
        native = engine.pcm_chunks(text, stop, seed=settings.seed)
    forward = message["engine_stream"] and engine_id == "qwen3-tts" and settings.speed == 1.0
    buffered = bytearray()
    limited = False
    with closing(native):
        for pcm in native:
            if stop.is_set():
                raise VoiceStopped()
            limited = len(pcm) > byte_budget
            if limited:
                pcm = pcm[:byte_budget]
            if (cutoff := early_guard.cutoff(pcm)) is not None:
                cutoff_frame = frame_budget - byte_budget // 2 + cutoff // 2
                LOG.warning("Early duration guard at %d native frames (hard limit %d)", cutoff_frame, frame_budget)
                pcm = pcm[:cutoff]
                limited = True
            byte_budget -= len(pcm)
            if not forward:
                buffered.extend(pcm)
            elif pcm:
                yield pcm
            if limited:
                break
    if not forward:
        yield resample_pcm16(bytes(buffered), settings.speed)
    if limited:
        raise VoiceDurationExceeded()


def main(job_name: str, parent_pid: int) -> int:
    join_voice_job(job_name, parent_pid)
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    # Framework and native diagnostics must never be mistaken for IPC frames.
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    hide_windows_helpers()
    from boltagon_hoard.voice_engine import (MAX_VOICE_IPC_MESSAGE, VoiceDurationExceeded,
                                           VoiceReference, VoiceSettings, VoiceStopped)

    def reply(message: dict) -> None:
        out.write(json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")

    requests: Queue = Queue()
    stops: dict[int, Event] = {}
    lock = Lock()
    # Own a separate file so shutdown cannot block on Python's stdin buffer.
    source = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    engine = None
    try:
        try:
            initial = read_message(source, MAX_VOICE_IPC_MESSAGE)
            if initial["op"] != "load":
                raise ValueError("Expected voice load request")
            request_engine = initial["engine"]
            engine = engine_from_request(initial)
            engine.load_reserved(Event())
            # Initialize native audio conversion before blocking on the pipe
            # from a second thread. Lazy NumPy loading can stall on Windows.
            import_module("numpy")
            reply({"ok": True, "pid": os.getpid(), "sample_rate": engine.sample_rate,
                   "memory": resident_memory(engine)})
        except Exception as exc:
            source.close()
            reply({"ok": False, "error": type(exc).__name__})
            return 1
        Thread(target=read_requests, args=(source, requests, stops, lock, MAX_VOICE_IPC_MESSAGE),
               daemon=True).start()

        def synthesize_request(message: dict, stop: Event) -> None:
            request_id = message["request_id"]
            try:
                wire_settings = message["settings"].copy()
                if reference := wire_settings.get("reference"):
                    reference = reference.copy()
                    reference["wav"] = Path(reference["wav"])
                    reference["cache_dir"] = Path(reference["cache_dir"])
                    wire_settings["reference"] = VoiceReference(**reference)
                settings = VoiceSettings(**wire_settings)
                result = {"ok": True}
                packet_bytes = engine.sample_rate * 2 * 160 // 1000
                with closing(synthesis_blocks(engine, request_engine, message, settings, stop)) as blocks:
                    for pcm in blocks:
                        if stop.is_set():
                            raise VoiceStopped()
                        if not message["engine_stream"]:
                            result["pcm"] = base64.b64encode(pcm).decode("ascii")
                            continue
                        for offset in range(0, len(pcm), packet_bytes):
                            if stop.is_set():
                                raise VoiceStopped()
                            packet = pcm[offset:offset + packet_bytes]
                            reply({"ok": True, "request_id": request_id, "more": True,
                                   "pcm": base64.b64encode(packet).decode("ascii")})
                        if stop.is_set():
                            raise VoiceStopped()
                result["memory"] = resident_memory(engine)
            except VoiceStopped:
                result = {"ok": True, "cancelled": True}
            except VoiceDurationExceeded:
                result["duration_limited"] = True
            except Exception as exc:
                result = {"ok": False, "error": type(exc).__name__}
            with lock:
                stops.pop(request_id)
                if stop.is_set() and result["ok"]:
                    result = {"ok": True, "cancelled": True}
            reply({**result, "request_id": request_id})

        while True:
            message, stop = requests.get()
            if message["op"] == "close":
                break
            synthesize_request(message, stop)
            del message
    finally:
        if engine is not None:
            engine.close()
        out.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], int(sys.argv[2])))
