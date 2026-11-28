from threading import Event
from types import SimpleNamespace

import pytest

from boltagon_hoard.voice_engine import VoiceDurationExceeded, VoiceSettings, VoiceStopped
from boltagon_hoard.voice_worker import synthesis_blocks


RATE = 8_000
WINDOW = RATE // 50
SETTINGS = VoiceSettings("default", "es-ES", 1.0)
TEXT = "Hola."
LOOP = [160, 860, 1300, 650, 410, 180, 95, 430, 1150, 1500, 670, 210]


def windows(amplitudes):
    return b"".join(amplitude.to_bytes(2, "little", signed=True) * WINDOW for amplitude in amplitudes)


def as_fragments(pcm):
    # Boundaries of native packets are deliberately unrelated to analysis windows.
    step = 113 * 2
    return (pcm[offset:offset + step] for offset in range(0, len(pcm), step))


@pytest.mark.parametrize(("tail", "observed_windows"), [
    (windows([0] * 100), 60),
    (windows(LOOP * 8), 48),
], ids=["silence", "repetition"])
def test_worker_cuts_sustained_artifacts_before_hard_cap(tail, observed_windows):
    prefix = windows([1800] * 100)  # First 2 s are forwarded without inspection.
    closed = []

    def native(text, settings, stop):
        try:
            yield prefix[:320]
            yield from as_fragments(prefix[320:] + tail)
        finally:
            closed.append(True)

    engine = SimpleNamespace(sample_rate=RATE, stream_pcm=native)
    stream = synthesis_blocks(engine, "qwen3-tts", {"text": TEXT, "engine_stream": True}, SETTINGS, Event())
    blocks = [next(stream)]
    assert blocks[0] == prefix[:320] and not closed
    with pytest.raises(VoiceDurationExceeded):
        while True:
            blocks.append(next(stream))
    output = b"".join(blocks)
    assert output == prefix + tail[:observed_windows * WINDOW * 2]
    assert len(output) < 6 * RATE * 2
    assert closed == [True]


@pytest.mark.parametrize("tail", [
    windows([0] * 45 + [1300] + [0] * 45),
    windows([1200] * 100),
    windows(LOOP * 2),
], ids=["interrupted-quiet", "steady-voicing", "short-pattern"])
def test_worker_leaves_non_sustained_ending_unchanged(tail):
    early_pattern = windows(LOOP * 8)
    pcm = early_pattern + windows([1500] * 4) + tail
    def native(_text, _stop, *, seed):
        assert seed == SETTINGS.seed
        return as_fragments(pcm)

    engine = SimpleNamespace(sample_rate=RATE, pcm_chunks=native)
    output = list(synthesis_blocks(
        engine, "voxcpm2", {"text": TEXT, "engine_stream": False}, SETTINGS, Event(),
    ))
    assert output == [pcm]


def test_cancellation_closes_native_generator_before_more_pcm():
    stop = Event()
    pcm = windows([1200])
    closed = []

    def native(*_):
        try:
            yield pcm
            yield pcm
        finally:
            closed.append(True)

    engine = SimpleNamespace(sample_rate=RATE, stream_pcm=native)
    stream = synthesis_blocks(engine, "qwen3-tts", {"text": TEXT, "engine_stream": True}, SETTINGS, stop)
    assert next(stream) == pcm
    stop.set()
    with pytest.raises(VoiceStopped):
        next(stream)
    assert closed == [True]
