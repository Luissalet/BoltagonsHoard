"""Replay a labelled synthetic dictation bank against local speech models."""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
import sys
import time
import unicodedata
from contextlib import nullcontext
from pathlib import Path


RATE = 16000
LANGUAGE_TAG = re.compile(r"\s*<[a-z]{2}(?:-[A-Za-z0-9]+)*>\s*$", re.IGNORECASE)


def words(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())


def distance(expected, actual):
    previous = list(range(len(actual) + 1))
    for index, source in enumerate(expected, 1):
        row = [index]
        for offset, target in enumerate(actual, 1):
            row.append(min(row[-1] + 1, previous[offset] + 1,
                           previous[offset - 1] + (source != target)))
        previous = row
    return previous[-1]


def errors(reference, hypothesis):
    expected, actual = words(reference), words(hypothesis)
    expected_chars, actual_chars = "".join(expected), "".join(actual)
    return {
        "word_errors": distance(expected, actual), "words": len(expected),
        "char_errors": distance(expected_chars, actual_chars), "chars": len(expected_chars),
    }


class Whisper:
    mode = "final-only"

    def __init__(self, model_dir, device):
        dll_handles = []
        if device == "cuda":
            from cyrano_hoard.hoard_link.media.stt import cuda_dll_dirs

            dll_handles = [os.add_dll_directory(str(directory)) for directory in cuda_dll_dirs()]
            import ctranslate2

            if ctranslate2.get_cuda_device_count() != 1:
                raise RuntimeError("Expected one masked CUDA device")
        from faster_whisper import WhisperModel

        self.dll_handles = dll_handles
        self.model = WhisperModel(str(model_dir), device=device, device_index=0,
                                  compute_type="float16" if device == "cuda" else "int8",
                                  cpu_threads=2, num_workers=1, local_files_only=True)

    def start(self):
        pass

    def partial(self, samples, end):
        return ""

    def finish(self, samples):
        segments, _ = self.model.transcribe(samples, language="es", beam_size=5, vad_filter=True,
                                            condition_on_previous_text=False, word_timestamps=False)
        return " ".join(segment.text.strip() for segment in segments if segment.text.strip())


class Parakeet:
    mode = "buffered-prefix"

    def __init__(self, model_dir):
        from sherpa_onnx import OfflineRecognizer

        self.model = OfflineRecognizer.from_transducer(**transducer_files(model_dir), provider="cpu",
                                                       model_type="nemo_transducer", num_threads=2)

    def start(self):
        pass

    def partial(self, samples, end):
        # Reserve the full decode for finish() so EOF isn't decoded twice.
        return self.finish(samples[:end]) if end < len(samples) else ""

    def finish(self, samples):
        stream = self.model.create_stream()
        stream.accept_waveform(RATE, samples)
        self.model.decode_stream(stream)
        return stream.result.text.strip()


class Nemotron:
    mode = "stateful-streaming"

    def __init__(self, model_dir, *, padding):
        from sherpa_onnx import OnlineRecognizer

        self.model = OnlineRecognizer.from_transducer(**transducer_files(model_dir), provider="cpu",
                                                      enable_endpoint_detection=False, num_threads=2)
        self.lead_ms, self.tail_ms = padding

    def start(self):
        self.stream = self.model.create_stream()
        self.stream.set_option("language", "es-ES")
        self.end = 0
        self.pad(self.lead_ms)

    def partial(self, samples, end):
        self.stream.accept_waveform(RATE, samples[self.end:end])
        self.end = end
        return self.decode()

    def finish(self, samples):
        self.pad(self.tail_ms)
        self.stream.input_finished()
        return self.decode()

    def pad(self, ms):
        import numpy as np

        if ms:
            self.stream.accept_waveform(RATE, np.zeros(RATE * ms // 1000, dtype=np.float32))

    def decode(self):
        while self.model.is_ready(self.stream):
            self.model.decode_stream(self.stream)
        return LANGUAGE_TAG.sub("", self.model.get_result(self.stream)).strip()


def transducer_files(model_dir):
    files = {part: model_dir / f"{part}.int8.onnx" for part in ("encoder", "decoder", "joiner")}
    files["tokens"] = model_dir / "tokens.txt"
    for path in files.values():
        if not path.is_file():
            raise FileNotFoundError(path)
    return {key: str(path) for key, path in files.items()}


def read_bank(manifest, audio_dir):
    from faster_whisper.audio import decode_audio

    rows = json.loads(manifest.read_text(encoding="utf-8-sig"))["cases"]
    if not rows or len(rows) != len({row["case"] for row in rows}):
        raise ValueError("Expected a nonempty bank with unique case IDs")
    for row in rows:
        wav = (audio_dir / row["wav"]).resolve()
        if not wav.is_relative_to(audio_dir.resolve()):
            raise ValueError("Bank audio must be inside the supplied audio directory")
        samples = decode_audio(str(wav), sampling_rate=RATE)
        voice_end = float(row["voice_end_ms"])
        if not 0 < voice_end <= len(samples) * 1000 / RATE + 1 or not words(row["texts"]["full"]):
            raise ValueError(f"Invalid voice end or reference in case {row['case']}")
        # Match the last audible sample across models. File-dependent trailing
        # padding is excluded so the anchor isn't affected by WAV export settings.
        yield row["case"], row["texts"]["full"], samples[:round(voice_end * RATE / 1000)]


def replay(engine, samples, chunk_ms, *, clock=time.perf_counter, sleep=time.sleep):
    engine.start()
    started = clock()
    duration = len(samples) / RATE
    chunk = max(1, round(chunk_ms * RATE / 1000))
    first = None
    calls = 0.0
    for end in range(chunk, len(samples) + chunk, chunk):
        end = min(end, len(samples))
        sleep(max(0.0, started + end / RATE - clock()))
        decode_start = clock()
        partial = engine.partial(samples, end)
        decode_end = clock()
        calls += decode_end - decode_start
        if first is None and partial:
            first = decode_end - started
    final_start = clock()
    text = engine.finish(samples)
    completed = clock()
    if first is None and text:
        first = completed - started
    return {
        "text": text, "duration_ms": round(duration * 1000, 3),
        "first_text_ms": round(first * 1000, 3) if first is not None else None,
        "final_after_voice_ms": round((completed - started - duration) * 1000, 3),
        "final_decode_ms": round((completed - final_start) * 1000, 3),
        "decode_ms": round((calls + completed - final_start) * 1000, 3),
    }


def summary(rows):
    result = {}
    for name in ("first_text_ms", "final_after_voice_ms", "final_decode_ms", "decode_ms"):
        values = sorted(row[name] for row in rows if row[name] is not None)
        if values:
            result[name] = {f"p{p}": values[math.ceil(len(values) * p / 100) - 1] for p in (50, 95)}
    result["wer"] = sum(row["word_errors"] for row in rows) / sum(row["words"] for row in rows)
    result["cer"] = sum(row["char_errors"] for row in rows) / sum(row["chars"] for row in rows)
    result["empty"] = sum(not row["text"] for row in rows)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("turbo", "parakeet", "nemotron"))
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--audio-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--chunk-ms", type=int, default=560)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--nemotron-padding", type=int, nargs=2, metavar=("LEAD_MS", "TAIL_MS"))
    parser.add_argument("--onnx-runtime-dir", type=Path)
    parser.add_argument("--gpu2-lock", type=Path)
    parser.add_argument("--gpu2-uuid")
    parser.add_argument("--lock-owner")
    args = parser.parse_args()
    if args.repeats <= 0 or args.chunk_ms <= 0:
        parser.error("repeats and chunk size must be positive")
    if not args.model_dir.is_dir():
        parser.error("model directory must already exist")
    if args.nemotron_padding is not None and (args.engine != "nemotron" or min(args.nemotron_padding) < 0):
        parser.error("Nonnegative lead and tail padding are available only for Nemotron")
    device = "cpu"
    if args.gpu2_lock or args.gpu2_uuid or args.lock_owner:
        if (args.engine != "turbo" or not args.gpu2_lock or not args.gpu2_uuid
                or not re.fullmatch(r"GPU-[a-f0-9-]+", args.gpu2_uuid)
                or os.environ.get("CUDA_VISIBLE_DEVICES") != args.gpu2_uuid
                or not args.lock_owner or not args.gpu2_lock.is_file()
                or args.lock_owner not in args.gpu2_lock.read_text(encoding="utf-8").splitlines()):
            parser.error("CUDA requires the GPU2 UUID mask and an owned GPU2 lock")
        device = "cuda"
    dll = None
    if args.onnx_runtime_dir is not None:
        dll = (args.onnx_runtime_dir / "onnxruntime.dll").resolve()
        if sys.platform != "win32" or args.engine == "turbo" or not dll.is_file():
            parser.error("Provide a local Windows onnxruntime.dll directory for an ONNX engine")
    search_path = os.add_dll_directory(str(dll.parent)) if dll else nullcontext()
    with search_path:
        if dll:
            # Load the selected runtime before imports can resolve an older DLL.
            ctypes.WinDLL(str(dll))
        bank = list(read_bank(args.manifest, args.audio_dir))
        start = time.perf_counter()
        if args.engine == "turbo":
            engine = Whisper(args.model_dir, device)
        elif args.engine == "parakeet":
            engine = Parakeet(args.model_dir)
        else:
            engine = Nemotron(args.model_dir, padding=args.nemotron_padding or (0, 560))
    load_ms = (time.perf_counter() - start) * 1000
    _, _, warmup = bank[0]
    replay(engine, warmup, args.chunk_ms)
    rows = []
    for run in range(1, args.repeats + 1):
        for case, reference, samples in bank:
            row = replay(engine, samples, args.chunk_ms)
            rows.append({"case": case, "run": run, "reference": reference, **row,
                         **errors(reference, row["text"])})
    result = {"engine": args.engine, "mode": engine.mode, "device": device, "language": "es",
              "chunk_ms": args.chunk_ms, "load_ms": round(load_ms, 3), "repeats": args.repeats,
              "summary": summary(rows), "samples": rows}
    if isinstance(engine, Nemotron):
        result["padding_ms"] = {"lead": engine.lead_ms, "tail": engine.tail_ms}
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
