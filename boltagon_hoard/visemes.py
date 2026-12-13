"""Estimate mouth changes from local IPA and the actual mono PCM timeline."""

from functools import lru_cache

import numpy as np

from .rules.speech import pause_spans

SHAPES = {
    "MBP": "mbpβ", "FV": "fvʋ", "L": "lɫɾrɹʎ", "S": "szʃʒʧʤ",
    "T": "tdðθnɲ", "K": "kɡgɣxŋhʔ", "A": "aɑæɐʌ", "E": "eɛəɜɚɝ",
    "I": "iɪjʝ", "O": "oɒɔ", "U": "uʊw",
}
PHONE = {phone: shape for shape, phones in SHAPES.items() for phone in phones}


@lru_cache(maxsize=3)
def _backend(locale):
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return EspeakBackend(locale, with_stress=True, language_switch="remove-flags")


def _phones(text, lang):
    locale = {"es-ES": "es", "es": "es", "en-GB": "en-gb"}.get(lang, "en-us")
    parts = []
    position = 0
    for start, end, _ in pause_spans(text):
        parts.append(text[position:start])
        position = end
    parts.append(text[position:])
    chunks = [line.strip() for line in parts if line.strip()]
    return " ".join(_backend(locale).phonemize(chunks, strip=True)) if chunks else ""


def _schedule(ipa, active):
    # Fit relative phone durations to audible time. Anchor nearby word boundaries
    # to measured breaks so that pauses do not stretch vowels across silence.
    shapes, edges, boundaries = [], [0.0], []
    stress = False
    for phone in ipa:
        if phone in "ˈˌ":
            stress = True
        elif phone == "ː" and shapes:
            edges[-1] += 0.6
        elif phone.isspace():
            boundaries.append(edges[-1])
        elif shape := PHONE.get(phone):
            vowel = shape in "AEIOU"
            weight = (2.1 if stress else 1.5) if vowel else 1.0
            shapes.append(shape)
            edges.append(edges[-1] + weight)
            stress = False
    if not shapes:
        raise ValueError("No supported speech sounds")
    anchors, targets = [0], [0.0]
    boundaries = np.asarray(boundaries)
    for gap in np.flatnonzero(np.diff(active) > 1) + 1:
        expected = gap * edges[-1] / len(active)
        nearest = np.searchsorted(boundaries, expected)
        options = [b for b in boundaries[max(0, nearest - 1):nearest + 1] if targets[-1] < b < edges[-1]]
        if not options:
            continue
        target = min(options, key=lambda b: abs(b - expected))
        if abs(target - expected) < 4:
            anchors.append(gap)
            targets.append(target)
    position = np.interp(np.arange(len(active)), anchors + [len(active)], targets + [edges[-1]])
    return np.asarray(shapes)[np.searchsorted(edges[1:], position, side="right")]


def align(text: str, language: str, pcm: bytes, rate: int, offset: int) -> list[dict]:
    if not text:
        return [{"frame": offset, "shape": "rest"}]
    hop = max(1, rate // 100)
    samples = np.frombuffer(pcm, dtype="<i2")
    # Keep temporary float buffers bounded for long, previously cached utterances.
    blocks = []
    for start in range(0, len(samples), 1000 * hop):
        samples_squared = np.square(samples[start:start + 1000 * hop], dtype=np.float32)
        blocks.append(np.add.reduceat(samples_squared, np.arange(0, samples_squared.size, hop)))
    power = np.concatenate(blocks) / hop
    # Ignore the quiet profile watermark. Bridge short gaps such as stop closures.
    voiced = power > max(90 ** 2, power.max() * 0.00015)
    changes = np.flatnonzero(np.diff(np.r_[False, voiced, False]))
    for end, start in zip(changes[1::2], changes[2::2]):
        if start - end < 7:
            voiced[end:start] = True
    active = np.flatnonzero(voiced)
    timeline = np.full(len(power), "rest", dtype="<U4")
    if len(active):
        timeline[active] = _schedule(_phones(text, language), active)
    starts = np.r_[0, np.flatnonzero(timeline[1:] != timeline[:-1]) + 1]
    return [{"frame": offset + int(i) * hop, "shape": str(timeline[i])} for i in starts]
