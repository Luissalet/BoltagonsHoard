"""Local stock voices on CPU. No downloads or voice references."""

from hashlib import file_digest
from pathlib import Path
from threading import Event

import numpy as np

from .voice_engine import VoiceInvalidAudio, VoiceSettings, VoiceStopped


def model_files(directory: str) -> tuple[Path, Path, str]:
    if not directory or not Path(directory).is_absolute():
        raise ValueError("BOLTAGON_KOKORO_DIR must be an absolute path")
    model = Path(directory) / "kokoro-v1.0.int8.onnx"
    bank = Path(directory) / "voices-v1.0.bin"
    # Keep cached phrases separate across changes to either file.
    with model.open("rb") as weights, bank.open("rb") as voices:
        revision = "1-" + file_digest(weights, "sha256").hexdigest() + file_digest(voices, "sha256").hexdigest()
    return model, bank, revision


class KokoroVoice:
    sample_rate = 24_000
    voices = ("default", "ef_dora", "em_alex", "em_santa", "af_heart", "am_michael", "bf_emma", "bm_george")

    def __init__(self, model: Path, bank: Path):
        self.model = model
        self.bank = bank
        self.runtime = None

    def load(self, stop: Event) -> None:
        if stop.is_set():
            raise VoiceStopped()
        from kokoro_onnx import Kokoro
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(str(self.model), sess_options=options, providers=["CPUExecutionProvider"])
        self.runtime = Kokoro.from_session(session, str(self.bank))

    def synthesize(self, text: str, settings: VoiceSettings, stop: Event) -> bytes:
        if stop.is_set():
            raise VoiceStopped()
        if settings.reference is not None:
            raise ValueError("Only stock voices are supported")
        locale = settings.lang.lower()
        if locale in ("es", "es-es"):
            lang, default = "es", "ef_dora"
        elif locale == "en-gb":
            lang, default = "en-gb", "bf_emma"
        else:
            lang, default = "en-us", "af_heart"
        voice = default if settings.voice == "default" else settings.voice
        samples, rate = self.runtime.create(text, voice=voice, lang=lang, speed=settings.speed)
        if stop.is_set():
            raise VoiceStopped()
        if rate != self.sample_rate or samples.ndim != 1 or not samples.size or not np.isfinite(samples).all():
            raise VoiceInvalidAudio("Expected finite 24 kHz mono samples")
        return np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()

    def close(self) -> None:
        if self.runtime is not None:
            self.runtime.voices.close()
            self.runtime = None
