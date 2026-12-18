import asyncio
import base64
import ctypes
import hashlib
import io
import json
import os
import sys
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from boltagon_hoard import voice as voice_service, voice_process
from boltagon_hoard.contract import VERSION as DICTATION_VERSION
from boltagon_hoard.main import create_app
from boltagon_hoard.hoard_link.proc import pid_alive
from boltagon_hoard.voice import ResidentVoice
from boltagon_hoard.voice_api import job_links
from boltagon_hoard.voice_engine import VoiceDurationExceeded, VoiceSettings
from boltagon_hoard.voice_process import ProcessVoiceEngine
from boltagon_hoard.voice_quality import LiveLeveler

ORIGIN = "http://127.0.0.1:64891"
ES = VoiceSettings("default", "es-ES", 1.0)

FAKE = """
import base64
import json
import os
import sys
import time
from pathlib import Path
sys.path.insert(0, REPO_ROOT)
from boltagon_hoard.voice_job_object import join_voice_job
join_voice_job(sys.argv[1], int(sys.argv[2]))
if os.getenv("CYRANO_FIXTURE_START_FAIL"):
    sys.exit(9)
log = Path(os.environ["CYRANO_FIXTURE_LOG"])
for raw in sys.stdin:
    request = json.loads(raw)
    op = request["op"]
    with log.open("a", encoding="utf-8") as output:
        output.write(json.dumps({"pid": os.getpid(), **request}) + "\\n")
    if op == "close":
        break
    if op == "cancel":
        continue
    if op == "load":
        assert os.environ.get("CUDA_VISIBLE_DEVICES") == "2"
        assert request["admission"] == {"lease_id": "test-admission", "gpu": 2, "vram_mb": 1}
        reply = {"ok": True, "pid": os.getpid(), "sample_rate": 8000}
    else:
        if request["text"] == "Crash.":
            sys.exit(7)
        if request["text"] == "Hang.":
            time.sleep(60)
        pcm = b"\\xe8\\x03" * 800 if request["text"] in {"Nueva voz.", "Tras reanudar."} else bytes(1600)
        reply = {"ok": True, "request_id": request["request_id"],
                 "pcm": base64.b64encode(pcm).decode("ascii")}
    print(json.dumps({**reply, "memory": {"rss_bytes": 321, "cuda_reserved_bytes": 123}}), flush=True)
"""


STREAMING_ENGINE = """
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, REPO_ROOT)
from boltagon_hoard import voice_worker
from boltagon_hoard.voice_engine import VoiceStopped


class Engine:
    sample_rate = 8000
    attempts = 0

    def load_reserved(self, stop):
        pass

    def synthesize(self, text, settings, stop):
        return bytes(1600)

    def stream_pcm(self, text, settings, stop):
        gate = Path(os.environ["CYRANO_FIXTURE_LOG"]).with_suffix(".resume")
        if text in {"Excess output.", "Recovered output.", "Near limit.", "Missing retry.", "Silent tail."}:
            self.attempts += 1
            if self.attempts == 2:
                deadline = time.monotonic() + 8
                while not gate.with_suffix(".retry-release").exists():
                    if time.monotonic() >= deadline:
                        sys.exit(8)
                    if stop.wait(0.01):
                        raise VoiceStopped()
                if text == "Missing retry.":
                    return
                if text != "Excess output.":
                    yield b"\\xd0\\x07" * (44000 if text == "Near limit." else 800)
                    return
            amplitude = b"\\xe8\\x03" if self.attempts == 1 else b"\\xd0\\x07"
            try:
                for count in range(1, 165):
                    sample = b"\\x00\\x00" if text == "Silent tail." and count > 1 else amplitude
                    yield sample * self.sample_rate
                    if count == 1 and gate.with_suffix(".hold").exists():
                        deadline = time.monotonic() + 8
                        while not gate.exists():
                            if time.monotonic() >= deadline:
                                sys.exit(8)
                            if stop.wait(0.01):
                                raise VoiceStopped()
            finally:
                with gate.with_suffix(".closed").open("a") as receipt:
                    receipt.write(f"{count}\\n")
            return
        if text == "Confirma un euro.":
            yield bytes(1600)
            return
        if text == "Next utterance.":
            yield b"\\xe8\\x03" * 800
            return
        if text == "After the cut.":
            yield b"\\xb8\\x0b" * 800
            return
        if text == "Slow sample.":
            time.sleep(0.30)
            yield bytes(2560)
            return
        assert text == "Controlled audio."
        yield bytes(2560)
        gate.with_suffix(".started").touch()
        deadline = time.monotonic() + 8
        while not gate.exists():
            if time.monotonic() > deadline:
                sys.exit(8)
            if stop.wait(0.01):
                raise VoiceStopped()
        yield bytes(17920)

    def close(self):
        pass


voice_worker.engine_from_request = lambda request: Engine()
raise SystemExit(voice_worker.main(sys.argv[1], int(sys.argv[2])))
"""


ISOLATION_WORKER = """
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, REPO_ROOT)

inferences = []
seeds = []
prompts = {}
if os.environ.get("CYRANO_TEST_VOICE_DOUBLE") == "1":
    def generate(**args):
        wav, transcript = args["ref_audio"], args["ref_text"]
        prompts[wav, transcript, args["xvec_only"], args["append_silence"]] = object()
        inferences.append({"text": args["text"], "wav": wav, "transcript": transcript})
        yield [0.1] * 3840, 24000, {}
    cuda = SimpleNamespace(device_count=lambda: 1, set_device=lambda _: None, is_initialized=lambda: False,
                           get_device_properties=lambda _: SimpleNamespace(uuid="00112233-4455-6677-8899-aabbccddeeff"))
    sys.modules["torch"] = SimpleNamespace(cuda=cuda, bfloat16=object(), manual_seed=seeds.append)
    runtime = SimpleNamespace(from_pretrained=lambda *a, **k: SimpleNamespace(
        generate_voice_clone_streaming=generate, _voice_prompt_cache=prompts,
    ))
    sys.modules["faster_qwen3_tts"] = SimpleNamespace(FasterQwen3TTS=runtime)

from boltagon_hoard import voice_worker

original_memory = voice_worker.resident_memory

def record_modules(engine):
    report = Path(os.environ["CYRANO_TEST_VOICE_MODULES"])
    report.write_text(json.dumps({"pid": os.getpid(), "cuda_mask": os.environ["CUDA_VISIBLE_DEVICES"],
                                  "inferences": inferences, "prompt_refs": [key[0] for key in prompts],
                                  "seeds": seeds,
                                  "modules": sorted(name for name, module in sys.modules.copy().items()
                                                    if module is not None)}), encoding="utf-8")
    return original_memory(engine)

voice_worker.resident_memory = record_modules
raise SystemExit(voice_worker.main(sys.argv[1], int(sys.argv[2])))
"""


def dll_paths_for_pid(pid: int) -> list[str]:
    """Enumerate the native modules of the selected 64-bit Windows process."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    psapi.EnumProcessModulesEx.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE),
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD)
    psapi.GetModuleFileNameExW.argtypes = (wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
    psapi.GetModuleFileNameExW.restype = wintypes.DWORD
    handle = kernel.OpenProcess(0x0410, False, pid)  # Query information and read memory.
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        modules = (wintypes.HMODULE * 256)()
        needed = wintypes.DWORD()
        while True:
            if not psapi.EnumProcessModulesEx(handle, modules, ctypes.sizeof(modules), ctypes.byref(needed), 3):
                raise ctypes.WinError(ctypes.get_last_error())
            count = needed.value // ctypes.sizeof(wintypes.HMODULE)
            if count <= len(modules):
                break
            modules = (wintypes.HMODULE * count)()
        paths = []
        buffer = ctypes.create_unicode_buffer(32768)
        for module in modules[:count]:
            length = psapi.GetModuleFileNameExW(handle, module, buffer, len(buffer))
            if not length or length >= len(buffer):
                raise ctypes.WinError(ctypes.get_last_error())
            paths.append(buffer.value)
        return paths
    finally:
        kernel.CloseHandle(handle)


def assert_process_isolation(service: dict, child: dict) -> None:
    assert service["pid"] != child["pid"]
    for report, forbidden in ((service, {"torch"}), (child, {"ctranslate2", "faster_whisper"})):
        unexpected = sorted(name for name in report["modules"] if name.split(".", 1)[0] in forbidden)
        assert not unexpected, (report["pid"], unexpected)
        if os.name == "nt":
            dlls = report["dlls"]
            assert dlls, f"No native modules enumerated for PID {report['pid']}"
            for name in ("cudnn64_9.dll", "libiomp5md.dll"):
                copies = [path for path in dlls if Path(path).name.casefold() == name]
                assert len(copies) <= 1, (report["pid"], name, copies)


@dataclass(frozen=True)
class FakeConfig:
    vram_mb: int = 1


def eventually(predicate, seconds=25):
    deadline = monotonic() + seconds
    while not predicate():
        if monotonic() >= deadline:
            pytest.fail("The voice worker did not reach the expected state")
        sleep(0.025)


@pytest.fixture
def voice_factory(tmp_path, monkeypatch):
    log = tmp_path / "child-requests.jsonl"
    script = tmp_path / "fake-worker.py"
    repo_path = f"REPO_ROOT = {str(Path(__file__).resolve().parents[1])!r}\n"
    script.write_text(repo_path + FAKE, encoding="utf-8")
    streaming_script = tmp_path / "streaming-worker.py"
    streaming_script.write_text(repo_path + STREAMING_ENGINE, encoding="utf-8")
    monkeypatch.setenv("CYRANO_FIXTURE_LOG", str(log))
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")  # Only the fake child checks the mask.
    grants, releases, instances = [], [], []

    def reserve(**arguments):
        grants.append(arguments)
        held = SimpleNamespace(via="hub", gpu=arguments["gpu"], state="granted", lease_id="test-admission",
                               release=lambda: releases.append("test-admission"))
        return SimpleNamespace(acquire=lambda: held)

    def build(timeout=2.0, prewarm=False, engine_id="test-process", check_takes=False, cache_transcriber=None):
        def factory():
            worker = streaming_script if engine_id == "qwen3-tts" else script
            engine = ProcessVoiceEngine(Path(sys.executable), engine_id=engine_id, sample_rate=8000,
                                       config=FakeConfig(), gpu=2, hub_client=SimpleNamespace(available=True, reserve=reserve),
                                       load_timeout=30.0, call_timeout=timeout, worker=worker)
            instances.append(engine)
            return engine
        return ResidentVoice(tmp_path / "cache", factory=factory, engine_id=engine_id, sample_rate=8_000,
                             prewarm=prewarm, warmup="Confirma 1 €." if prewarm else None,
                             check_takes=check_takes, cache_transcriber=cache_transcriber)

    def requests():
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    return SimpleNamespace(build=build, grants=grants, releases=releases, instances=instances,
                           requests=requests, resume=log.with_suffix(".resume"),
                           hub_client=SimpleNamespace(available=True, url="http://127.0.0.1:9", reserve=reserve,
                                                      start_app=lambda *a, **k: False, open_uri=lambda *a, **k: {}))


@pytest.mark.parametrize("mask", ["2", "GPU-00112233-4455-6677-8899-aabbccddeeff"])
def test_voice_and_service_have_separate_python_modules_and_runtime_dlls(voice_factory, tmp_path, monkeypatch, mask):
    from boltagon_hoard import qwen_voice
    from test_voice_profiles import LINE, clip, create, delete, headers_for

    model = tmp_path / "model"
    tokenizer = model / "speech_tokenizer"
    tokenizer.mkdir(parents=True)
    (model / "model.safetensors").touch()
    (tokenizer / "model.safetensors").touch()
    wav = tmp_path / "reference.wav"
    wav.touch()
    report = tmp_path / "voice-modules.json"
    script = tmp_path / "isolation-worker.py"
    repo = Path(__file__).resolve().parents[1]
    script.write_text(f"REPO_ROOT = {str(repo)!r}\n" + ISOLATION_WORKER, encoding="utf-8")
    for name, value in {
        "CYRANO_TEST_VOICE_DOUBLE": "1", "CYRANO_TEST_VOICE_MODULES": str(report),
        "BOLTAGON_TTS_ENGINE": "qwen3-tts", "BOLTAGON_TTS_PREWARM": "0", "BOLTAGON_TTS_PRELOAD": "0",
        "BOLTAGON_TTS_PYTHON": sys.executable, "BOLTAGON_TTS_QWEN_MODEL_DIR": str(model),
        "BOLTAGON_TTS_QWEN_REFERENCE_WAV": str(wav), "BOLTAGON_TTS_QWEN_REFERENCE_TEXT": "Fixture.",
        "BOLTAGON_TTS_QWEN_GPU": "2", "BOLTAGON_TTS_QWEN_VRAM_MB": "1", "BOLTAGON_STT_ENABLED": "0",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", mask)
    monkeypatch.delenv("BOLTAGON_TTS_CUDA_DEVICE_UUID", raising=False)
    lease_gpu = 2
    if mask.startswith("GPU-"):
        monkeypatch.setenv("BOLTAGON_TTS_EXPECTED_GPU_UUID", mask[4:])
        lease_gpu = 0
        monkeypatch.setattr(qwen_voice, "run_hidden",
                            lambda *args, **kwargs: SimpleNamespace(stdout=f"{lease_gpu}, {mask}\n", stderr=""))
    else:
        monkeypatch.delenv("BOLTAGON_TTS_EXPECTED_GPU_UUID", raising=False)

    class ReportingChild(ProcessVoiceEngine):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, worker=script, **kwargs)

    monkeypatch.setattr(voice_service, "ProcessVoiceEngine", ReportingChild)
    class Recognizer:
        enabled, gpu = True, None

        def recognize(self, content, *, language, prompt, hotwords, **_):
            assert content.startswith(b"RIFF") and not prompt and not hotwords
            heard = "Process check." if language == "en" else "Confirma 25 €."
            return heard, language, 0.16

        def close(self):
            pass

    app = create_app(64891, data_dir=tmp_path / "app", hub_client=voice_factory.hub_client,
                     transcriber=lambda *args, **kwargs: None, resident_stt=Recognizer())
    with TestClient(app, base_url=ORIGIN) as client:
        reply = client.post("/api/voice/speak", json={"text": "Process check.", "lang": "en", "wait": True})
        assert reply.status_code == 200 and reply.json()["state"] == "succeeded", reply.text
        default_child = json.loads(report.read_text(encoding="utf-8"))
        assert default_child["cuda_mask"] == mask
        assert voice_factory.grants[0]["gpu"] == lease_gpu
        profile = create(client, clips=[clip()])
        grant = profile["grants"][0]
        profile_dir = tmp_path / "app" / "voice-profiles" / grant["profile_id"]
        sample = {"profile": grant, "conversation_id": "isolation-profile", "text": "Confirma 25 €.", "wait": True}
        rendered = client.post("/api/voice/profiles/test", json=sample)
        assert rendered.status_code == 200, rendered.text
        job = rendered.json()["job"]
        assert job["state"] == "succeeded" and job["path"] is None
        assert job["timings_ms"]["first_audio"] is not None
        assert client.get(job["audio_url"]).status_code == 403
        assert client.get(job["audio_url"], headers=headers_for(grant)).content.startswith(b"RIFF")
        stream = client.get(job["stream_url"], headers=headers_for(grant))
        assert any(json.loads(row)["type"] == "audio" for row in stream.text.splitlines())
        assert list((profile_dir / "cache").glob("*.wav"))
        assert client.post("/api/voice/profiles/test", json=sample).json()["job"]["cached"]

        child = json.loads(report.read_text(encoding="utf-8"))
        signature = hashlib.sha256((profile_dir / "reference.wav").read_bytes()).hexdigest()
        copy = profile_dir / "cache" / "prompt" / f"{signature}.wav"  # the content the prompt was built from
        assert copy.read_bytes() == (profile_dir / "reference.wav").read_bytes()
        assert child["pid"] == default_child["pid"]
        assert default_child["inferences"][-1] == {"text": "Process check.", "wav": str(wav), "transcript": "Fixture."}
        assert child["inferences"] == [*default_child["inferences"], {
            "text": "Confirma veinticinco euros.", "wav": str(copy), "transcript": LINE,
        }]
        # the personal prompt stays resident for its profile (dropped on expiry, change or deletion)
        assert child["prompt_refs"] == [str(wav), str(copy)]
        assert len(child["seeds"]) == 1 and isinstance(child["seeds"][0], int)
        assert delete(client, profile).status_code == 200
        assert not profile_dir.exists()
        status = client.get("/api/voice/status").json()
        assert child["pid"] == status["child"]["pid"]
        assert "torch" in child["modules"], "The fixture must reach the Qwen loader"
        service = {"pid": os.getpid(), "modules": [name for name, module in sys.modules.copy().items()
                                                   if module is not None]}
        if os.name == "nt":
            for process in (service, child):
                process["dlls"] = dll_paths_for_pid(process["pid"])
        assert_process_isolation(service, child)


def test_pipe_keeps_one_resident_child_and_preserves_normalization_and_stream(voice_factory, tmp_path):
    fixture = voice_factory
    voice = fixture.build(prewarm=True)
    app = create_app(64891, data_dir=tmp_path / "app", resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        eventually(lambda: voice.health()["state"] == "ready")
        created = client.post("/api/voice/speak", json={"text": "Confirma 25 €.", "wait": True})
        assert created.status_code == 200
        job = created.json()
        assert job["version"] == "cyrano.voice/v0"
        rows = [json.loads(line) for line in client.get(job["stream_url"]).text.splitlines()]
        assert [event["type"] for event in rows] == ["start", "audio", "end"]
        assert rows[-1]["state"] == "succeeded"
        repeated = client.post("/api/voice/speak", json={"text": "Confirma 25 €.", "wait": True}).json()
        assert repeated["cached"] is True
        records = fixture.requests()
        assert [row["op"] for row in records] == ["load", "synthesize", "synthesize"]
        assert [row["text"] for row in records[1:]] == ["Confirma un euro.", "Confirma veinticinco euros."]
        assert len({row["pid"] for row in records}) == 1 and records[0]["pid"] != os.getpid()
        assert client.get("/api/voice/status").json()["child"]["memory"]["cuda_reserved_bytes"] == 123
    assert fixture.instances[0].process_status()["exit_code"] == 0
    assert len(fixture.grants) == len(fixture.releases) == 1


def read_live_voice_events(app, job, on_event, *, headers=None):
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
             "http_version": "1.1", "method": "GET", "path": job["stream_url"], "root_path": "",
             "query_string": b"", "headers": [(b"host", b"127.0.0.1:64891"), *[
                 (key.lower().encode("ascii"), value.encode("ascii")) for key, value in (headers or {}).items()
             ]],
             "scheme": "http", "client": ("127.0.0.1", 55000), "server": ("127.0.0.1", 64891)}

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        if message["type"] == "http.response.start":
            assert message["status"] == 200
        elif message.get("body"):
            on_event(json.loads(message["body"]))

    asyncio.run(asyncio.wait_for(app(scope, receive, send), 10))


@pytest.mark.parametrize("cancel,slow", [(False, False), (True, False), (False, True)],
                         ids=["forward", "cancel", "slow-engine"])
def test_http_forwards_the_first_pcm_before_the_child_produces_more(voice_factory, tmp_path, cancel, slow):
    voice = voice_factory.build(timeout=7, prewarm=True, engine_id="qwen3-tts")
    app = create_app(64891, data_dir=tmp_path / "app", resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        eventually(lambda: voice.health()["state"] == "ready")
        original_pid = voice.health()["child"]["pid"]
        if slow:
            seed = client.post("/api/voice/speak", json={"text": "Slow sample.", "lang": "en", "wait": True})
            assert seed.json()["state"] == "succeeded"
            assert voice.health()["rtf"] > 1
        start = monotonic()
        reply = client.post("/api/voice/speak", json={"text": "Controlled audio.", "lang": "en", "wait": False})
        assert reply.status_code == 200
        job = reply.json()
        events = []

        def on_event(row):
            if row["type"] == "audio" and len(events) == 1:
                assert monotonic() - start <= 1.2
                status = voice.view(voice.get(job["job_id"]))
                assert status["state"] == "running" and status["duration_s"] == 0.16
                assert row["frames"] == 1280 and not voice_factory.resume.exists()
                if cancel:
                    voice.cancel(job["job_id"])
                else:
                    voice_factory.resume.touch()
            events.append(row)

        try:
            read_live_voice_events(app, job, on_event)
        finally:
            voice_factory.resume.touch()
        assert events[0]["buffer_frames"] == 1280
        assert events[0]["buffer_target_ms"] == 0
        assert (events[0]["buffer_rtf"] > 1) is slow
        if cancel:
            assert [event["type"] for event in events] == ["start", "audio", "end"]
            assert events[-1]["state"] == "cancelled"
            assert voice.health()["child"]["pid"] == original_pid
            assert client.get(job["audio_url"]).status_code == 409
            following = client.post("/api/voice/speak", json={"text": "Next utterance.", "lang": "en", "wait": True})
            assert following.json()["state"] == "succeeded"
            assert voice.health()["child"]["pid"] == original_pid
            assert len(voice_factory.grants) == 1
        else:
            assert [event["type"] for event in events] == ["start"] + ["audio"] * 8 + ["end"]
            assert [event["offset_frames"] for event in events[1:-1]] == list(range(0, 10240, 1280))
            assert events[1]["frames"] < sum(event["frames"] for event in events[1:-1]) * 0.2
            assert events[-1]["state"] == "succeeded"
            repeated = client.post("/api/voice/speak", json={"text": "Controlled audio.", "lang": "en", "wait": True})
            assert repeated.json()["cached"] is True


@pytest.mark.parametrize(("text", "speed", "cut_frames", "retry_frames", "retry_cached", "transcript"), [
    ("Excess output.", 1.0, 48000, 48000, False, None),
    ("Excess output.", 0.8, 48000, 60000, False, None),
    ("Recovered output.", 1.0, 48000, 800, True, None),
    ("Near limit.", 1.0, 48000, 44000, False, None),
    ("Silent tail.", 1.0, 25600, 800, True, None),
    ("Silent tail.", 1.0, 25600, 800, True, "Silent tail."),
    ("Recovered output.", 1.0, 48000, 800, True, "Recovered output."),
    ("Recovered output.", 1.0, 48000, 800, False, "Different words."),
    ("Excess output.", 1.0, 48000, 48000, False, "Excess output."),
    ("Missing retry.", 1.0, 48000, 48000, False, "Missing retry."),
])
def test_duration_guard_ends_stream_before_retry_and_keeps_full_wav(
    voice_factory, tmp_path, monkeypatch, text, speed, cut_frames, retry_frames, retry_cached, transcript,
):
    checked = transcript is not None
    resident = voice_factory.build(engine_id="qwen3-tts", timeout=10, check_takes=checked,
                                   cache_transcriber=lambda *_: transcript)
    submission = Future()
    submit = resident.submit

    def record_submission(*args, **kwargs):
        created = submit(*args, **kwargs)
        if not submission.done():
            submission.set_result(created)
        return created

    monkeypatch.setattr(resident, "submit", record_submission)
    data = tmp_path / "app"
    app = create_app(64891, data_dir=data, resident_voice=resident)
    with TestClient(app, base_url=ORIGIN) as client, ThreadPoolExecutor(max_workers=1) as executor:
        auth = {"Authorization": "Bearer " + (data / "mcp-token").read_text().strip()}

        def speak(text, wait=True):
            return client.post("/api/agent/call", headers=auth, json={"name": "voice_speak", "arguments": {
                "text": text, "wait": wait, "speed": speed,
            }}).raise_for_status().json()

        if speed == 1:
            voice_factory.resume.with_suffix(".hold").touch()
        pending = executor.submit(speak, text + " [[pause:300ms]] Next utterance.")
        rows = []

        def on_event(row):
            if row["type"] == "audio" and not voice_factory.resume.exists():
                assert resident.view(resident.get(job["job_id"]))["state"] == "running"
                voice_factory.resume.touch()
            rows.append(row)

        try:
            job = job_links(resident.view(submission.result(timeout=5)))
            read_live_voice_events(app, job, on_event)
            end = rows[-1]
            assert end["state"] == "succeeded" and not end["cached"]
            assert end["truncated"] is True and end["reason"] == "duration_guard"
            assert resident.view(resident.get(job["job_id"]))["state"] == "running"
            assert sum(row["frames"] for row in rows if row["type"] == "audio") == round(cut_frames / speed)
        finally:
            voice_factory.resume.touch()
            voice_factory.resume.with_suffix(".retry-release").touch()
        final = pending.result(timeout=6)
        assert final["state"] == "succeeded"
        wav_frames = retry_frames + 2400 + round(800 / speed)
        truncated = text in {"Excess output.", "Missing retry."}
        assert final["duration_guard"] == {
            "code": "voice_duration_limited", "retries": 1, "stream_truncated": True,
            "wav_truncated": truncated, "wav_duration_s": wav_frames / 8000,
        }
        assert final.get("truncated", False) is truncated
        initial_pull = str(cut_frames // 8000 + 1)
        pulls = [initial_pull, "7"] if text == "Excess output." else [initial_pull]
        assert voice_factory.resume.with_suffix(".closed").read_text().splitlines() == pulls
        assert client.get(job["audio_url"]).raise_for_status().content.startswith(b"RIFF")
        with wave.open(final["path"]) as audio:
            assert audio.getnframes() == wav_frames
            sample = b"\xe8\x03" if text == "Missing retry." else b"\xd0\x07"
            pcm = sample * retry_frames
            if checked:
                pcm = LiveLeveler().apply(pcm)
            assert audio.readframes(retry_frames) == pcm
        if text == "Missing retry.":
            assert "invalid_duration_retry" in final["quality_warnings"]
        if transcript == "Different words.":
            assert "transcript_mismatch" in final["quality_warnings"]
        assert len(list((tmp_path / "cache").glob("*.wav"))) == int(not checked) + retry_cached
        assert not list((tmp_path / "cache").glob("*.part"))
        pid = resident.health()["child"]["pid"]
        assert pid
        following = speak("Next utterance.", wait=True)
        assert following["state"] == "succeeded"
        if retry_cached:
            assert speak(text, wait=True)["cached"] is True
        assert resident.health()["child"]["pid"] == pid
        assert len(voice_factory.grants) == 1
    assert len(voice_factory.releases) == 1


@pytest.mark.parametrize("wait", [False, True])
def test_profile_marks_early_cut_and_complete_wav(voice_factory, tmp_path, monkeypatch, wait):
    from boltagon_hoard.voice_provenance import detect_pcm, detect_wav, provenance
    from test_voice_profiles import create, headers_for

    resident = voice_factory.build(engine_id="qwen3-tts", timeout=10, check_takes=True,
                                   cache_transcriber=lambda *_: "Silent tail.")
    submission = Future()
    submit = resident.submit

    def record_submission(*args, **kwargs):
        created = submit(*args, **kwargs)
        if not submission.done():
            submission.set_result(created)
        return created

    monkeypatch.setattr(resident, "submit", record_submission)
    data = tmp_path / "app"
    app = create_app(64891, data_dir=data, resident_voice=resident)
    with TestClient(app, base_url=ORIGIN) as client, ThreadPoolExecutor(max_workers=1) as executor:
        profile = create(client, allowed_apps=["hyde"])
        grant = next(row for row in profile["grants"] if row["app_id"] == "hyde")
        access = headers_for(grant)
        auth = {"Authorization": "Bearer " + (data / "mcp-token").read_text().strip()}
        voice_factory.resume.with_suffix(".hold").touch()

        def speak(text, conversation, *, wait):
            return client.post("/api/agent/call", headers=auth, json={"name": "voice_speak", "arguments": {
                "text": text, "profile": grant, "conversation_id": conversation,
                "require_watermark": True, "wait": wait,
            }}).raise_for_status().json()

        pending = executor.submit(speak, "Silent tail.", "profile-duration", wait=wait)
        rows = []

        def on_event(row):
            if row["type"] == "audio":
                voice_factory.resume.touch()
            rows.append(row)

        try:
            job = job_links(resident.view(submission.result(timeout=5)))
            read_live_voice_events(app, job, on_event, headers=access)
            assert rows[0]["provenance"] == provenance()
            assert rows[-1]["state"] == "succeeded" and rows[-1]["truncated"] is True
            assert rows[-1]["reason"] == "duration_guard"
            assert rows[-1]["provenance"] == provenance()
            live = b"".join(base64.b64decode(row["data_base64"]) for row in rows if row["type"] == "audio")
            assert len(live) == 25600 * 2 and detect_pcm(live, sample_rate=8000)
            if wait:
                assert client.get(job["audio_url"], headers=access).status_code == 409
            else:
                pid = resident.health()["child"]["pid"]
                followup = speak("Next utterance.", "profile-after-cut", wait=True)
                assert followup["state"] == "succeeded"
                followup_wav = client.get(followup["audio_url"], headers=access).raise_for_status().content
                assert detect_wav(followup_wav)["detected"]
                assert resident.health()["child"]["pid"] == pid
                assert voice_factory.resume.with_suffix(".closed").read_text().splitlines() == ["4"]
        finally:
            voice_factory.resume.touch()
            voice_factory.resume.with_suffix(".retry-release").touch()

        pending.result(timeout=6)
        final = resident.view(resident.get(job["job_id"]), wait_s=5)
        assert final["state"] == "succeeded" and final["path"] is None
        assert final["duration_guard"]["wav_truncated"] is (not wait)
        assert final["duration_guard"]["retries"] == int(wait)
        wav = client.get(job["audio_url"], headers=access).raise_for_status().content
        assert detect_wav(wav) == {"version": provenance()["version"], "metadata": provenance(), "detected": True}
        with wave.open(io.BytesIO(wav)) as audio:
            assert audio.getnframes() == (800 if wait else 25600)
            if not wait:
                assert audio.readframes(audio.getnframes()) == live
        assert len(voice_factory.grants) == 1


@pytest.mark.parametrize("check_takes", [False, True], ids=["unchecked", "checked"])
@pytest.mark.parametrize(("text", "cut_frames"), [
    ("Excess output.", 48000),
    ("Silent tail.", 25600),
])
def test_live_cut_keeps_the_prefix_and_next_job_does_not_wait_for_retry(
    voice_factory, tmp_path, check_takes, text, cut_frames,
):
    transcribed = []

    def transcribe(pcm, *_):
        transcribed.append(pcm)
        return "After the cut."

    voice = voice_factory.build(engine_id="qwen3-tts", timeout=10, prewarm=True, check_takes=check_takes,
                                cache_transcriber=transcribe)
    app = create_app(64891, data_dir=tmp_path / "app", resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        eventually(lambda: voice.health()["state"] == "ready")
        pid = voice.health()["child"]["pid"]

        def speak(text):
            return client.post("/api/voice/speak", json={"text": text, "wait": False, "lang": "en"}).raise_for_status().json()

        clipped = speak(f"Next utterance. [[pause:150ms]] {text} [[pause:300ms]] Near limit.")
        pcm = []
        events = []
        next_job, submitted = None, None

        def on_cut(row):
            nonlocal next_job, submitted
            if row["type"] == "audio":
                pcm.append(base64.b64decode(row["data_base64"]))
            elif row["type"] == "end":
                assert row["state"] == "succeeded"
                assert row["truncated"] is True and row["reason"] == "duration_guard"
                submitted = monotonic()
                next_job = speak("After the cut.")

        def on_next(row):
            events.append(row["type"])
            if row["type"] == "audio":
                assert monotonic() - submitted <= 1.2
                pcm_next = b"\xb8\x0b" * 800
                expected = LiveLeveler().apply(pcm_next) if check_takes else pcm_next
                assert base64.b64decode(row["data_base64"]) == expected
            elif row["type"] == "end":
                assert row["state"] == "succeeded" and not row["cached"]

        try:
            read_live_voice_events(app, clipped, on_cut)
            assert next_job is not None
            read_live_voice_events(app, next_job, on_next)
            assert events == ["start", "audio", "end"]
        finally:
            voice_factory.resume.with_suffix(".retry-release").touch()

        final = voice.view(voice.get(clipped["job_id"]), wait_s=2)
        assert final["truncated"] is True and not final["cached"]
        assert final["duration_guard"] == {
            "code": "voice_duration_limited", "retries": 0, "stream_truncated": True,
            "wav_truncated": True, "wav_duration_s": (cut_frames + 2000) / 8000,
        }
        assert client.get(clipped["audio_url"]).raise_for_status().content.startswith(b"RIFF")
        sample = b"\xe8\x03"
        if check_takes:
            sample = LiveLeveler().apply(sample)
        voiced_frames = 8000 if text == "Silent tail." else cut_frames
        prefix = sample * 800 + bytes(2400) + sample * voiced_frames + bytes(2 * (cut_frames - voiced_frames))
        with wave.open(final["path"]) as audio:
            assert audio.getnframes() == cut_frames + 2000
            assert audio.readframes(cut_frames + 2000) == b"".join(pcm) == prefix
        assert voice_factory.resume.with_suffix(".closed").read_text().splitlines() == [str(cut_frames // 8000 + 1)]
        expected_cache_count = 1 if check_takes else 2
        assert len(list((tmp_path / "cache").glob("*.wav"))) == expected_cache_count
        assert transcribed == ([LiveLeveler().apply(b"\xb8\x0b" * 800)] if check_takes else [])
        assert voice.health()["child"]["pid"] == pid


def test_buffered_vox_decode_honours_limit_before_producing_pcm():
    from threading import Event
    from boltagon_hoard.voice_worker import synthesis_blocks

    closed = []

    def native(text, stop, *, seed):
        assert seed == 57
        try:
            yield b"\xd0\x07" * (6 * 8000 + 1)
            pytest.fail("Native inference continued beyond its audio budget")
        finally:
            closed.append(True)

    engine = SimpleNamespace(sample_rate=8000, pcm_chunks=native)
    blocks = synthesis_blocks(engine, "voxcpm2", {"text": "Hola.", "engine_stream": False}, VoiceSettings("default", "es-ES", 1.0, seed=57), Event())
    assert len(next(blocks)) == 6 * 8000 * 2
    with pytest.raises(VoiceDurationExceeded):
        next(blocks)
    assert closed == [True]


@pytest.mark.parametrize(("text", "cause"), [("Crash.", "worker_exited"), ("Hang.", "worker_timeout")])
def test_child_failure_is_voice_only_and_next_job_restarts(voice_factory, tmp_path, text, cause):
    fixture = voice_factory
    voice = fixture.build(timeout=0.35 if text == "Hang." else 2.0)
    app = create_app(64891, data_dir=tmp_path / "app", resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        failed = client.post("/api/voice/speak", json={"text": text, "wait": True})
        assert failed.status_code == 503
        assert failed.json()["detail"]["code"] == "voice_worker_unavailable"
        assert failed.json()["detail"]["details"]["cause"]["code"] == cause
        child = voice.health()["child"]
        assert child["pid"] is None
        assert child["exit_code"] is not None and child["exit_code"] != 0
        if text == "Crash.":
            assert child["exit_code"] == 7
        dictation = client.post("/api/dictation/understand", json={"version": DICTATION_VERSION, "text": "Hola."})
        assert dictation.status_code == 200
        recovered = client.post("/api/voice/speak", json={"text": "Otra frase.", "wait": True})
        assert recovered.status_code == 200
        assert voice.health()["child"]["pid"] != child["last_pid"]
    assert len(fixture.grants) == len(fixture.releases) == 2


def test_worker_start_failure_keeps_service_and_allows_retry(voice_factory, monkeypatch, tmp_path):
    fixture = voice_factory
    monkeypatch.setenv("CYRANO_FIXTURE_START_FAIL", "1")
    voice = fixture.build()
    app = create_app(64891, data_dir=tmp_path / "app", resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        reply = client.post("/api/voice/speak", json={"text": "Primera.", "wait": True})
        assert reply.status_code == 503 and reply.json()["detail"]["code"] == "voice_worker_unavailable"
        assert voice.health()["child"]["exit_code"] == 9
        assert client.post("/api/dictation/understand", json={
            "version": DICTATION_VERSION, "text": "Dictado.",
        }).status_code == 200
        monkeypatch.delenv("CYRANO_FIXTURE_START_FAIL")
        assert client.post("/api/voice/speak", json={"text": "Segunda.", "wait": True}).status_code == 200
    assert len(fixture.grants) == len(fixture.releases) == 2


def test_quality_checked_cancellation_keeps_the_worker_warm(voice_factory):
    voice = voice_factory.build(timeout=7, engine_id="qwen3-tts", check_takes=True)
    settings = VoiceSettings("default", "en", 1.0)
    try:
        active = voice.submit("Controlled audio.", settings)
        eventually(voice_factory.resume.with_suffix(".started").exists)
        original_pid = voice.health()["child"]["pid"]
        assert original_pid is not None and active.clips
        voice.cancel(active.id)
        assert voice.view(active, wait_s=8)["state"] == "cancelled"
        assert active.result is None
        following = voice.submit("Next utterance.", settings)
        assert voice.view(following, wait_s=8)["state"] == "succeeded"
        assert voice.health()["child"]["pid"] == original_pid
        assert len(voice_factory.grants) == 1
    finally:
        voice.close()


@pytest.mark.parametrize("check_takes", [False, True], ids=["unchecked", "checked"])
def test_stuck_cancellation_restarts_without_demand_and_power_releases_voice(
    voice_factory, tmp_path, monkeypatch, check_takes,
):
    monkeypatch.setattr(voice_process, "CANCEL_GRACE_S", 0.15)
    fixture = voice_factory
    voice = fixture.build(check_takes=check_takes)
    app = create_app(64891, data_dir=tmp_path / "app", resident_voice=voice)
    with TestClient(app, base_url=ORIGIN) as client:
        active = voice.submit("Hang.", ES)
        eventually(lambda: any(row.get("text") == "Hang." for row in fixture.requests()))
        old_pid = voice.health()["child"]["pid"]
        assert voice.cancel(active.id)["state"] in ("running", "cancelled")
        assert voice.view(active, wait_s=8)["state"] == "cancelled"
        assert fixture.instances[0].process_status()["pid"] is None
        eventually(lambda: voice.health()["state"] == "ready"
                   and voice.health()["child"]["pid"] != old_pid)
        recovery = voice.submit("Nueva voz.", ES)
        recovered = voice.view(recovery, wait_s=35)
        assert recovered["state"] == "succeeded", voice.health()
        assert voice.health()["child"]["pid"] != old_pid
        release = client.post("/api/voice/power", json={"paused": True})
        assert release.status_code == 200
        assert release.json()["state"] == "paused"
        assert release.json()["child"]["pid"] is None
        assert release.json()["child"]["memory"] is None
        assert release.json()["undo"] == {"paused": False}
        assert client.post("/api/voice/speak", json={"text": "En pausa."}).json()["detail"]["code"] == "voice_paused"
        assert client.post("/api/dictation/understand", json={
            "version": DICTATION_VERSION, "text": "Sigue disponible.",
        }).status_code == 200
        resume = client.post("/api/voice/power", json=release.json()["undo"])
        assert resume.status_code == 200 and resume.json()["state"] == "cold"
        assert client.post("/api/voice/speak", json={"text": "Tras reanudar.", "wait": True}).status_code == 200
    assert len(fixture.instances) == len(fixture.grants) == len(fixture.releases) == 3


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object ownership")
def test_closing_last_owner_handle_terminates_worker_and_releases_lease(voice_factory):
    fixture = voice_factory
    resident = fixture.build(prewarm=True)
    try:
        resident.start()
        eventually(lambda: resident.health()["state"] == "ready")
        engine = fixture.instances[0]
        pid = engine.process_status()["pid"]
        # Simulate Windows closing the last owner handle without a shutdown RPC.
        engine._job.close()
        eventually(lambda: engine.process_status()["state"] == "stopped" and bool(fixture.releases))
        assert resident.health()["state"] == "error"
        assert isinstance(engine.process_status()["exit_code"], int)
        assert not pid_alive(pid)
        assert all(row["op"] != "close" for row in fixture.requests())
    finally:
        resident.close()
    assert len(fixture.grants) == len(fixture.releases) == 1


def test_power_release_cancels_active_and_pending_work(voice_factory):
    resident = voice_factory.build(timeout=10)
    try:
        active = resident.submit("Hang.", ES)
        eventually(lambda: any(row.get("text") == "Hang." for row in voice_factory.requests()))
        pending = resident.submit("Pendiente.", ES)
        state = resident.power(paused=True)
        assert state["state"] == "paused" and state["child"]["state"] == "stopped"
        assert resident.view(active)["state"] == "cancelled"
        assert resident.view(pending)["state"] == "cancelled"
        assert not any(row.get("text") == "Pendiente." for row in voice_factory.requests())
        assert len(voice_factory.releases) == 1
    finally:
        resident.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows process flags")
def test_worker_helper_launch_flags_keep_windows_hooks_hidden(monkeypatch):
    import _winapi
    import subprocess

    from boltagon_hoard.voice_worker import hide_windows_helpers

    calls = []
    monkeypatch.setattr(_winapi, "CreateProcess", lambda *args: calls.append(args))
    hide_windows_helpers()
    _winapi.CreateProcess(None, "helper", None, None, False,
                          subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS, None, None, None)
    assert calls[0][5] == subprocess.CREATE_NO_WINDOW
