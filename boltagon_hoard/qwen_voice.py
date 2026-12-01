"""Local Qwen3-TTS 0.6B voice cloning on the resident inference thread."""

from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread, current_thread
import time

from .config import setting
from .hoard_link._process import run_hidden
from .hoard_link.gpu import _nvidia_smi
from .hub_client import NO_HUB, HubClient
from .voice_engine import (VoiceHubUnavailable, VoiceInvalidAudio, VoiceSettings, VoiceStopped, check_voice_gpu_uuid, pcm16le,
                           reserve_voice_gpu, resample_pcm16)

WARM_TEXT = "Vale, lo apunto."
# A personal voice prompt stays resident between replies of the same profile for this long after its last use
# (measured: about 190 ms less to the first audio). Only one personal prompt is kept; it is dropped when another
# profile speaks, when its reference file changes or disappears, when it expires, and when the engine closes.
# The model reads a personal reference from a copy named by its content, inside the profile's own cache folder
# (removed with the profile), so a resident prompt always matches the content it was checked against.
PERSONAL_PROMPT_SECONDS = 300
PERSONAL_PROMPT_CHECK_SECONDS = 5
CHUNK_SIZE = 4
GPU_UUID_MASK = re.compile(r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE | re.ASCII)


@dataclass(frozen=True)
class QwenConfig:
    model_dir: Path
    reference_wav: Path
    reference_text: str
    gpu: int = 2
    vram_mb: int = 4_096

    @classmethod
    def from_env(cls) -> QwenConfig:
        model = setting("TTS_QWEN_MODEL_DIR", "").strip()
        wav = setting("TTS_QWEN_REFERENCE_WAV", "").strip()
        text = setting("TTS_QWEN_REFERENCE_TEXT", "").strip()
        if not (model and wav and text):
            raise ValueError("Qwen3-TTS needs a local model directory, a reference WAV and its transcript")
        vram_mb = int(setting("TTS_QWEN_VRAM_MB", "4096"))
        if vram_mb <= 0:
            raise ValueError("Qwen3-TTS requires a positive VRAM budget")
        visible = qwen_cuda_mask()
        if visible and GPU_UUID_MASK.fullmatch(visible):
            cuda_ordinal(0, visible)
            gpu = gpu_admission_index(visible)
        else:
            gpu = int(setting("TTS_QWEN_GPU", "2"))
            if gpu not in (1, 2):
                raise ValueError("Qwen3-TTS requires GPU 1 or 2")
        return cls(Path(model).resolve(), Path(wav).resolve(), text, gpu, vram_mb)

    def cache_revision(self) -> str:
        files = ("model.safetensors", "speech_tokenizer/model.safetensors")
        weights = [(self.model_dir / file).stat() for file in files]
        sizes = [(meta.st_size, meta.st_mtime_ns) for meta in weights]
        reference = hashlib.sha256(self.reference_wav.read_bytes()).hexdigest()
        key = [str(self.model_dir), sizes, reference, self.reference_text, CHUNK_SIZE]
        return "1-" + hashlib.sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()


def qwen_cuda_mask() -> str | None:
    voice_uuid = setting("TTS_CUDA_DEVICE_UUID", None)
    if voice_uuid is None:
        return os.getenv("CUDA_VISIBLE_DEVICES")
    if not GPU_UUID_MASK.fullmatch(voice_uuid):
        raise ValueError("BOLTAGON_TTS_CUDA_DEVICE_UUID must be a single full GPU UUID")
    return voice_uuid


def gpu_admission_index(visible: str) -> int:
    """Resolve the UUID for the Hub's integer lease API, not for CUDA device selection."""
    try:
        query = run_hidden(
            [_nvidia_smi(), f"--id={visible}", "--query-gpu=index,uuid", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=True,
        )
        index, actual = (field.strip() for field in query.stdout.strip().split(","))
        if query.stderr.strip() or not index.isascii() or not index.isdecimal() or actual.lower() != visible.lower():
            raise ValueError("Unexpected GPU identity")
        return int(index)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError("Qwen3-TTS could not resolve the Hub lease index for the selected GPU UUID") from exc


def cuda_ordinal(gpu: int, visible: str | None) -> int:
    if visible and GPU_UUID_MASK.fullmatch(visible):
        expected = setting("TTS_EXPECTED_GPU_UUID", "")
        if visible[4:].lower() != expected.lower().removeprefix("gpu-"):
            raise RuntimeError("Qwen3-TTS CUDA_VISIBLE_DEVICES UUID requires a matching expected GPU UUID")
        return 0
    if gpu not in (1, 2):
        raise ValueError("Qwen3-TTS requires GPU 1 or 2")
    if visible is None:
        return gpu
    devices = visible.split(",")
    if (not all(device.isascii() and device.isdecimal() for device in devices)
            or len(devices) != len(set(devices))):
        raise RuntimeError("Qwen3-TTS requires a numeric CUDA_VISIBLE_DEVICES mapping or a single full GPU UUID")
    if str(gpu) not in devices:
        raise RuntimeError(f"Qwen3-TTS GPU {gpu} is outside CUDA_VISIBLE_DEVICES")
    return devices.index(str(gpu))


class QwenVoiceEngine:
    engine_id = "qwen3-tts"
    sample_rate = 24_000

    def __init__(self, config: QwenConfig, *, hub_client: HubClient = NO_HUB):
        self.config = config
        self._hub_client = hub_client
        self._held = None
        self._torch = None
        self._model = None
        # (prompt key, content signature, expiry on the monotonic clock, profile reference, content copy)
        self._personal = None
        self._personal_lock = Lock()
        self._speaking: dict[tuple, int] = {}  # prompt key -> replies using it right now
        self._sweeper: tuple[Thread, Event] | None = None  # the sweeper and the close signal of its load
        self._closed = Event()  # one per load: an old sweeper never acts on a reopened engine

    @staticmethod
    def _signature(path: str):
        """The reference's content, not its size or date: a replaced file with the same size and time differs."""
        try:
            return hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except OSError:
            return None

    def _done_speaking_locked(self, key) -> None:
        left = self._speaking.get(key, 0) - 1
        if left > 0:
            self._speaking[key] = left
        else:
            self._speaking.pop(key, None)

    @staticmethod
    def _read_reference(reference) -> tuple[bytes | None, str | None]:
        """Read the reference once: its bytes and their signature."""
        try:
            data = Path(reference.wav).read_bytes()
        except OSError:
            return None, None
        return data, hashlib.sha256(data).hexdigest()

    @staticmethod
    def _materialize(copy: Path, data: bytes, signature: str) -> bool:
        """Make sure ``copy`` holds exactly ``data``; on any failure leave no partial file behind."""
        try:
            if copy.is_file() and hashlib.sha256(copy.read_bytes()).hexdigest() == signature:
                return True
        except OSError:
            pass
        partial = copy.with_name(f"{signature}.{os.getpid()}.partial")
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            partial.write_bytes(data)
            os.replace(partial, copy)
            return True
        except OSError:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    @staticmethod
    def _drop_copy(copy: str | None) -> None:
        if copy:
            try:
                Path(copy).unlink(missing_ok=True)
            except OSError:
                pass  # removed with the profile folder in any case

    def _forget_personal_locked(self) -> None:
        if self._personal is not None:
            if self._model is not None:
                self._model._voice_prompt_cache.pop(self._personal[0], None)
            self._drop_copy(self._personal[4])
        self._personal = None

    def _sweep(self, closed: Event) -> None:
        """Drop the resident personal prompt once it expires or its reference changes or vanishes, even while other
        replies (the default voice included) are speaking; only a reply using that prompt right now defers it."""
        while not closed.wait(PERSONAL_PROMPT_CHECK_SECONDS):
            with self._personal_lock:
                if self._personal is None:
                    break
                key, signature, expires, source, _ = self._personal
                if self._speaking.get(key):
                    continue
                if time.monotonic() >= expires or self._signature(source) != signature:
                    self._forget_personal_locked()
                    break
        with self._personal_lock:
            if self._sweeper is not None and self._sweeper[0] is current_thread():
                self._sweeper = None  # only its own entry: a reopened engine may already have a new sweeper

    def load(self, stop: Event) -> None:
        if stop.is_set():
            raise VoiceStopped()
        if not self._hub_client.available:
            raise VoiceHubUnavailable("No Hub client configured for voice synthesis")
        visible = qwen_cuda_mask()
        device = cuda_ordinal(self.config.gpu, visible)
        self._held = reserve_voice_gpu(self.config.vram_mb, gpu=self.config.gpu, hub_client=self._hub_client)
        self._load_device(stop, visible, device)

    def load_reserved(self, stop: Event) -> None:
        """Load in the child after its owner passes the matching lease."""
        visible = os.getenv("CUDA_VISIBLE_DEVICES")
        self._load_device(stop, visible, cuda_ordinal(self.config.gpu, visible))

    def _load_device(self, stop: Event, visible: str | None, device: int) -> None:
        if stop.is_set():
            raise VoiceStopped()
        self._closed = Event()  # a reopened engine sweeps again, with a signal no earlier sweeper waits on

        import torch
        from faster_qwen3_tts import FasterQwen3TTS

        self._torch = torch
        count = torch.cuda.device_count()
        if count <= device or (visible is not None and count != len(visible.split(","))):
            raise RuntimeError("Qwen3-TTS cannot resolve its reserved CUDA device")
        check_voice_gpu_uuid(torch, device)
        torch.cuda.set_device(device)
        self._model = FasterQwen3TTS.from_pretrained(
            str(self.config.model_dir), device=f"cuda:{device}", dtype=torch.bfloat16,
            attn_implementation="sdpa", local_files_only=True,
        )

    def stream_pcm(self, text: str, settings: VoiceSettings, stop: Event) -> Iterator[bytes]:
        if settings.speed != 1.0:
            yield self.synthesize(text, settings, stop)
            return
        yield from self._native_pcm(text, settings, stop)

    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes:
        return resample_pcm16(b"".join(self._native_pcm(text, settings, stop)), settings.speed)

    def _native_pcm(self, text: str, settings: VoiceSettings, stop: Event) -> Iterator[bytes]:
        if stop.is_set():
            raise VoiceStopped()
        assert self._model is not None
        if settings.seed is not None:
            self._torch.manual_seed(settings.seed)
        language = "Spanish" if settings.lang.lower().split("-")[0] == "es" else "English"
        reference = settings.reference
        transcript = reference.transcript if reference else self.config.reference_text
        signature = copy = data = None
        if reference is None:
            wav = str(self.config.reference_wav)
        else:
            data, signature = self._read_reference(reference)
            if signature is not None:
                copy = str(Path(reference.cache_dir) / "prompt" / f"{signature}.wav")
            wav = copy or str(reference.wav)  # without a copy the prompt is used once and never kept
        key = (wav, transcript, False, True)
        with self._personal_lock:
            # The resident prompt goes first (expired, changed, or another profile is about to speak), together
            # with its copy; only then is this reply's copy written, so nothing removes it before the model reads it.
            if self._personal is not None and (
                    time.monotonic() >= self._personal[2] or self._signature(self._personal[3]) != self._personal[1]
                    or (reference is not None and self._personal[0] != key)):
                self._forget_personal_locked()
            self._speaking[key] = self._speaking.get(key, 0) + 1
        if copy is not None and not self._materialize(Path(copy), data, signature):
            with self._personal_lock:
                self._done_speaking_locked(key)
                copy, wav = None, str(reference.wav)
                key = (wav, transcript, False, True)
                self._speaking[key] = self._speaking.get(key, 0) + 1
        data = None
        try:
            blocks = self._model.generate_voice_clone_streaming(
            text=text, language=language, ref_audio=wav, ref_text=transcript,
            xvec_only=False, append_silence=True, chunk_size=CHUNK_SIZE,
        )
        except BaseException:
            with self._personal_lock:
                self._done_speaking_locked(key)
            raise
        try:
            for samples, rate, _ in blocks:
                if stop.is_set():
                    raise VoiceStopped()
                if rate != self.sample_rate:
                    raise VoiceInvalidAudio(f"Expected {self.sample_rate} Hz audio from Qwen3-TTS")
                if pcm := pcm16le(samples):
                    yield pcm
        finally:
            try:
                blocks.close()
            finally:
                with self._personal_lock:
                    self._done_speaking_locked(key)
                    if reference is not None and self._model is not None:
                        if copy is None or self._signature(str(reference.wav)) != signature:
                            # No copy, or the profile changed or vanished while speaking: never keep this prompt.
                            if not self._speaking.get(key):
                                self._model._voice_prompt_cache.pop(key, None)
                                if self._personal is not None and self._personal[0] == key:
                                    self._personal = None
                                if copy is not None:
                                    self._drop_copy(copy)
                        else:
                            # The default prompt is always kept; one personal prompt stays for a while.
                            self._personal = (key, signature, time.monotonic() + PERSONAL_PROMPT_SECONDS,
                                              str(reference.wav), copy)
                            if self._sweeper is None or self._sweeper[1] is not self._closed:
                                closed = self._closed
                                sweeper = Thread(target=self._sweep, args=(closed,), name="voice-prompt-sweeper",
                                                 daemon=True)
                                self._sweeper = (sweeper, closed)
                                sweeper.start()

    def close(self) -> None:
        self._closed.set()  # the sweeper ends now instead of at its next check
        with self._personal_lock:
            self._forget_personal_locked()
        self._model = None
        torch, self._torch = self._torch, None
        held, self._held = self._held, None
        try:
            if torch is not None and torch.cuda.is_initialized():
                gc.collect()
                torch.cuda.empty_cache()
        finally:
            if held is not None:
                held.release()
