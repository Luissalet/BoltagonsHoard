from __future__ import annotations

import io
import wave
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from boltagon_hoard import speech_stream
from boltagon_hoard.main import create_app
from boltagon_hoard.resident_stt import LiveSpeechPhases, ResidentUnavailable
from boltagon_hoard.speech_stream import VERSION

URL = "ws://127.0.0.1:18738/api/speech/stream"
ORIGIN = "http://127.0.0.1:18738"
PCM = b"\x01\x00" * 16_000


class Resident:
    enabled = True
    gpu = 1

    def __init__(self):
        self.calls = []
        self.error = None

    def warm(self):
        return None

    def close(self):
        pass

    def recognize(self, audio, *, attempt, **options):
        with wave.open(io.BytesIO(audio), "rb") as wav:
            assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16_000, 1, 2)
            frames = wav.getnframes()
        self.calls.append(options)
        if self.error:
            raise self.error
        attempt.model = "test-model"
        return f"text {frames}", "es", frames / 16_000


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_TTS_ENGINE", "off")
    monkeypatch.delenv("BOLTAGON_WEB_ORIGINS", raising=False)
    monkeypatch.delenv("CYRANO_WEB_ORIGINS", raising=False)
    resident = Resident()
    family_calls = []

    def family(path, **options):
        with wave.open(path, "rb") as audio:
            family_calls.append((audio.getnframes(), options))
        return {"ok": True, "text": "family text", "language": "es", "duration_s": 1}

    app = create_app(port=18738, data_dir=tmp_path, resident_stt=resident, transcriber=family)
    with TestClient(app, base_url=ORIGIN) as client:
        yield SimpleNamespace(client=client, resident=resident, family_calls=family_calls)


def start(ws, **arguments):
    ws.send_json({"type": "start", "encoding": "pcm_s16le", "version": VERSION, **arguments})
    assert ws.receive_json() == {"type": "ready", "version": VERSION}


def test_partials_two_utterances_and_session_final(service):
    client = service.client
    with client.websocket_connect(URL, headers={"origin": ORIGIN}) as ws:
        start(ws, vocabulary=["Lucía"])
        ws.send_bytes(PCM[:17])
        ws.send_bytes(PCM[17:])
        partial = ws.receive_json()
        assert (partial["type"], partial["utterance"], partial["text"]) == ("partial", 1, "text 16000")
        assert partial["audio_bytes"] == len(PCM)
        assert partial["trace"]["route"] == "resident"

        ws.send_json({"type": "end_utterance"})
        first = ws.receive_json()
        assert (first["type"], first["scope"], first["text"]) == ("final", "utterance", partial["text"])
        assert len(service.resident.calls) == 1
        assert first["stream_timing"]["reused_partial"] is True
        assert first["stream_timing"]["boundary_to_dispatch_ms"] == 0

        ws.send_bytes(PCM[:3200])
        ws.send_json({"type": "end_input"})
        second = ws.receive_json()
        assert (second["type"], second["utterance"], second["text"]) == ("final", 2, "text 1600")
        timing = second["stream_timing"]
        assert timing["reused_partial"] is False and timing["partial_drain_ms"] is None
        assert timing["boundary_to_final_ms"] >= timing["boundary_to_dispatch_ms"] >= timing["slot_wait_ms"] >= 0
        assert timing["worker_wait_ms"] >= 0 and timing["audio_prepare_ms"] >= 0
        assert ws.receive_json() == {
            "type": "final", "scope": "session", "utterances": 2, "text": "text 16000 text 1600",
        }
        # This message reaches the application because end_input didn't close the transport.
        ws.send_bytes(PCM[:3200])
        assert ws.receive_json()["code"] == "input_ended"
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1008

    assert all(
        call["hotwords"] == "Lucía" and call["beam_size"] == 1 and call["streaming"]
        for call in service.resident.calls
    )
    assert not service.family_calls


def test_final_recognizes_audio_added_after_partial(service):
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_bytes(PCM)
        assert ws.receive_json()["text"] == "text 16000"
        ws.send_bytes(PCM[:6400])
        ws.send_json({"type": "end_input"})
        assert ws.receive_json()["text"] == "text 19200"
        assert ws.receive_json()["text"] == "text 19200"
    assert len(service.resident.calls) == 2


def test_slow_partial_leaves_room_for_the_final(service, monkeypatch):
    from threading import Event

    clock = 0.0
    recognize = service.resident.recognize
    second_snapshot = Event()

    def slow_first(audio, **options):
        nonlocal clock
        if not service.resident.calls:
            clock += 0.8
        return recognize(audio, **options)

    partial_checks = []
    due = speech_stream.SpeechConnection._partial_due

    def capture_due(connection, size, previous_size, previous_time):
        decision = due(connection, size, previous_size, previous_time)
        partial_checks.append((size, previous_size, decision))
        if size == len(PCM) * 2:
            second_snapshot.set()
        return decision

    monkeypatch.setattr(speech_stream, "monotonic", lambda: clock)
    monkeypatch.setattr(speech_stream.SpeechConnection, "_partial_due", capture_due)
    monkeypatch.setattr(service.resident, "recognize", slow_first)
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_bytes(PCM)
        assert ws.receive_json()["type"] == "partial"
        ws.send_bytes(PCM)
        assert second_snapshot.wait(3)
        ws.send_json({"type": "end_utterance"})
        final = ws.receive_json()
        assert (final["type"], final["text"]) == ("final", "text 32000")
        assert not final["stream_timing"]["reused_partial"]
        assert service.resident.calls[-1].get("stop") is None
        assert (len(PCM) * 2, len(PCM), False) in partial_checks

        ws.send_bytes(PCM)
        assert ws.receive_json()["type"] == "partial"
        ws.send_json({"type": "end_input"})
        assert ws.receive_json()["type"] == "final"
        assert ws.receive_json()["scope"] == "session"


def test_only_final_can_use_family_fallback(service):
    service.resident.error = ResidentUnavailable("resident_disabled")
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_bytes(PCM)
        ws.send_json({"type": "end_input"})
        assert ws.receive_json()["engine"] == "family"
        assert ws.receive_json()["text"] == "family text"
    assert len(service.family_calls) == 1


def test_empty_input_finishes_without_recognition(service):
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_json({"type": "end_input"})
        assert ws.receive_json() == {"type": "final", "scope": "session", "text": "", "utterances": 0}
    assert not service.resident.calls


def test_rejects_malformed_pcm(service):
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_bytes(b"\x01")
        ws.send_json({"type": "end_input"})
        assert ws.receive_json()["code"] == "invalid_audio"
    assert not service.resident.calls


def test_rejects_untrusted_browser_origin(service):
    with pytest.raises(WebSocketDisconnect) as rejected:
        with service.client.websocket_connect(URL, headers={"origin": "http://127.0.0.1:19100"}):
            pass
    assert rejected.value.code == 1008


def test_webm_opus_fragments_are_one_utterance(service):
    av = pytest.importorskip("av")
    output = io.BytesIO()
    with av.open(output, "w", format="webm") as container:
        stream = container.add_stream("libopus", rate=48_000)
        stream.layout = "mono"
        for _ in range(10):
            frame = av.AudioFrame("s16", layout="mono", samples=960)
            frame.sample_rate = 48_000
            frame.planes[0].update(b"\x01\x00" * 960)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    webm = output.getvalue()

    with service.client.websocket_connect(URL) as ws:
        start(ws, encoding="webm_opus")
        ws.send_bytes(webm[:91])
        ws.send_bytes(webm[91:])
        ws.send_json({"type": "end_input"})
        final = ws.receive_json()
        assert final["type"] == "final"
        assert final["scope"] == "utterance"
        assert final["audio_bytes"] == len(webm)
        assert final["duration_s"] == pytest.approx(0.2, abs=0.03)
        assert ws.receive_json()["scope"] == "session"


def test_end_input_reuses_an_inflight_full_snapshot(service):
    from threading import Event

    entered = Event()
    release = Event()
    recognize = service.resident.recognize

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return recognize(*args, **kwargs)

    service.resident.recognize = delayed
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_bytes(PCM)
        assert entered.wait(2)
        ws.send_json({"type": "end_input"})
        release.set()
        events = []
        while not events or events[-1]["scope"] != "session":
            events.append(ws.receive_json())

    assert len(service.resident.calls) == 1
    assert [(event["scope"], event["text"]) for event in events if event["type"] == "final"] == [
        ("utterance", "text 16000"), ("session", "text 16000")
    ]


def test_resident_failure_is_typed_when_final_fallback_is_disabled(service):
    service.resident.error = ResidentUnavailable("resident_disabled")
    with service.client.websocket_connect(URL) as ws:
        start(ws, fallback=False)
        ws.send_bytes(PCM[:3200])
        ws.send_json({"type": "end_input"})
        event = ws.receive_json()
        assert (event["type"], event["code"], event["cause"]) == (
            "error", "transcription_unavailable", "resident_disabled",
        )
    assert not service.family_calls


def test_live_encoder_limits_only_right_padding(monkeypatch):
    whisper = pytest.importorskip("faster_whisper")
    np = pytest.importorskip("numpy")
    from boltagon_hoard.live_whisper import LiveWhisperModel

    monkeypatch.setattr(whisper.WhisperModel, "encode", lambda _, features: features)
    model = LiveWhisperModel.__new__(LiveWhisperModel)
    model.feature_extractor = SimpleNamespace(sampling_rate=16_000, hop_length=160)
    mel = np.arange(128 * 3000, dtype=np.float32).reshape(128, 3000)
    phases = LiveSpeechPhases()
    with model.live_window(127_999, phases=phases):
        assert np.array_equal(model.encode(mel), mel[:, :1200])
        assert phases.encoder_ms is not None and phases.encoder_ms >= 0
        with model.live_window(16_001):
            assert np.array_equal(model.encode(mel), mel[:, :800])
        assert model.encode(mel).shape[-1] == 1200
    with model.live_window(128_001):
        assert model.encode(mel) is mel
    assert model.encode(mel) is mel


def test_live_decoder_checks_cancellation_before_generating(monkeypatch):
    whisper = pytest.importorskip("faster_whisper")
    from boltagon_hoard.live_whisper import LiveWhisperModel

    calls = []
    monkeypatch.setattr(whisper.WhisperModel, "generate_with_fallback", lambda *_: calls.append("decode") or "result")
    model = LiveWhisperModel.__new__(LiveWhisperModel)
    model.feature_extractor = SimpleNamespace(sampling_rate=16_000, hop_length=160)
    phases = LiveSpeechPhases()

    with model.live_window(16_000, phases=phases):
        assert model.generate_with_fallback(None, None, None, None) == "result"
    assert phases.decoder_ms is not None and phases.decoder_ms >= 0

    def superseded():
        raise ResidentUnavailable("resident_superseded")

    with model.live_window(16_000, check=superseded), pytest.raises(ResidentUnavailable, match="resident_superseded"):
        model.generate_with_fallback(None, None, None, None)
    assert calls == ["decode"]


def test_end_input_supersedes_partial_when_more_audio_arrived(service):
    from threading import Event

    entered = Event()
    recognize = service.resident.recognize

    def interrupted(*args, stop=None, **kwargs):
        if stop is not None:
            entered.set()
            assert stop.wait(2)
            raise ResidentUnavailable("resident_superseded")
        return recognize(*args, **kwargs)

    service.resident.recognize = interrupted
    with service.client.websocket_connect(URL) as ws:
        start(ws)
        ws.send_bytes(PCM)
        assert entered.wait(2)
        ws.send_bytes(PCM[:6400])
        ws.send_json({"type": "end_input"})
        final = ws.receive_json()
        assert (final["type"], final["scope"], final["text"]) == ("final", "utterance", "text 19200")
        assert final["stream_timing"]["partial_drain_ms"] >= 0
        assert ws.receive_json()["text"] == final["text"]
    assert len(service.resident.calls) == 1
    assert not service.family_calls


def test_final_interrupts_another_connections_partial(service):
    from threading import Event

    entered = Event()
    canceled = Event()
    recognize = service.resident.recognize

    def interrupted(*args, stop=None, **kwargs):
        if stop is not None:
            entered.set()
            assert stop.wait(3)
            canceled.set()
            raise ResidentUnavailable("resident_superseded")
        assert canceled.is_set()
        return recognize(*args, **kwargs)

    service.resident.recognize = interrupted
    with service.client.websocket_connect(URL) as first:
        start(first)
        first.send_bytes(PCM)
        assert entered.wait(3)
        with service.client.websocket_connect(URL) as second:
            start(second)
            second.send_bytes(PCM[:3200])
            second.send_json({"type": "end_input"})
            assert second.receive_json()["text"] == "text 1600"
            assert second.receive_json()["scope"] == "session"

        first.send_json({"type": "end_input"})
        assert first.receive_json()["text"] == "text 16000"
        assert first.receive_json()["scope"] == "session"

    assert len(service.resident.calls) == 2
    assert not service.family_calls
