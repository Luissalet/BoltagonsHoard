import math
from array import array

import pytest

from boltagon_hoard.voice_quality import PEAK_LIMIT, TARGET_RMS, LiveLeveler, TakeRejected, check_and_level

RATE = 8000


def tone(amplitude, seconds=0.35):
    return array("h", (round(amplitude * math.sin(2 * math.pi * 200 * n / RATE))
                       for n in range(round(seconds * RATE)))).tobytes()


def peak_limited_tone():
    samples = array("h", tone(400, seconds=0.5))
    samples[0] = 30_000
    return samples.tobytes()


@pytest.mark.parametrize(("pcm", "reason"), [
    (b"", "empty_audio"),
    (b"\0", "invalid_audio"),
    (bytes(RATE), "silence"),
    (tone(1200) + bytes(RATE * 3) + tone(1200), "long_silence"),
    (array("h", [32767] * 1000).tobytes(), "clipping"),
    (tone(350) + tone(9000), "level_jump"),
], ids=["empty", "odd-bytes", "silent", "long-pause", "clipped", "level-jump"])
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


def test_leveling_preserves_pauses_inside_a_phrase():
    speech = tone(1000, seconds=0.4)
    pause = bytes(2 * RATE)
    leveled = check_and_level(speech, RATE)
    assert check_and_level(speech + pause + speech, RATE) == leveled + pause + leveled


class Engine:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.seeds = []

    def load(self, stop):
        pass

    def synthesize(self, text, settings, stop):
        self.seeds.append(settings.seed)
        return next(self.outputs)

    def close(self):
        pass


def resident_for(tmp_path, engine, transcribe):
    from boltagon_hoard.voice import ResidentVoice

    return ResidentVoice(tmp_path, factory=lambda: engine, engine_id="quality-double",
                         check_takes=True, cache_transcriber=transcribe)


@pytest.mark.parametrize("reason", ["long_silence", "level_jump"])
def test_bad_join_from_phrase_cache_plays_without_caching_the_combination(tmp_path, reason):
    from boltagon_hoard.voice_engine import VoiceSettings

    engine = Engine([])
    voice = resident_for(tmp_path, engine, lambda *_: None)
    settings = VoiceSettings("default", "en", 1.0)
    first, second = "The boxes are ready.", "Close the door."
    text = f"{first} {second}"
    if reason == "long_silence":
        silence = bytes(round(0.8 * RATE) * 2)
        left, right = tone(1000) + silence, silence + tone(1000)
    else:
        left = check_and_level(peak_limited_tone(), RATE)
        right = check_and_level(tone(6000, seconds=0.5), RATE)
    voice.cache.write(voice.cache.path(first, settings), iter((left,)))
    voice.cache.write(voice.cache.path(second, settings), iter((right,)))
    try:
        job = voice.submit(text, settings)
        result = voice.view(job, wait_s=5)
        assert result["state"] == "succeeded" and result["quality_warnings"] == [reason]
        assert [clip.pcm() for clip in job.clips] == [left, right]
        assert job.result.pcm() == left + right
        assert not voice.cache.path(text, settings).exists()
        assert not engine.seeds
    finally:
        voice.close()


def test_two_unusable_takes_fail_without_audio_or_cached_entry(tmp_path):
    from boltagon_hoard.voice_engine import VoiceSettings

    engine = Engine([b"", b"\0"])
    voice = resident_for(tmp_path, engine, None)
    try:
        job = voice.submit("The boxes are ready.", VoiceSettings("default", "en", 1.0, seed=23))
        result = voice.view(job, wait_s=5)
        assert result["error"]["code"] == "voice_quality_failed"
        assert result["error"]["cause"]["code"] == "invalid_audio"
        assert engine.seeds == [23, 22]
        assert not job.clips and job.result is None and not list(tmp_path.rglob("*.wav"))
    finally:
        voice.close()


def test_second_take_is_the_only_audio_published_and_cache_reuses_it(tmp_path):
    import hashlib

    from boltagon_hoard.voice_engine import VoiceSettings

    accepted = tone(950)
    engine = Engine([b"", accepted])
    seen = []

    def transcribe(pcm, rate, lang):
        seen.append((pcm, rate, lang))
        return "Las cajas están listas."

    voice = resident_for(tmp_path, engine, transcribe)
    try:
        settings = VoiceSettings("default", "es-ES", 1.0)
        first = voice.submit("Las cajas están listas.", settings, conversation_id="qa-talk")
        assert voice.view(first, wait_s=5)["state"] == "succeeded"
        seed = int(hashlib.sha256(b"qa-talk").hexdigest()[:16], 16) & ((1 << 63) - 1)
        assert engine.seeds == [seed, seed ^ 1]
        expected = check_and_level(accepted, RATE)
        assert seen == [(expected, RATE, "es-ES")]
        assert first.result.pcm() == b"".join(clip.pcm() for clip in first.clips) == expected

        repeated = voice.submit("Las cajas están listas.", settings, conversation_id="qa-talk")
        assert voice.view(repeated, wait_s=5)["cached"]
        assert repeated.result.pcm() == expected and engine.seeds == [seed, seed ^ 1]
    finally:
        voice.close()


def test_transcript_mismatch_plays_first_take_and_only_keeps_the_job_wav(tmp_path):
    from boltagon_hoard.voice_engine import VoiceSettings

    take = tone(900)
    engine = Engine([take])
    voice = resident_for(tmp_path, engine, lambda *_: "La caja está vacía.")
    try:
        job = voice.submit("La caja tiene 846291750340 etiquetas.", VoiceSettings("default", "es-ES", 1.0))
        result = voice.view(job, wait_s=5)
        assert result["state"] == "succeeded" and result["error"] is None
        assert result["quality_warnings"] == ["transcript_mismatch"]
        assert len(engine.seeds) == 1
        assert job.result.pcm() == b"".join(clip.pcm() for clip in job.clips) == LiveLeveler().apply(take)
        assert not list(tmp_path.glob("*.wav"))
    finally:
        voice.close()


def test_acoustically_valid_take_plays_without_transcriber_but_is_not_reused(tmp_path):
    from boltagon_hoard.voice_engine import VoiceSettings

    engine = Engine([tone(900), tone(1300)])
    voice = resident_for(tmp_path, engine, lambda *_: None)
    try:
        settings = VoiceSettings("default", "en", 1.0)
        for _ in range(2):
            job = voice.submit("The boxes are ready.", settings)
            result = voice.view(job, wait_s=5)
            assert result["state"] == "succeeded" and not result["cached"]
            assert result["quality_warnings"] == ["transcription_unavailable"]
            assert job.result.path.parent.name.startswith(".job-")
        assert len(engine.seeds) == 2 and not list(tmp_path.glob("*.wav"))
    finally:
        voice.close()


def test_only_reusable_cache_waits_for_verification(tmp_path):
    from threading import Event

    from boltagon_hoard.voice_engine import VoiceSettings

    verifying, finish = Event(), Event()

    def transcribe(*_):
        verifying.set()
        assert finish.wait(5)
        return "The boxes are ready."

    voice = resident_for(tmp_path, Engine([tone(1000)]), transcribe)
    try:
        job = voice.submit("The boxes are ready.", VoiceSettings("default", "en", 1.0))
        assert verifying.wait(5)
        assert voice.view(job)["state"] == "running"
        assert voice.stream_item(job, 0)[0] == "audio"
        assert not list(tmp_path.glob("*.wav"))
        finish.set()
        assert voice.view(job, wait_s=5)["state"] == "succeeded"
        assert job.clips and job.result.path.is_file()
    finally:
        finish.set()
        voice.close()


def test_cached_transcript_accepts_amount_format_but_keeps_value():
    from boltagon_hoard.voice_quality import transcript_matches

    assert transcript_matches("Confirma veinticinco euros.", "Confirma 25 €.", "es-ES")
    assert not transcript_matches("Confirma veinticinco euros.", "Confirma 27 €.", "es-ES")


@pytest.mark.parametrize("tail,warning", [(bytes(RATE * 3), "long_silence"), (b"\0", "invalid_audio")], ids=["long-pause", "odd-bytes"])
def test_inference_packets_play_before_acoustic_checks(tmp_path, monkeypatch, tail, warning):
    from threading import Event

    from boltagon_hoard import voice as service
    from boltagon_hoard.voice_engine import VoiceSettings

    first_packet, finish = Event(), Event()

    class PipeDouble(Engine):
        def process_status(self):
            return {"state": "ready", "pid": None}

        def stream_pcm(self, text, settings, stop):
            self.seeds.append(settings.seed)
            yield tone(800)
            first_packet.set()
            assert finish.wait(5)
            yield tail

    monkeypatch.setattr(service, "ProcessVoiceEngine", PipeDouble)
    engine = PipeDouble([])
    voice = resident_for(tmp_path, engine, lambda *_: "The boxes are ready.")
    try:
        job = voice.submit("The boxes are ready.", VoiceSettings("default", "en", 1.0))
        assert first_packet.wait(5)
        first = LiveLeveler().apply(tone(800))
        assert voice.stream_item(job, 0)[1].pcm() == first
        assert not list(tmp_path.glob("*.wav"))
        finish.set()
        result = voice.view(job, wait_s=5)
        assert result["state"] == "succeeded" and result["quality_warnings"] == [warning]
        assert len(engine.seeds) == 1 and job.result.pcm() == (first if warning == "invalid_audio" else first + tail)
        assert not list(tmp_path.glob("*.wav"))
    finally:
        finish.set()
        voice.close()


@pytest.mark.parametrize("case", ["retry", "phrase_join", "cached_phrase_join", "level_join",
                                  "marked_pause", "marked_pause_level_join"])
def test_agent_bridge_delivers_the_same_pcm_live_and_from_cache(tmp_path, monkeypatch, case):
    import asyncio
    import base64
    import io
    import json
    import wave
    from urllib.parse import urlsplit

    from fastapi.testclient import TestClient
    from mcp.shared.memory import create_connected_server_and_client_session

    from boltagon_hoard.hoard_link import bridge as transport
    from boltagon_hoard.main import create_app
    from boltagon_hoard.mcp import _DisplayNameBridge

    port = 59543
    origin = f"http://127.0.0.1:{port}"
    data = tmp_path / "profile"
    first, second = "The boxes are ready.", "Close the door."
    marker = " [[pause:2000ms]] " if case.startswith("marked_pause") else " "
    marked_silence = bytes(4 * RATE) if case.startswith("marked_pause") else b""
    expected_warnings = []
    if case == "retry":
        text = first
        takes = [b"", tone(1000)]
        transcripts = iter((first,))
        expected = check_and_level(tone(1000), RATE)
    elif case in {"level_join", "marked_pause_level_join"}:
        text = f"{first}{marker}{second}"
        quiet = peak_limited_tone()
        loud = tone(6000, seconds=0.5)
        takes = [quiet, loud]
        transcripts = iter((first, second))
        expected = LiveLeveler().apply(quiet) + marked_silence + LiveLeveler().apply(loud)
        expected_warnings = ["level_jump"]
    else:
        text = f"{first}{marker}{second}"
        silence = bytes(round((0.2 if marked_silence else 0.8) * RATE) * 2)
        left, right = tone(1000, seconds=0.4), tone(1250, seconds=0.4)
        takes = [left + silence, silence + right]
        transcripts = iter((first, second))
        expected = LiveLeveler().apply(takes[0]) + marked_silence + LiveLeveler().apply(takes[1])
        expected_warnings = [] if marked_silence else ["long_silence"]
    engine = Engine(takes)
    voice = resident_for(data / "cache", engine, lambda *_: next(transcripts))
    app = create_app(port, data_dir=data, resident_voice=voice)
    bridge = _DisplayNameBridge(app="boltagon", service="boltagon-hoard", package="boltagon_hoard", default_port=port,
                               base_url=origin, token_file=data / "mcp-token", autostart=False)
    monkeypatch.delenv("BOLTAGON_TOKEN", raising=False)
    monkeypatch.setenv("BOLTAGON_TOKEN_FILE", str(data / "mcp-token"))

    with TestClient(app, base_url=origin) as browserless:
        def get(url, timeout):
            assert url.startswith(origin + "/")
            return browserless.get(urlsplit(url).path).json()

        async def post(url, payload, headers, timeout, *_):
            assert url.startswith(origin + "/")
            reply = await asyncio.to_thread(browserless.post, urlsplit(url).path, json=payload, headers=headers)
            return reply.status_code, reply.json(), reply.text

        monkeypatch.setattr(transport, "_get_blocking", get)
        monkeypatch.setattr(transport, "_post", post)

        async def exercise():
            async with create_connected_server_and_client_session(bridge.build_server()) as agent:
                if case == "cached_phrase_join":
                    reply = await agent.call_tool("voice_speak", {
                        "text": first, "lang": "en", "wait": True, "conversation_id": "mpc-check",
                    })
                    assert not reply.isError, reply
                    assert reply.structuredContent["state"] == "succeeded"
                controls = []
                for expected_cache in (False, not expected_warnings):
                    reply = await agent.call_tool("voice_speak", {
                        "text": text, "lang": "en", "wait": True, "conversation_id": "mpc-check",
                    })
                    assert not reply.isError, reply
                    job = reply.structuredContent
                    assert job["cached"] is expected_cache and job["state"] == "succeeded"
                    assert job["quality_warnings"] == expected_warnings
                    stream = browserless.get(job["stream_url"])
                    assert stream.status_code == 200
                    events = [json.loads(line) for line in stream.iter_lines()]
                    pcm = b"".join(base64.b64decode(event["data_base64"])
                                   for event in events if event["type"] == "audio")
                    assert len(pcm) == len(expected)
                    with wave.open(io.BytesIO(browserless.get(job["audio_url"]).content), "rb") as wav:
                        assert pcm == wav.readframes(wav.getnframes())
                    controls.append(pcm)
                assert controls == [expected, expected]

        asyncio.run(exercise())
    assert len(engine.seeds) == 2
