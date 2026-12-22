"""The files a reading is taken away in: loud enough for a train, with their chapters, also where there is no FFmpeg program."""

import wave
from types import SimpleNamespace

import numpy as np
import pytest

from boltagon_hoard import reading

RATE = 24000


def said(path, *levels):
    """A second of tone at each level."""
    step = np.sin(2 * np.pi * 220 * np.arange(RATE) / RATE)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes((np.concatenate([step * level for level in levels]) * 32767).astype("<i2").tobytes())
    return path


@pytest.mark.parametrize("inside", [True, False])
@pytest.mark.parametrize("kind", ["m4a", "opus", "mp3"])
def test_what_is_taken_on_the_road_is_louder_and_keeps_its_chapters(tmp_path, monkeypatch, inside, kind):
    av = pytest.importorskip("av")
    if inside:
        monkeypatch.setattr(reading, "FFmpeg", lambda: SimpleNamespace(available=lambda: False))
    elif not reading.FFmpeg().available():
        pytest.skip("no FFmpeg here")
    assert reading.can_encode(kind) and not reading.can_encode("flac")
    wav = said(tmp_path / "faro.wav", 0.1, 0.9, 0.1)
    reading.encode(wav, tmp_path / f"faro.{kind}", title="El faro", chapters=[{"title": "La luz", "start_ms": 0, "end_ms": 1000}, {"title": "La casa", "start_ms": 1000, "end_ms": 3000}],
                   duration_ms=3000, louder=True)
    with av.open(str(tmp_path / f"faro.{kind}")) as made:
        assert [chapter["metadata"]["title"] for chapter in made.chapters()] == ["La luz", "La casa"]
        resample = av.AudioResampler("fltp", "mono", RATE)
        heard = np.concatenate([part.to_ndarray()[0] for frame in made.decode(audio=0) for part in resample.resample(frame)])
    assert abs(len(heard) / RATE - 3) < 0.15
    quiet = np.sqrt(np.mean(heard[RATE // 4:RATE * 3 // 4] ** 2)) / (0.1 / np.sqrt(2))
    assert 1.6 < quiet < 1.95 and np.abs(heard).max() < 0.97
