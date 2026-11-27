"""Private stdio engine entry point. The owner publishes the public voice contract."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from contextlib import closing
from pathlib import Path
from queue import Queue
from threading import Event, Lock, Thread

# The configured venv need not contain the service package. The checked-in
# entry point is invoked by absolute path with Python's isolated mode.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cyrano_hoard.voice_job_object import join_voice_job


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
        from cyrano_hoard.qwen_voice import QwenConfig, QwenVoiceEngine

        settings = QwenConfig(**config)
        engine, gpu = QwenVoiceEngine(settings), settings.gpu
    elif request["engine"] == "voxcpm2":
        from cyrano_hoard.vox_voice import GPU_INDEX, VoxConfig, VoxVoiceEngine

        settings = VoxConfig(**config)
        engine, gpu = VoxVoiceEngine(settings), GPU_INDEX
    else:
        raise ValueError("Unknown child voice engine")
    admission = request["admission"]
    if (admission["gpu"] != gpu or admission["vram_mb"] != settings.vram_mb
            or not admission["lease_id"] or os.environ.get("CUDA_VISIBLE_DEVICES") != str(gpu)):
        raise RuntimeError("The voice owner did not pass matching GPU admission")
    return engine


def read_requests(requests: Queue, stops: dict[int, Event], lock: Lock, max_message: int) -> None:
    # Keep the reader off Python's standard stream, which the interpreter
    # may close during a load error while this thread is still in a read.
    with os.fdopen(os.dup(sys.stdin.fileno()), "rb") as source:
        while True:
            try:
                line = source.readline(max_message + 1)
            except OSError:
                os._exit(2)
            if not line:
                # On non-Windows the owner's pipe also serves as a liveness check.
                os._exit(0)
            if len(line) > max_message or not line.endswith(b"\n"):
                os._exit(2)
            try:
                message = json.loads(line)
                operation = message["op"]
                request_id = message["request_id"] if operation in {"cancel", "synthesize"} else None
                if request_id is not None and type(request_id) is not int:
                    raise ValueError("Invalid synthesis request ID")
                if operation in {"cancel", "synthesize"} and request_id is None:
                    raise ValueError("Missing synthesis request ID")
            except (KeyError, TypeError, ValueError):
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
            if operation == "close":
                return


def synthesis_blocks(engine, engine_id: str, message: dict, settings, stop: Event):
    if message["engine_stream"] and engine_id == "qwen3-tts":
        yield from engine.stream_pcm(message["text"], settings, stop)
    else:
        yield engine.synthesize(message["text"], settings, stop)


def main(job_name: str, parent_pid: int) -> int:
    join_voice_job(job_name, parent_pid)
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    # Framework and native diagnostics must never be mistaken for IPC frames.
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    hide_windows_helpers()
    from cyrano_hoard.voice_engine import MAX_VOICE_IPC_MESSAGE, VoiceReference, VoiceSettings, VoiceStopped

    def reply(message: dict) -> None:
        out.write(json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")

    requests: Queue = Queue()
    stops: dict[int, Event] = {}
    lock = Lock()
    reader = Thread(target=read_requests, args=(requests, stops, lock, MAX_VOICE_IPC_MESSAGE), daemon=True)
    reader.start()
    engine = None
    request_engine = None
    try:
        while True:
            message, stop = requests.get()
            operation = message["op"]
            if operation == "close":
                break
            try:
                if operation == "load" and engine is None:
                    request_engine = message["engine"]
                    engine = engine_from_request(message)
                    engine.load_reserved(stop)
                    result = {"ok": True, "pid": os.getpid(), "sample_rate": engine.sample_rate,
                              "memory": resident_memory(engine)}
                elif operation == "synthesize" and engine is not None:
                    request_id = message["request_id"]
                    wire_settings = message["settings"]
                    if reference := wire_settings.get("reference"):
                        reference["wav"] = Path(reference["wav"])
                        reference["cache_dir"] = Path(reference["cache_dir"])
                        wire_settings["reference"] = VoiceReference(**reference)
                    settings = VoiceSettings(**wire_settings)
                    result = {"ok": True}
                    with closing(synthesis_blocks(engine, request_engine, message, settings, stop)) as blocks:
                        for pcm in blocks:
                            if stop.is_set():
                                raise VoiceStopped()
                            if not message["engine_stream"]:
                                result["pcm"] = base64.b64encode(pcm).decode("ascii")
                                continue
                            packet_bytes = engine.sample_rate * 2 * 160 // 1000
                            for offset in range(0, len(pcm), packet_bytes):
                                if stop.is_set():
                                    raise VoiceStopped()
                                packet = pcm[offset:offset + packet_bytes]
                                reply({"ok": True, "request_id": request_id, "more": True,
                                       "pcm": base64.b64encode(packet).decode("ascii")})
                            if stop.is_set():
                                raise VoiceStopped()
                    result["memory"] = resident_memory(engine)
                else:
                    raise ValueError("Unexpected child voice request")
            except VoiceStopped:
                result = {"ok": True, "cancelled": True}
            except Exception as exc:
                result = {"ok": False, "error": type(exc).__name__}
            if operation == "synthesize":
                with lock:
                    stops.pop(message["request_id"])
                    if stop.is_set() and result["ok"]:
                        result = {"ok": True, "cancelled": True}
                reply({**result, "request_id": message["request_id"]})
            else:
                reply(result)
                if operation == "load" and not result.get("pid"):
                    return 1
    finally:
        if engine is not None:
            engine.close()
        out.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], int(sys.argv[2])))
