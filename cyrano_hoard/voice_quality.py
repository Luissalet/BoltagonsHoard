"""Acoustic checks and level matching for a complete PCM16 synthesis take."""

from array import array
from math import sqrt
from sys import byteorder

REVISION = "streamed-pcm-4"
FRAME_S = 0.02
MAX_TAKE_S = 60
MAX_SILENCE_S = 1.2
MAX_EDGE_S = 0.5
VOICE_FLOOR = 32768 * 10 ** (-55 / 20)
TARGET_RMS = 32768 * 10 ** (-20 / 20)
PEAK_LIMIT = int(32768 * 10 ** (-1 / 20))
MAX_GAIN = 10 ** (18 / 20)
JUMP_RATIO = 10 ** (18 / 20)
STEADY_RATIO = 10 ** (6 / 20)
SUSTAINED_FRAMES = 10


class TakeRejected(ValueError):
    """A synthesis take failed a PCM or cache quality check."""


def _pcm_samples(pcm: bytes) -> array:
    samples = array("h")
    samples.frombytes(pcm)
    if byteorder != "little":
        samples.byteswap()
    return samples


class LiveLeveler:
    """Set a take's gain on its first voiced packet and limit peaks as packets arrive."""

    def __init__(self) -> None:
        self.gain: float | None = None
        self._samples = 0
        self._clipped = 0
        self._previous_clipped = False
        self._consecutive_clipping = False

    @property
    def clipped(self) -> bool:
        return self._consecutive_clipping or self._samples > 0 and self._clipped / self._samples >= 0.001

    def apply(self, pcm: bytes) -> bytes:
        if not isinstance(pcm, bytes) or len(pcm) % 2:
            raise TakeRejected("invalid_audio")
        if not pcm:
            raise TakeRejected("empty_audio")
        samples = _pcm_samples(pcm)
        if self.gain is None:
            rms = sqrt(sum(value * value for value in samples) / len(samples))
            if rms >= VOICE_FLOOR:
                peak = max(abs(value) for value in samples)
                self.gain = min(TARGET_RMS / rms, MAX_GAIN, PEAK_LIMIT / peak)
        gain = self.gain if self.gain is not None else 1.0
        for index, value in enumerate(samples):
            clipped = abs(value) >= 32760
            self._consecutive_clipping |= clipped and self._previous_clipped
            self._clipped += clipped
            self._previous_clipped = clipped
            samples[index] = max(-PEAK_LIMIT, min(PEAK_LIMIT, round(value * gain)))
        self._samples += len(samples)
        if byteorder != "little":
            samples.byteswap()
        return samples.tobytes()


def _quiet_edge(samples: array, step: int, *, from_end: bool = False) -> int:
    quiet = 0
    for distance in range(0, len(samples), step):
        start = len(samples) - distance - step if from_end else distance
        block = samples[max(0, start):start + step]
        if sum(value * value for value in block) >= len(block) * VOICE_FLOOR ** 2:
            break
        quiet += len(block)
    return quiet


def _edge_levels(samples: array, step: int, *, from_end: bool = False) -> list[float]:
    # Test only 400 ms comparisons that use samples on both sides of the join.
    frames = min(len(samples) // step, 2 * SUSTAINED_FRAMES - 1) * step
    begin = len(samples) - frames if from_end else 0
    return [sqrt(sum(value * value for value in samples[index:index + step]) / step)
            for index in range(begin, begin + frames, step)]


def check_join(left_tail: bytes, right_head: bytes, sample_rate: int) -> None:
    """Reject long pauses and sustained volume jumps across a phrase join."""
    step = max(1, round(sample_rate * FRAME_S))
    left, right = _pcm_samples(left_tail), _pcm_samples(right_head)
    pause = _quiet_edge(left, step, from_end=True) + _quiet_edge(right, step)
    if pause > round(sample_rate * MAX_SILENCE_S):
        raise TakeRejected("long_silence")
    _reject_level_jump(_edge_levels(left, step, from_end=True) + _edge_levels(right, step))


def _reject_level_jump(levels: list[float]) -> None:
    # Require sustained, relatively steady speech on both sides of a step.
    # An isolated consonant or a change following a pause is not a jump.
    sustained = SUSTAINED_FRAMES
    for index in range(sustained, len(levels) - sustained + 1):
        left = levels[index - sustained:index]
        right = levels[index:index + sustained]
        left_min, right_min = min(left), min(right)
        if min(left_min, right_min) < VOICE_FLOOR:
            continue
        if max(left) > left_min * STEADY_RATIO or max(right) > right_min * STEADY_RATIO:
            continue
        if max(left_min, right_min) > min(max(left), max(right)) * JUMP_RATIO:
            raise TakeRejected("level_jump")


def _inspect_take(pcm: bytes, sample_rate: int) -> tuple[array, float, int]:
    if not isinstance(pcm, bytes) or len(pcm) % 2 or sample_rate <= 0:
        raise TakeRejected("invalid_audio")
    if not pcm:
        raise TakeRejected("empty_audio")
    if len(pcm) > 2 * sample_rate * MAX_TAKE_S:
        raise TakeRejected("audio_too_long")

    samples = _pcm_samples(pcm)
    clipped = 0
    previous_clipped = False
    peak = 0
    for value in samples:
        amplitude = abs(value)
        peak = max(peak, amplitude)
        at_ceiling = amplitude >= 32760
        if at_ceiling and previous_clipped:
            raise TakeRejected("clipping")
        clipped += at_ceiling
        previous_clipped = at_ceiling
    if clipped / len(samples) >= 0.001:
        raise TakeRejected("clipping")

    step = max(1, round(sample_rate * FRAME_S))
    levels = []
    active_energy, active_frames = 0, 0
    quiet_frames = longest_quiet = 0
    for begin in range(0, len(samples), step):
        block = samples[begin:begin + step]
        energy = sum(sample * sample for sample in block)
        level = sqrt(energy / len(block))
        levels.append(level)
        if level >= VOICE_FLOOR:
            active_energy += energy
            active_frames += len(block)
            quiet_frames = 0
        else:
            quiet_frames += len(block)
            longest_quiet = max(longest_quiet, quiet_frames)
    if active_frames < round(sample_rate * 0.08):
        raise TakeRejected("silence")
    if longest_quiet > round(sample_rate * MAX_SILENCE_S):
        raise TakeRejected("long_silence")
    _reject_level_jump(levels)

    return samples, sqrt(active_energy / active_frames), peak


def check_take(pcm: bytes, sample_rate: int) -> None:
    """Check completed audio for disposition in the reusable cache."""
    _inspect_take(pcm, sample_rate)


def check_and_level(pcm: bytes, sample_rate: int) -> bytes:
    """Check the take, apply peak-limited gain and trim excess edge silence."""
    samples, rms, peak = _inspect_take(pcm, sample_rate)
    step = max(1, round(sample_rate * FRAME_S))
    gain = min(TARGET_RMS / rms, MAX_GAIN, PEAK_LIMIT / peak)
    leveled = array("h", (max(-PEAK_LIMIT, min(PEAK_LIMIT, round(value * gain))) for value in samples))
    # Leave room for sentence cadence while preventing two edges from accumulating a long pause.
    leading = _quiet_edge(leveled, step)
    trailing = _quiet_edge(leveled, step, from_end=True)
    if leading + trailing >= len(leveled):
        raise TakeRejected("silence")
    edge = round(sample_rate * MAX_EDGE_S)
    leveled = leveled[max(0, leading - edge):len(leveled) - max(0, trailing - edge)]
    if byteorder != "little":
        leveled.byteswap()
    return leveled.tobytes()


def transcript_matches(expected: str, recognized: str, lang: str) -> bool:
    from .voice_profiles import _reading

    locale = "es-ES" if lang.lower().split("-")[0] == "es" else "en"
    words, amounts = _reading(expected, locale)
    return bool(words) and (words, amounts) == _reading(recognized, locale)


def transcribe_take(speech, pcm: bytes, sample_rate: int, lang: str) -> str | None:
    import base64
    import io
    import wave

    from .contract import Audio, SpeechOptions
    from .hoard_link.agentkit import AppError

    with io.BytesIO() as output:
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, sample_rate, 0, "NONE", ""))
            wav.writeframes(pcm)
        encoded = base64.b64encode(output.getvalue()).decode("ascii")
    try:
        result = speech.upload(Audio(mime_type="audio/wav", data_base64=encoded),
                               SpeechOptions(language=lang), fallback=False)
    except AppError as exc:
        if exc.code != "transcription_unavailable":
            raise
        return None
    return result.text
