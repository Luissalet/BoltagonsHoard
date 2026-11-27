import math
from array import array

import pytest

from cyrano_hoard.voice_quality import PEAK_LIMIT, TARGET_RMS, TakeRejected, check_and_level

RATE = 8000


def tone(amplitude, seconds=0.35):
    return array("h", (round(amplitude * math.sin(2 * math.pi * 200 * n / RATE))
                       for n in range(round(seconds * RATE)))).tobytes()


@pytest.mark.parametrize(("pcm", "reason"), [
    (b"", "empty_audio"),
    (b"\0", "invalid_audio"),
    (bytes(RATE), "silence"),
    (tone(1200) + bytes(RATE * 3) + tone(1200), "long_silence"),
    (array("h", [32767] * 1000).tobytes(), "clipping"),
    (tone(350) + tone(9000), "level_jump"),
])
def test_bad_synthesis_is_rejected(pcm, reason):
    with pytest.raises(TakeRejected, match=reason):
        check_and_level(pcm, RATE)


def test_leveling_matches_gain_and_limits_peaks_without_changing_duration():
    first = array("h", check_and_level(tone(900), RATE))
    second = array("h", check_and_level(tone(12000), RATE))
    for result in (first, second):
        assert math.sqrt(sum(x * x for x in result) / len(result)) == pytest.approx(TARGET_RMS, rel=0.001)
    source = array("h", tone(1000))
    source[0] = 32000
    limited = array("h", check_and_level(source.tobytes(), RATE))
    assert len(limited) == len(source)
    assert max(limited) == PEAK_LIMIT
