import base64
import io
import os
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import VERSION, main, resident_stt, transcription

ORIGIN = "http://127.0.0.1:59452"
AUDIO = {"mime_type": "audio/webm;codecs=opus", "data_base64": base64.b64encode(b"synthetic").decode()}


def hub_double(reserve):
    return SimpleNamespace(available=True, reserve=reserve)


class LeaseDouble:
    via = "hub"
    gpu = 1
    state = "granted"

    def acquire(self):
        return self

    def release(self):
        self.state = "released"


def test_long_silence_is_removed_from_word_start_without_clipping_quiet_words():
    pytest.importorskip("faster_whisper")
    import numpy as np
    from boltagon_hoard.live_whisper import _trim_leading_silence

    samples = np.zeros(2000)
    samples[500:900] = 0.1
    segment = SimpleNamespace(words=[SimpleNamespace(start=0.1, end=0.7),
                                     SimpleNamespace(start=0.7, end=0.9),
                                     SimpleNamespace(start=1.5, end=1.8)])
    result = list(_trim_leading_silence(iter([segment]), samples, 1000))
    assert [w.start for w in result[0].words] == [0.47, 0.7, 1.5]


def test_word_times_are_opt_in_and_discard_failed_model_alignment(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    calls = []

    def load(name, *_):
        def transcribe(audio, **options):
            calls.append((name, options["word_timestamps"]))

            def segments():
                word = SimpleNamespace(word=" " + name, start=0.25, end=0.7, probability=0.9)
                yield SimpleNamespace(text=name, words=[word])
                if name == "first":
                    raise RuntimeError("interrupted")

            return segments(), SimpleNamespace(language="es", duration=0.8)
        return SimpleNamespace(transcribe=transcribe)

    resident = resident_stt.ResidentSpeech("first", tmp_path, fallback_model="second", loader=load,
                                          hub_client=hub_double(lambda **_: LeaseDouble()))
    app = main.create_app(59452, data_dir=tmp_path, resident_stt=resident)
    with TestClient(app, base_url=ORIGIN) as client:
        body = {"audio": AUDIO, "word_timestamps": True}
        timed = client.post("/api/speech/transcribe", json=body).json()
        assert timed["text"] == "second"
        assert timed["words"] == [{"word": "second", "start": 0.25, "end": 0.7, "probability": 0.9}]
        plain = client.post("/api/speech/transcribe", json={"audio": AUDIO}).json()
        assert plain["text"] == "second" and "words" not in plain
        assert calls == [("first", True), ("second", True), ("second", False)]


def test_one_resident_model_drives_http_dictation_and_agent_audio(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    reservations, loads, decodes = [], [], []
    lease = LeaseDouble()

    def reserve(**options):
        reservations.append(options)
        return lease

    def load(name, directory, gpu):
        loads.append((name, directory, gpu, get_ident()))
        return SimpleNamespace(transcribe=transcribe)

    phrases = iter(("Haz una transferencia", "Concepto cena", "A Lucía"))

    def transcribe(audio, **options):
        assert audio.read() == b"synthetic"
        decodes.append((get_ident(), options))
        return (SimpleNamespace(text=next(phrases)),), SimpleNamespace(language="es", duration=0.9)

    resident = resident_stt.ResidentSpeech("small", tmp_path, loader=load, hub_client=hub_double(reserve))
    def unexpected(*_args, **_options):
        raise AssertionError("Resident success must not contact fallback")

    app = main.create_app(59452, data_dir=tmp_path, transcriber=unexpected, resident_stt=resident)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/health").json()["stt"] == {
            "engine": "faster-whisper", "model": "small", "gpu": 1, "warm": False, "state": "cold",
        }
        options = {
            "language": "es-ES", "vocabulary": ["Haz una transferencia", "Concepto cena"],
            "context": {"contacts": [{"name": "Lucía"}], "accounts": [{"name": "Cuenta diaria"}]},
        }
        raw = client.post("/api/speech/transcribe", json={"audio": AUDIO, **options})
        assert raw.status_code == 200, raw.text
        trace = raw.json()["trace"]
        assert raw.json() == {"text": "Haz una transferencia", "language": "es", "duration_s": 0.9,
                              "ms": raw.json()["ms"], "engine": "faster-whisper", "trace": trace,
                              "model": "small", "gpu": 1}
        assert trace["route"] == "resident" and trace["gpu"] == 1 and trace["model"] == "small"
        assert trace["fallback_reason"] is None and trace["family_ms"] is None
        assert raw.json()["ms"] >= trace["input_ms"] + trace["queue_ms"]
        shaped = client.post("/api/dictation/understand", json={"audio": AUDIO, "version": VERSION, **options})
        assert shaped.status_code == 200, shaped.text
        assert shaped.json()["raw_transcript"] == "Concepto cena"
        assert shaped.json()["transcription_trace"]["model"] == "small"
        source = tmp_path / "fixture.webm"
        source.write_bytes(b"synthetic")
        assert client.post("/api/speech/transcribe", json={"path": str(source)}).status_code == 401
        token = (tmp_path / "mcp-token").read_text().strip()
        result = client.post("/api/agent/call", headers={"Authorization": f"Bearer {token}"}, json={
            "name": "speech_transcribe", "arguments": {"path": str(source), "vad": False, **options},
        })
        assert result.status_code == 200, result.text
        assert result.json()["text"] == "A Lucía"
        assert source.read_bytes() == b"synthetic"
        assert client.get("/api/health").json()["stt"]["warm"]
    assert lease.state == "released" and len(loads) == 1
    assert loads[0][:3] == ("small", tmp_path, 1)
    assert [options["gpu"] for options in reservations] == [1]
    assert [thread for thread, _ in decodes] == [loads[0][-1]] * 3
    expected = "Haz una transferencia, Concepto cena, Lucía, Cuenta diaria"
    assert [args["initial_prompt"] for _, args in decodes] == [None] * 3
    assert [args["hotwords"] for _, args in decodes] == [expected] * 3
    assert [args["vad_filter"] for _, args in decodes] == [True, True, False]


@pytest.mark.parametrize(("model", "expected_beam"), [("large-v3-turbo", 2), ("small", 5)])
def test_compatible_transcription_and_dictation_share_unprompted_resident_input(
    tmp_path, monkeypatch, model, expected_beam,
):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setenv("CYRANO_STT_PREWARM", "0")
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, 16_000, 0, "NONE", ""))
            wav.writeframes(bytes(2 * 135_680))
        content = buffer.getvalue()

    decoded = []
    transcript = "El número es cero cero cero uno."

    def transcribe(audio, **options):
        decoded.append((audio.read(), options))
        return (SimpleNamespace(text=transcript),), SimpleNamespace(language="es", duration=8.48)

    lease = LeaseDouble()
    resident = resident_stt.ResidentSpeech(
        model, tmp_path, loader=lambda *_args: SimpleNamespace(transcribe=transcribe),
        hub_client=hub_double(lambda **_options: lease),
    )
    app = main.create_app(59452, data_dir=tmp_path, resident_stt=resident)
    with TestClient(app, base_url=ORIGIN) as client:
        compatible = client.post(
            "/v1/audio/transcriptions", data={"model": "whisper-1", "language": "es"},
            files={"file": ("synthetic.wav", content, "audio/wav")},
        )
        dictation = client.post("/api/dictation/understand", json={
            "version": VERSION, "language": "es-ES",
            "audio": {"mime_type": "audio/wav", "data_base64": base64.b64encode(content).decode("ascii")},
        })

    assert compatible.status_code == dictation.status_code == 200
    assert compatible.json()["text"] == dictation.json()["raw_transcript"] == transcript
    assert dictation.json()["transcription_trace"]["route"] == "resident"
    assert len(decoded) == 2
    assert decoded[0] == decoded[1]
    audio, options = decoded[0]
    assert audio == content
    assert options["language"] == "es"
    assert options["initial_prompt"] is options["hotwords"] is None
    assert options["beam_size"] == expected_beam
    assert options.get("repetition_penalty") == (1.043 if expected_beam == 2 else None)
    assert "temperature" not in options
    assert options["no_repeat_ngram_size"] == 64
    assert options["vad_filter"] is True
    assert options["vad_parameters"] == {"min_silence_duration_ms": 500}


@pytest.mark.parametrize(("fields", "detected", "confidence", "expected_beam", "detections"), [
    ({}, "es", 0.90, 2, 1),
    ({}, "es", 0.89, 5, 1),
    ({}, "en", 0.99, 5, 1),
    ({"language": "es"}, "en", 0.99, 2, 0),
    ({"language": "en"}, "es", 0.99, 5, 0),
    ({"prompt": "Contexto previo"}, "es", 0.99, 5, 1),
])
def test_compatible_transcription_uses_native_language_detection_before_decoding(
    tmp_path, monkeypatch, fields, detected, confidence, expected_beam, detections,
):
    whisper = pytest.importorskip("faster_whisper.transcribe")
    from boltagon_hoard.live_whisper import LiveWhisperModel

    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setenv("CYRANO_STT_PREWARM", "0")

    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, 16_000, 0, "NONE", ""))
            wav.writeframes(bytes(32_000))
        content = buffer.getvalue()

    class Features:
        sampling_rate = 16_000

        def __call__(self, _audio, **_options):
            return whisper.np.zeros((80, 101))

    selected = []
    calls = []

    def detect(**_options):
        calls.append(detected)
        return detected, confidence, [(detected, confidence)]

    def generate(_features, tokenizer, options, *_args):
        # The real transcribe() has already reported its language but has not consumed segments.
        selected.append((tokenizer.language, options.beam_size, options.repetition_penalty,
                         options.no_repeat_ngram_size, options.temperatures))
        yield SimpleNamespace(text="Dictado de prueba.")

    monkeypatch.setattr(whisper, "get_speech_timestamps", lambda *_args: [])
    monkeypatch.setattr(whisper, "collect_chunks", lambda audio, _chunks: ([audio], []))
    monkeypatch.setattr(whisper, "Tokenizer", lambda *_a, language, **_kw: SimpleNamespace(language=language))
    monkeypatch.setattr(whisper, "get_suppressed_tokens", lambda _tokenizer, tokens: tokens)

    decoder = LiveWhisperModel.__new__(LiveWhisperModel)
    decoder.model = SimpleNamespace(is_multilingual=True)
    decoder.logger = SimpleNamespace(info=lambda *_a: None, isEnabledFor=lambda _level: False)
    decoder.feature_extractor = Features()
    decoder.frames_per_second = 100
    decoder.hf_tokenizer = None
    decoder.detect_language = detect
    decoder.generate_segments = generate

    resident = resident_stt.ResidentSpeech(
        "large-v3-turbo", tmp_path, loader=lambda *_args: decoder,
        hub_client=hub_double(lambda **_options: LeaseDouble()),
    )
    with TestClient(main.create_app(59452, data_dir=tmp_path, resident_stt=resident), base_url=ORIGIN) as client:
        response = client.post("/v1/audio/transcriptions", data={"model": "whisper-1", **fields},
                               files={"file": ("synthetic.wav", content, "audio/wav")})

    assert response.status_code == 200
    assert response.json()["text"] == "Dictado de prueba."
    assert calls == [detected] * detections
    penalty = 1.043 if expected_beam == 2 else 1.0
    assert selected == [(fields.get("language", detected), expected_beam, penalty, 64,
                         [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])]


@pytest.mark.parametrize(("utterance", "text"), [
    ("dos mil veinte", "2020"),
    ("mil novecientos noventa y ocho", "1998"),
    ("dos mil veinticuatro", "2024"),
    ("dos mil cuarenta y uno", "2041"),
    ("trescientos cincuenta", "350"),
    ("veinticinco", "25"),
    ("dos mil veinte y cerramos el lunes", "2020 y cerramos el lunes"),
])
def test_resident_uses_short_pause_vad_before_decoding_numbers(tmp_path, monkeypatch, utterance, text):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    lease = LeaseDouble()
    received = []

    def decode(_audio, **options):
        received.append(options)
        return (SimpleNamespace(text=text),), SimpleNamespace(language="es", duration=2.8)

    resident = resident_stt.ResidentSpeech(
        "small", tmp_path, loader=lambda *_args: SimpleNamespace(transcribe=decode),
        hub_client=hub_double(lambda **_options: lease),
    )
    with TestClient(main.create_app(59452, data_dir=tmp_path, resident_stt=resident), base_url=ORIGIN) as client:
        response = client.post("/api/speech/transcribe", json={
            "audio": AUDIO, "language": "es-ES", "fallback": False,
        })
        assert response.status_code == 200, (utterance, response.text)
        assert response.json()["text"] == text
        assert response.json()["duration_s"] == 2.8
        assert received[0]["language"] == "es"
        assert received[0]["vad_parameters"] == {"min_silence_duration_ms": 500}
        response = client.post("/api/speech/transcribe", json={
            "audio": AUDIO, "language": "es-ES", "fallback": False, "vad": False,
        })
        assert response.json()["text"] == text
        assert received[1]["vad_filter"] is False
        assert received[1]["vad_parameters"] is None


def test_distinct_prompt_and_hotwords_both_reach_the_decoder(tmp_path):
    captured = []

    def transcribe(_audio, **kwargs):
        captured.append(kwargs)
        return (), SimpleNamespace(language="es", duration=0.0)

    worker = resident_stt.ResidentSpeech("large-v3-turbo", tmp_path)
    worker._active_name = "large-v3-turbo"
    worker._model = SimpleNamespace(transcribe=transcribe)
    try:
        worker._decode(b"", "es", "Contexto de la visita", "Álvaro, reunión", True, None)
    finally:
        worker.close()

    assert captured[0]["initial_prompt"] == "Contexto de la visita"
    assert captured[0]["hotwords"] == "Álvaro, reunión"
    assert captured[0]["beam_size"] == 5
    assert "repetition_penalty" not in captured[0]


def test_real_decoder_keeps_one_spoken_year_with_duplicated_hints(tmp_path, monkeypatch):
    fixture = os.getenv("CYRANO_STT_REGRESSION_WAV")
    weights = os.getenv("CYRANO_STT_REGRESSION_MODEL_DIR")
    if fixture is None or weights is None:
        pytest.skip("Requires the isolated synthetic utterance and local CPU model")

    from ctranslate2 import set_random_seed
    from faster_whisper import WhisperModel

    model = WhisperModel(weights, device="cpu", compute_type="int8", cpu_threads=2,
                         num_workers=1, local_files_only=True)
    content = Path(fixture).read_bytes()
    hints = "veinte, treinta, dos mil, veinticuatro"
    observed = []

    def transcribe(audio, **options):
        assert audio.getvalue() == content
        set_random_seed(4160)
        segments, info = model.transcribe(audio, **options)
        observed.append((options["initial_prompt"], options["hotwords"], info.duration_after_vad))
        return segments, info

    # The lease is a double and the loader above only constructs a CPU decoder.
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setenv("CYRANO_STT_PREWARM", "0")
    monkeypatch.setenv("CYRANO_TTS_ENGINE", "off")
    # The CPU replay verifies recognition independently of the resident GPU latency budget.
    monkeypatch.setattr(transcription, "RESIDENT_WAIT_S", 45.0)
    lease = LeaseDouble()
    resident = resident_stt.ResidentSpeech(
        "small", tmp_path, loader=lambda *_args: SimpleNamespace(transcribe=transcribe),
        hub_client=hub_double(lambda **_options: lease),
    )
    app = main.create_app(59452, data_dir=tmp_path, resident_stt=resident)
    request = {
        "audio": {"mime_type": "audio/wav", "data_base64": base64.b64encode(content).decode("ascii")},
        "language": "es-ES",
        "initial_prompt": hints,
        "fallback": False,
        "timeout_s": 45,
    }
    with TestClient(app, base_url=ORIGIN) as client:
        token = (tmp_path / "mcp-token").read_text().strip()
        for vad in (False, True):
            response = client.post("/api/agent/call", headers={"Authorization": f"Bearer {token}"}, json={
                "name": "speech_transcribe", "arguments": {**request, "vad": vad},
            })
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["trace"]["route"] == "resident" and result["model"] == "small"
            assert result["language"] == "es" and result["duration_s"] == pytest.approx(2.755)
            assert result["text"].casefold().strip(" .") in {"2020", "dos mil veinte"}

    assert [(prompt, hotwords) for prompt, hotwords, _ in observed] == [(None, hints), (None, hints)]
    untrimmed, trimmed = (duration for _, _, duration in observed)
    assert untrimmed == pytest.approx(2.755)
    assert 0 < trimmed < untrimmed
    assert lease.state == "released"


def test_load_failure_releases_gpu_and_uses_family_with_same_hints(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    lease, attempts, copied = LeaseDouble(), [], []

    def missing_cuda(*args):
        attempts.append(args)
        raise OSError("cublas64_12.dll not found")

    def family_double(path, **options):
        saved = Path(path)
        assert saved.read_bytes() == b"synthetic"
        copied.append((saved, options))
        return {"ok": True, "text": "A Lucía", "language": "es", "duration_s": 1.2}

    resident = resident_stt.ResidentSpeech("small", tmp_path, loader=missing_cuda, hub_client=hub_double(lambda **_: lease))
    with TestClient(main.create_app(59452, data_dir=tmp_path, transcriber=family_double, resident_stt=resident),
                    base_url=ORIGIN) as client:
        request = {"audio": AUDIO, "initial_prompt": "A Lucía", "vad": False}
        reply = client.post("/api/speech/transcribe", json=request)
        assert reply.status_code == 200 and reply.json()["engine"] == "family", reply.text
        assert reply.json()["duration_s"] == 1.2
        trace = reply.json()["trace"]
        assert trace["route"] == "family" and trace["fallback_reason"] == "resident_model_load_failed"
        assert trace["gpu"] is trace["model"] is None and trace["family_ms"] >= 0
        assert client.post("/api/speech/transcribe", json={**request, "fallback": False}).status_code == 503
        assert client.get("/api/health").json()["stt"]["state"] == "unavailable"
    assert lease.state == "released" and len(attempts) == len(copied) == 1
    path, options = copied[0]
    assert not path.exists()
    assert options["initial_prompt"] == "A Lucía" and not options["local_fallback"] and not options["vad"]


def test_queued_inference_serializes_iteration_not_just_the_model_call(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    first_started, release_first = Event(), Event()
    events = []

    def transcribe(audio, **_options):
        label = audio.read().decode()

        def segments():
            events.append(("start", label))
            if label == "one":
                first_started.set()
                assert release_first.wait(4)
            yield SimpleNamespace(text=label)
            events.append(("end", label))

        return segments(), SimpleNamespace(language="es", duration=1.0)

    resident = resident_stt.ResidentSpeech(
        "small", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=transcribe), hub_client=hub_double(lambda **_: LeaseDouble()),
    )
    settings = dict(language="es", prompt="", hotwords="", vad=True, timeout=5)
    try:
        with ThreadPoolExecutor(max_workers=2) as callers:
            first = callers.submit(resident.recognize, b"one", **settings)
            try:
                assert first_started.wait(4)
                second = callers.submit(resident.recognize, b"two", **settings)
            finally:
                release_first.set()
            assert first.result() == ("one", "es", 1.0)
            assert second.result() == ("two", "es", 1.0)
    finally:
        resident.close()
    assert events == [("start", "one"), ("end", "one"), ("start", "two"), ("end", "two")]


def test_gpu_zero_and_remapped_ordinals_never_start_model(tmp_path, monkeypatch):
    attempts = []

    def forbidden(**options):
        attempts.append(options)
        raise AssertionError("GPU lease must not be requested")

    monkeypatch.setenv("BOLTAGON_STT_ENABLED", "1")
    monkeypatch.setenv("BOLTAGON_STT_GPU", "0")
    zero = resident_stt.ResidentSpeech.from_env(tmp_path)
    assert zero.health()["state"] == "disabled" and zero.gpu is None
    zero.close()

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1,0")
    resident = resident_stt.ResidentSpeech("small", tmp_path, hub_client=hub_double(forbidden))
    with TestClient(main.create_app(59452, data_dir=tmp_path, transcriber=lambda *_a, **_kw: {"ok": False},
                                    resident_stt=resident), base_url=ORIGIN) as client:
        result = client.post("/api/speech/transcribe", json={"audio": AUDIO, "fallback": False})
        assert result.status_code == 503
        assert client.get("/api/health").json()["stt"]["warm"] is False
    assert attempts == []


def test_loader_registers_cuda_packages_before_creating_float16_model(tmp_path, monkeypatch):
    events = []
    handle = object()
    monkeypatch.setattr(resident_stt, "_DLL_HANDLES", {})
    monkeypatch.setattr(resident_stt, "cuda_dll_dirs", lambda: ["synthetic-cuda-bin"])
    monkeypatch.setattr(resident_stt.os, "add_dll_directory",
                        lambda path: events.append(("dll", path)) or handle, raising=False)
    monkeypatch.setitem(sys.modules, "boltagon_hoard.live_whisper", SimpleNamespace(
        LiveWhisperModel=lambda name, **options: events.append((name, options)) or "model",
    ))
    assert resident_stt.load_model("small", tmp_path, 1) == "model"
    assert events == [("dll", "synthetic-cuda-bin"), ("small", {
        "device": "cuda", "device_index": 1, "compute_type": "float16",
        "download_root": str(tmp_path), "local_files_only": True, "cpu_threads": 1, "num_workers": 1,
    })]
    assert resident_stt._DLL_HANDLES["synthetic-cuda-bin"] is handle


def test_cuda_failure_while_consuming_segments_releases_model(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    lease = LeaseDouble()

    def broken_decode(_audio, **_options):
        def segments():
            yield SimpleNamespace(text="incomplete")
            raise RuntimeError("cublas64_12.dll not found")
        return segments(), SimpleNamespace(language="es", duration=1.0)

    resident = resident_stt.ResidentSpeech(
        "small", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=broken_decode),
        hub_client=hub_double(lambda **_: lease),
    )
    common = lambda _path, **_options: {"ok": True, "text": "Concepto cena", "language": "es"}
    with TestClient(main.create_app(59452, data_dir=tmp_path, transcriber=common, resident_stt=resident),
                    base_url=ORIGIN) as client:
        response = client.post("/api/speech/transcribe", json={"audio": AUDIO})
        assert response.status_code == 200
        assert response.json()["engine"] == "family" and response.json()["text"] == "Concepto cena"
        assert response.json()["trace"]["fallback_reason"] == "resident_inference_failed"
        assert client.get("/api/health").json()["stt"]["warm"] is False
        assert lease.state == "released"



def test_startup_runs_a_complete_decode_before_reporting_warm(tmp_path, monkeypatch):
    import wave

    monkeypatch.delenv("BOLTAGON_STT_PREWARM", raising=False)
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    entered, release, ready = Event(), Event(), Event()
    loads, decodes = [], []
    held = LeaseDouble()

    def transcribe(audio, **options):
        warming = audio.getvalue() != b"synthetic"
        if warming:
            with wave.open(audio, "rb") as wav:
                assert (wav.getnchannels(), wav.getframerate(), wav.getnframes()) == (1, 16_000, 16_000)
            decodes.append((options["language"], options["vad_filter"], options["hotwords"]))

        def segments():
            if warming and options["vad_filter"]:
                entered.set()
                assert release.wait(5)
            yield SimpleNamespace(text="fixture")

        return segments(), SimpleNamespace(language="es", duration=1.0)

    def load(name, path, gpu):
        loads.append((name, path, gpu))
        return SimpleNamespace(transcribe=transcribe)

    resident = resident_stt.ResidentSpeech("large-v3-turbo", tmp_path, loader=load, hub_client=hub_double(lambda **_: held))
    app = main.create_app(59452, data_dir=tmp_path, resident_stt=resident)
    def first_turn():
        with TestClient(app, base_url=ORIGIN) as client:
            ready.set()
            assert client.get("/api/health").json()["stt"]["warm"] is True
            assert decodes == [(None, False, "Confirmación"), (None, True, "Confirmación")]
            assert client.post("/api/speech/transcribe", json={"audio": AUDIO}).json()["text"] == "fixture"

    with ThreadPoolExecutor(max_workers=1) as caller:
        turn = caller.submit(first_turn)
        try:
            assert entered.wait(5)
            assert not ready.is_set()
            assert resident.health()["state"] == "warming"
        finally:
            release.set()
        turn.result(timeout=5)
    assert loads == [("large-v3-turbo", tmp_path, 1)]
    assert held.state == "released"


def test_startup_warms_both_paths_on_the_fallback_model(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    decodes, leases = [], []

    def reserve(**_options):
        if leases:
            assert leases[-1].state == "released"
        held = LeaseDouble()
        leases.append(held)
        return held

    def load(name, _path, _gpu):
        def transcribe(_audio, *, language, vad_filter, **_options):
            decodes.append((name, language, vad_filter))
            if name == "large-v3-turbo" and vad_filter:
                raise RuntimeError("VAD startup failure")
            return iter(()), SimpleNamespace(language="es", duration=1.0)

        return SimpleNamespace(transcribe=transcribe)

    resident = resident_stt.ResidentSpeech(
        "large-v3-turbo", tmp_path, fallback_model="small", loader=load, hub_client=hub_double(reserve),
    )
    try:
        resident.warm().result(timeout=5)
        assert resident.health()["warm"] is True
        assert resident.health()["model"] == "small"
        assert decodes == [
            ("large-v3-turbo", None, False), ("large-v3-turbo", None, True),
            ("small", None, False), ("small", None, True),
        ]
    finally:
        resident.close()
    assert len(leases) == 2
    assert all(held.state == "released" for held in leases)


def test_live_decoder_initializes_its_window_before_reporting_warm(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    held = LeaseDouble()
    model = SimpleNamespace(live_window=lambda *_: None)
    resident = resident_stt.ResidentSpeech(
        "large-v3-turbo", tmp_path, loader=lambda *_: model, hub_client=hub_double(lambda **_: held),
    )
    decodes = []

    def decode(audio, language, prompt, hotwords, vad, deadline, *, beam_size=5, streaming=False, **options):
        assert resident.health()["state"] == "warming"
        decodes.append((language, vad, beam_size, streaming))
        return "", "es", 1.0

    monkeypatch.setattr(resident, "_decode", decode)
    try:
        resident.warm().result(timeout=5)
        assert resident.health()["warm"] is True
        assert decodes == [("auto", False, 5, False), ("auto", True, 5, False), ("es", False, 1, True)]
    finally:
        resident.close()
    assert held.state == "released"


def test_default_model_fallthrough_uses_small_before_common(tmp_path, monkeypatch):
    for setting in ("CUDA_VISIBLE_DEVICES", "BOLTAGON_STT_MODEL", "BOLTAGON_STT_FALLBACK_MODEL",
                    "BOLTAGON_STT_MODEL_DIR", "BOLTAGON_STT_GPU"):
        monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv("BOLTAGON_STT_ENABLED", "1")
    loads, leases = [], []

    def reserve(**args):
        held = LeaseDouble()
        if leases:
            assert leases[-1][1].state == "released"
        assert args["gpu"] == 1
        leases.append((args["vram_mb"], held))
        return held

    def load(name, path, gpu):
        loads.append((name, path, gpu))
        if name == "large-v3-turbo":
            raise FileNotFoundError("uncached primary model")
        return SimpleNamespace(transcribe=lambda *_a, **_k: (
            [SimpleNamespace(text="A Lucía")], SimpleNamespace(language="es", duration=0.9),
        ))

    def forbidden(*_args, **_options):
        raise AssertionError("The small model must handle the request")

    monkeypatch.setattr(resident_stt, "load_model", load)
    resident = resident_stt.ResidentSpeech.from_env(tmp_path, hub_client=hub_double(reserve))
    app = main.create_app(59452, data_dir=tmp_path, transcriber=forbidden, resident_stt=resident)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/health").json()["stt"]["model"] == "large-v3-turbo"
        for request in ({"audio": AUDIO}, {"audio": AUDIO, "fallback": False}):
            result = client.post("/api/speech/transcribe", json=request)
            assert result.status_code == 200, result.text
            assert result.json()["text"] == "A Lucía"
            trace = result.json()["trace"]
            assert trace["route"] == "resident" and trace["model"] == "small" and trace["gpu"] == 1
            assert trace["fallback_reason"] == "resident_model_load_failed"
        assert client.get("/api/health").json()["stt"]["model"] == "small"
        assert client.get("/api/health").json()["stt"]["warm"]
    assert loads == [(name, tmp_path / "models" / "whisper", 1) for name in ("large-v3-turbo", "small")]
    assert [reserved for reserved, _ in leases] == [6144, 2048]
    assert all(held.state == "released" for _, held in leases)


def test_both_local_models_can_fail_before_a_single_common_call(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    order = []
    held = []

    def load(name, _path, _gpu):
        order.append(name)
        raise OSError("model unavailable")

    def reserve(**_kwargs):
        candidate = LeaseDouble()
        held.append(candidate)
        return candidate

    def common(_path, **_kwargs):
        assert [lease.state for lease in held] == ["released", "released"]
        order.append("family")
        return {"ok": True, "text": "Concepto cena", "language": "es"}

    resident = resident_stt.ResidentSpeech(
        "large-v3-turbo", tmp_path, fallback_model="small", loader=load, hub_client=hub_double(reserve),
    )
    with TestClient(main.create_app(59452, data_dir=tmp_path, transcriber=common, resident_stt=resident),
                    base_url=ORIGIN) as client:
        response = client.post("/api/speech/transcribe", json={"audio": AUDIO})
        assert response.status_code == 200
        assert response.json()["engine"] == "family"
        assert client.get("/api/health").json()["stt"]["state"] == "unavailable"
    assert order == ["large-v3-turbo", "small", "family"]


def test_expired_partial_stops_consumption_after_first_native_segment(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    started, release = Event(), Event()
    continued = []

    def transcribe(audio, **_options):
        value = audio.read()

        def segments():
            if value == b"partial":
                started.set()
                assert release.wait(4)
            yield SimpleNamespace(text=value.decode())
            if value == b"partial":
                continued.append(value)

        return segments(), SimpleNamespace(language="es", duration=1.0)

    resident = resident_stt.ResidentSpeech(
        "small", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=transcribe),
        hub_client=hub_double(lambda **_: LeaseDouble()),
    )
    settings = dict(language="es", prompt="", hotwords="", vad=False)
    try:
        with ThreadPoolExecutor(max_workers=1) as caller:
            expired = caller.submit(resident.recognize, b"partial", timeout=0.1, **settings)
            try:
                assert started.wait(4)
                with pytest.raises(resident_stt.ResidentUnavailable, match="resident_timeout"):
                    expired.result(timeout=4)
            finally:
                release.set()
        assert resident.recognize(b"final", timeout=4, **settings) == ("final", "es", 1.0)
    finally:
        resident.close()
    assert continued == []


@pytest.mark.parametrize(
    ("queue_note", "health_reason"),
    [("", "gpu_busy"), ("GPU memory could not be verified", "resident_lease_timeout"),
     (None, "resident_lease_timeout")],
)
def test_route_distinguishes_lease_timeout_from_failed_inference(tmp_path, monkeypatch, queue_note, health_reason):
    from boltagon_hoard.hoard_link.lease import LeaseTimeout

    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)

    class WaitingLease:
        info = {"state": "queued", "lease": {"note": queue_note}}

        def acquire(self):
            raise LeaseTimeout("Synthetic queued lease", position=1)

    def reserve(**_options):
        if queue_note is None:
            raise TimeoutError("Synthetic transport timeout")
        return WaitingLease()

    def load(*_args):
        pytest.fail("No model may load without a lease")

    resident = resident_stt.ResidentSpeech("large-v3-turbo", tmp_path, loader=load, hub_client=hub_double(reserve))
    common = lambda *_a, **_kw: {"ok": True, "text": "fixture"}
    app = main.create_app(59452, data_dir=tmp_path, transcriber=common, resident_stt=resident)
    with TestClient(app, base_url=ORIGIN) as client:
        for _ in range(2):  # The retry interval retains the actual failure reason.
            result = client.post("/api/speech/transcribe", json={"audio": AUDIO}).json()
            assert result["engine"] == "family"
            assert result["trace"]["fallback_reason"] == "resident_lease_timeout"
        status = client.get("/api/health").json()["stt"]
        assert status["state"] == "unavailable" and not status["warm"]
        assert status["reason"] == health_reason
        if health_reason == "gpu_busy":
            assert "GPU" in status["message"] and "GPU" in status["message_es"]


@pytest.mark.parametrize(
    ("error", "state", "reason", "route_cause"),
    [
        (RuntimeError("CUDA failed with error out of memory"), "unavailable",
         "gpu_memory_pressure", "resident_inference_failed"),
        (resident_stt.ResidentUnavailable("resident_timeout"), "degraded", "resident_timeout", "resident_timeout"),
    ],
)
def test_health_recovers_after_resident_failure(tmp_path, monkeypatch, error, state, reason, route_cause):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setenv("BOLTAGON_TTS_ENGINE", "off")
    now = 10.0
    monkeypatch.setattr(resident_stt, "monotonic", lambda: now)
    failure = None

    def transcribe(*_args, **_options):
        if failure is not None:
            raise failure
        return [SimpleNamespace(text="fixture")], SimpleNamespace(language="es", duration=1.0)

    resident = resident_stt.ResidentSpeech(
        "small", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=transcribe),
        hub_client=hub_double(lambda **_: LeaseDouble()),
    )
    app = main.create_app(59452, data_dir=tmp_path, resident_stt=resident)
    request = {"audio": AUDIO, "fallback": False}
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/speech/transcribe", json=request).status_code == 200
        ready = client.get("/api/health").json()
        assert ready["stt"]["state"] == "ready" and ready["stt"]["warm"]

        now += 1
        failure = error
        unavailable = client.post("/api/speech/transcribe", json=request)
        assert unavailable.status_code == 503
        assert unavailable.json()["detail"]["cause"] == route_cause
        response = client.get("/api/health")
        assert response.status_code == 200
        status = response.json()
        assert status["stt"]["state"] == state and not status["stt"]["warm"]
        assert status["stt"]["reason"] == reason
        assert status["tts"] == ready["tts"]

        failure = None
        now += 31  # Give the resident retry window time to elapse.
        assert client.post("/api/speech/transcribe", json=request).status_code == 200
        assert client.get("/api/health").json()["stt"] == ready["stt"]


def test_elapsed_trace_separates_input_queue_decode_and_outer_delay(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    now = 10.0

    def clock():
        return now

    def advance(seconds):
        nonlocal now
        now += seconds

    for module, attr in ((main, "perf_counter"), (transcription, "perf_counter"), (resident_stt, "monotonic")):
        monkeypatch.setattr(module, attr, clock)

    decode_upload = transcription._decode_upload

    def decode(audio):
        advance(0.010)
        return decode_upload(audio)

    def transcribe(*_args, **_options):
        advance(1.337)
        return [SimpleNamespace(text="fixture")], SimpleNamespace(language="es", duration=1.0)

    monkeypatch.setattr(transcription, "_decode_upload", decode)
    resident = resident_stt.ResidentSpeech(
        "large-v3-turbo", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=transcribe),
        hub_client=hub_double(lambda **_: LeaseDouble()),
    )
    submit = resident.executor.submit

    def queued(fn):
        def delayed():
            advance(0.350)
            return fn()
        return submit(delayed)

    monkeypatch.setattr(resident.executor, "submit", queued)
    with TestClient(main.create_app(59452, data_dir=tmp_path, resident_stt=resident), base_url=ORIGIN) as client:
        capture_stop = clock()
        advance(3.503)
        response = client.post("/api/speech/transcribe", json={"audio": AUDIO})
    assert response.status_code == 200
    body = response.json()
    assert body["ms"] == pytest.approx(1697)
    assert body["trace"]["input_ms"] == pytest.approx(10)
    assert body["trace"]["queue_ms"] == pytest.approx(350)
    assert body["trace"]["resident_ms"] == pytest.approx(1337)
    server_ms = float(response.headers["Server-Timing"].split("=")[1])
    assert server_ms == pytest.approx(1697)
    assert (clock() - capture_stop) * 1000 - server_ms == pytest.approx(3503)


def test_common_fallback_identifies_queue_budget_expiry_without_a_duplicate_decode(tmp_path, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    entered, release = Event(), Event()
    decoded, common_calls = [], []

    def transcribe(audio, **_options):
        decoded.append(audio.read())
        entered.set()
        assert release.wait(5)
        return [SimpleNamespace(text="first")], SimpleNamespace(language="es", duration=1.0)

    def common(_path, **_options):
        common_calls.append("called")
        return {"ok": True, "text": "second"}

    resident = resident_stt.ResidentSpeech(
        "large-v3-turbo", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=transcribe),
        hub_client=hub_double(lambda **_: LeaseDouble()),
    )
    app = main.create_app(59452, data_dir=tmp_path, transcriber=common, resident_stt=resident)
    with TestClient(app, base_url=ORIGIN) as client, ThreadPoolExecutor(max_workers=1) as caller:
        first = caller.submit(resident.recognize, b"first", language="es", prompt="", hotwords="", vad=True, timeout=5)
        try:
            assert entered.wait(5)
            result = client.post("/api/speech/transcribe", json={"audio": AUDIO, "timeout_s": 0.5}).json()
            assert result["text"] == "second" and result["trace"]["route"] == "family"
            assert result["trace"]["fallback_reason"] == "resident_queue_timeout"
            assert result["trace"]["queue_ms"] >= 200 and result["trace"]["resident_ms"] == 0
        finally:
            release.set()
        assert first.result(timeout=5) == ("first", "es", 1.0)
    assert decoded == [b"first"] and common_calls == ["called"]


def test_startup_grace_expiry_does_not_queue_the_first_request_behind_warmup(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_STT_PREWARM", "1")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(main, "STT_STARTUP_WAIT_S", 0.05)
    loading, release = Event(), Event()
    observed = []

    class Lease:
        via, gpu, state = "hub", 1, "granted"
        def acquire(self):
            return self
        def release(self):
            pass

    def load(*_args):
        loading.set()
        assert release.wait(5)
        return SimpleNamespace(transcribe=lambda *_a, **_kw: (
            [SimpleNamespace(text="resident")], SimpleNamespace(language="es", duration=1.0),
        ))

    def common(*_a, **_kw):
        observed.append(release.is_set())
        return {"ok": True, "text": "family"}

    resident = resident_stt.ResidentSpeech("large-v3-turbo", tmp_path, loader=load,
                                          hub_client=SimpleNamespace(available=True, reserve=lambda **_: Lease()))
    app = main.create_app(59478, data_dir=tmp_path, resident_stt=resident, transcriber=common)
    audio = {"mime_type": "audio/wav", "data_base64": "Ym9ndXM="}
    with TestClient(app, base_url="http://127.0.0.1:59478") as client:
        try:
            assert loading.wait(3)
            assert client.get("/api/health").json()["stt"]["state"] == "loading"
            direct = client.post("/api/speech/transcribe", json={"audio": audio, "fallback": False})
            assert direct.status_code == 503 and direct.json()["detail"]["cause"] == "resident_prewarming"
            reply = client.post("/api/speech/transcribe", json={"audio": audio}).json()
            assert reply["text"] == "family" and reply["trace"]["fallback_reason"] == "resident_prewarming"
            assert observed == [False] and reply["trace"]["queue_ms"] is None
        finally:
            release.set()
        resident.warm().result(timeout=5)
        assert client.post("/api/speech/transcribe", json={"audio": audio}).json()["text"] == "resident"
