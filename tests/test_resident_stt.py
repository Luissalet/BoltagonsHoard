import base64
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace

from fastapi.testclient import TestClient

from cyrano_hoard import VERSION, main, resident_stt

ORIGIN = "http://127.0.0.1:59452"
AUDIO = {"mime_type": "audio/webm;codecs=opus", "data_base64": base64.b64encode(b"synthetic").decode()}


class LeaseDouble:
    via = "hub"
    gpu = 1
    state = "granted"

    def acquire(self):
        return self

    def release(self):
        self.state = "released"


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

    resident = resident_stt.ResidentSpeech("small", tmp_path, loader=load, reserve=reserve)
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
        assert raw.json() == {"text": "Haz una transferencia", "language": "es", "duration_s": 0.9,
                              "ms": raw.json()["ms"], "engine": "faster-whisper"}
        assert raw.json()["ms"] >= 0
        shaped = client.post("/api/dictation/understand", json={"audio": AUDIO, "version": VERSION, **options})
        assert shaped.status_code == 200, shaped.text
        assert shaped.json()["raw_transcript"] == "Concepto cena"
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
    assert [args["initial_prompt"] for _, args in decodes] == [expected] * 3
    assert [args["hotwords"] for _, args in decodes] == [expected] * 3
    assert [args["vad_filter"] for _, args in decodes] == [True, True, False]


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

    resident = resident_stt.ResidentSpeech("small", tmp_path, loader=missing_cuda, reserve=lambda **_: lease)
    with TestClient(main.create_app(59452, data_dir=tmp_path, transcriber=family_double, resident_stt=resident),
                    base_url=ORIGIN) as client:
        request = {"audio": AUDIO, "initial_prompt": "A Lucía", "vad": False}
        reply = client.post("/api/speech/transcribe", json=request)
        assert reply.status_code == 200 and reply.json()["engine"] == "family", reply.text
        assert reply.json()["duration_s"] == 1.2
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
        "small", tmp_path, loader=lambda *_: SimpleNamespace(transcribe=transcribe), reserve=lambda **_: LeaseDouble(),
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

    monkeypatch.setenv("CYRANO_STT_GPU", "0")
    zero = resident_stt.ResidentSpeech.from_env(tmp_path)
    assert zero.health()["state"] == "disabled" and zero.gpu is None
    zero.close()

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1,0")
    resident = resident_stt.ResidentSpeech("small", tmp_path, reserve=forbidden)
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
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(
        WhisperModel=lambda name, **options: events.append((name, options)) or "model",
    ))
    assert resident_stt.load_model("small", tmp_path, 1) == "model"
    assert events == [("dll", "synthetic-cuda-bin"), ("small", {
        "device": "cuda", "device_index": 1, "compute_type": "float16",
        "download_root": str(tmp_path), "local_files_only": True, "num_workers": 1,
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
        reserve=lambda **_: lease,
    )
    common = lambda _path, **_options: {"ok": True, "text": "Concepto cena", "language": "es"}
    with TestClient(main.create_app(59452, data_dir=tmp_path, transcriber=common, resident_stt=resident),
                    base_url=ORIGIN) as client:
        response = client.post("/api/speech/transcribe", json={"audio": AUDIO})
        assert response.status_code == 200
        assert response.json()["engine"] == "family" and response.json()["text"] == "Concepto cena"
        assert client.get("/api/health").json()["stt"]["warm"] is False
        assert lease.state == "released"
