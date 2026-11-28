"""Own the Windows inference process, even when the service is terminated abruptly."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from uuid import uuid4


if os.name == "nt":
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def _api(name, result, *arguments):
        function = getattr(_kernel, name)
        function.restype = result
        function.argtypes = arguments
        return function

    _create = _api("CreateJobObjectW", wintypes.HANDLE, ctypes.c_void_p, wintypes.LPCWSTR)
    _open = _api("OpenJobObjectW", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    _set = _api("SetInformationJobObject", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
                ctypes.c_void_p, wintypes.DWORD)
    _assign = _api("AssignProcessToJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE)
    _current = _api("GetCurrentProcess", wintypes.HANDLE)
    _close = _api("CloseHandle", wintypes.BOOL, wintypes.HANDLE)

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("basic", _BasicLimit), ("io", ctypes.c_uint64 * 6),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]


class VoiceJobObject:
    def __init__(self) -> None:
        self.name = ""
        self._handle = None
        if os.name != "nt":
            return
        self.name = f"Local\\BoltagonVoice-{os.getpid()}-{uuid4().hex}"
        self._handle = _create(None, self.name)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimit()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _set(self._handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def close(self) -> None:
        if self._handle:
            handle, self._handle = self._handle, None
            _close(handle)


def join_voice_job(name: str, parent_pid: int) -> None:
    if os.name == "nt":
        # Join in the actual interpreter, not the venv redirector. No heavy
        # libraries may be imported until this succeeds and our handle closes.
        handle = _open(0x0001, False, name)  # JOB_OBJECT_ASSIGN_PROCESS
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not _assign(handle, _current()):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _close(handle)
    elif os.getppid() != parent_pid:
        raise RuntimeError("Voice owner exited before startup")
