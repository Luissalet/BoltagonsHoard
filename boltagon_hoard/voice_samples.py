"""CPU processing of locally authorised reference audio."""

from array import array
from functools import lru_cache
from sys import byteorder


class InvalidSelection(ValueError):
    """The requested channel or solo intervals do not match the source WAV."""


def select_samples(
    samples: array, rate: int, channels: int, channel: int | None, keep_ms: list[tuple[int, int]],
) -> tuple[array, list[int]]:
    """Select unprocessed samples and return the end offset of each retained interval."""
    if (channels > 1 and channel is None) or (channel is not None and not 1 <= channel <= channels):
        raise InvalidSelection("channel")
    samples = samples[(channel or 1) - 1::channels] if channels > 1 else samples
    if not keep_ms:
        return samples, []

    selected = array("h")
    ends = []
    previous_end = -1
    for start, end in keep_ms:
        first, last = (start * rate + 999) // 1000, end * rate // 1000
        if not previous_end <= start < end or not 0 <= first < last <= len(samples):
            raise InvalidSelection("intervals")
        selected.extend(samples[first:last])
        ends.append(len(selected))
        previous_end = end
    return selected, ends


def fade_intervals(samples: array, rate: int, ends: list[int]) -> None:
    """Smooth each cut after the retained samples have been inspected."""
    start = 0
    for end in ends:
        fade = min(rate // 200, (end - start) // 2)
        for offset in range(fade):
            weight = offset / fade
            samples[start + offset] = round(samples[start + offset] * weight)
            samples[end - 1 - offset] = round(samples[end - 1 - offset] * weight)
        start = end


def reduce_background(samples: array, rate: int) -> tuple[array, bool]:
    """Attenuate stationary noise where the take has a measurable quiet portion."""
    # Numpy is also used by the local speech runtime. Keep it lazy for unprocessed takes.
    import numpy as np

    fft_size = 1 << (rate // 40 - 1).bit_length()
    hop = fft_size // 2
    if len(samples) < rate // 3:
        return samples, False
    signal = np.asarray(samples, dtype=np.float32)
    tail = (-len(samples)) % hop
    padded = np.pad(signal, (hop, hop + tail))
    frames = np.lib.stride_tricks.sliding_window_view(padded, fft_size)[::hop]
    interior = frames[1:-1]
    power = np.mean(interior * interior, axis=1)
    quiet, voice = np.quantile(power, [0.2, 0.9])
    if quiet < 1.0 or voice < 8.0 * quiet:
        return samples, False

    window = _window(fft_size)
    spectrum = np.fft.rfft(frames * window, axis=1)
    mask = power <= quiet
    noise_power = np.median(np.abs(spectrum[1:-1][mask]) ** 2, axis=0)
    if float(noise_power.sum()) < 1.0:
        return samples, False
    observed = np.abs(spectrum) ** 2
    gain = np.sqrt(np.clip(1.0 - 2.0 * noise_power / np.maximum(observed, 1.0), 0.04, 1.0))

    frames = np.fft.irfft(spectrum * gain, n=fft_size, axis=1) * window
    output = np.zeros_like(padded)
    for index, frame in enumerate(frames):
        offset = index * hop
        output[offset:offset + fft_size] += frame
    values = np.rint(output[hop:hop + len(samples)]).clip(-32768, 32767).astype("<i2")
    cleaned = array("h", values.tobytes())
    if byteorder != "little":
        cleaned.byteswap()
    return cleaned, True


@lru_cache(maxsize=4)
def _window(size: int):
    import numpy as np

    # The two analysis/synthesis windows at a 50% hop sum to one after squaring.
    return np.sqrt(np.hanning(size + 1)[:-1]).astype(np.float32)
