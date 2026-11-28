"""Synthetic waveforms used to check reference extraction and noise reduction."""

import math
import random
from array import array

import pytest

from boltagon_hoard.voice_samples import InvalidSelection, fade_intervals, reduce_background, select_samples


def rms(values):
    return math.sqrt(sum(v * v for v in values) / len(values))


def test_refuses_implicit_stereo_downmix_and_extracts_only_selected_channel():
    audio = array("h", [101, -202, 105, -206, 107, -208])
    with pytest.raises(InvalidSelection, match="channel"):
        select_samples(audio, 24_000, 2, None, [])
    assert select_samples(audio, 24_000, 2, 2, []) == (array("h", [-202, -206, -208]), [])
    with pytest.raises(InvalidSelection, match="channel"):
        select_samples(audio, 24_000, 1, 2, [])


def test_retains_only_solo_intervals_and_never_widens_fractional_edges():
    rate = 22_050
    samples = array("h", [2000]) * rate
    first, last = (101 * rate + 999) // 1000, 226 * rate // 1000
    samples[first:last] = array("h", [1000]) * (last - first)
    output, ends = select_samples(samples, rate, 1, None, [(101, 226)])
    assert output == array("h", [1000]) * (last - first)
    assert ends == [last - first]
    fade_intervals(output, rate, ends)
    assert len(output) == last - first
    assert max(output) == 1000
    assert output[0] == output[-1] == 0
    for invalid in ([(101, 226), (210, 310)], [(100, 1200)], [(101, 101)], [(400, 500), (200, 250)]):
        with pytest.raises(InvalidSelection, match="intervals"):
            select_samples(samples, rate, 1, None, invalid)


@pytest.mark.parametrize("rate", [16_000, 24_000, 48_000])
def test_removes_stationary_noise_without_erasing_synthetic_harmonics(rate):
    rng = random.Random(4142)
    samples = array("h", (rng.randint(-1350, 1350) for _ in range(rate * 2)))
    for n in range(rate // 2, rate * 3 // 2):
        phase = 2 * math.pi * 215 * n / rate
        samples[n] += round(5200 * math.sin(phase) + 1100 * math.sin(2 * phase))
    output, applied = reduce_background(samples, rate)
    assert applied and len(output) == len(samples)
    assert rms(output[:rate // 3]) < rms(samples[:rate // 3]) * 0.65
    centre = slice(3 * rate // 4, 5 * rate // 4)
    assert rms(output[centre]) == pytest.approx(rms(samples[centre]), rel=0.1)


def test_does_not_invent_noise_profile_for_silence_or_noise_without_a_pause():
    rng = random.Random(4142)
    for signal in (array("h", [0]) * 16_000, array("h", (rng.randint(-7000, 7000) for _ in range(16_000)))):
        output, applied = reduce_background(signal, 16_000)
        assert not applied and output == signal
