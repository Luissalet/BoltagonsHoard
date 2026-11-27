"""Private stdio engine entry point. The owner publishes the public voice contract."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from pathlib import Path
from threading import Event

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


def main(job_name: str, parent_pid: int) -> int:
    join_voice_job(job_name, parent_pid)
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    # Framework and native diagnostics must never be mistaken for IPC frames.
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    hide_windows_helpers()
    from cyrano_hoard.voice_engine import MAX_VOICE_IPC_MESSAGE, VoiceReference, VoiceSettings

    def reply(message: dict) -> None:
        out.write(json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")

    stop = Event()
    engine = None
    request_engine = None
    try:
        while True:
            line = sys.stdin.buffer.readline(MAX_VOICE_IPC_MESSAGE + 1)
            if not line:
                # On non-Windows the owner's pipe also serves as a liveness check.
                os._exit(0)
            if len(line) > MAX_VOICE_IPC_MESSAGE or not line.endswith(b"\n"):
                return 2
            message = json.loads(line)
            operation = message["op"]
            if operation == "close":
                break
            try:
                if operation == "load" and engine is None:
                    request_engine = message["engine"]
                    engine = engine_from_request(message)
                    engine.load_reserved(stop)
                    reply({"ok": True, "pid": os.getpid(), "sample_rate": engine.sample_rate,
                           "memory": resident_memory(engine)})
                elif operation == "synthesize" and engine is not None:
                    wire_settings = message["settings"]
                    if reference := wire_settings.get("reference"):
                        reference["wav"] = Path(reference["wav"])
                        reference["cache_dir"] = Path(reference["cache_dir"])
                        wire_settings["reference"] = VoiceReference(**reference)
                    settings = VoiceSettings(**wire_settings)
                    if message["engine_stream"]:
                        text = message["text"]
                        blocks = (engine.stream_pcm(text, settings, stop) if request_engine == "qwen3-tts"
                                  else (engine.synthesize(text, settings, stop),))
                        packet_bytes = engine.sample_rate * 2 * 160 // 1000
                        for pcm in blocks:
                            for offset in range(0, len(pcm), packet_bytes):
                                packet = pcm[offset:offset + packet_bytes]
                                reply({"ok": True, "pcm": base64.b64encode(packet).decode("ascii"), "more": True})
                        reply({"ok": True, "memory": resident_memory(engine)})
                    else:
                        pcm = engine.synthesize(message["text"], settings, stop)
                        reply({"ok": True, "pcm": base64.b64encode(pcm).decode("ascii"),
                               "memory": resident_memory(engine)})
                else:
                    raise ValueError("Unexpected child voice request")
            except Exception as exc:
                reply({"ok": False, "error": type(exc).__name__})
                if operation == "load":
                    return 1
    finally:
        if engine is not None:
            engine.close()
        out.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], int(sys.argv[2])))
