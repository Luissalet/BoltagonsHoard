"""Isolated, offline worker. Launch only under an exclusive Hub admission and CUDA UUID mask."""

import ctypes
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import sys
import threading
import time
import unicodedata


def restrict():
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = ctypes.c_void_p(-1)
        available, system = ctypes.c_size_t(), ctypes.c_size_t()
        if not kernel.GetProcessAffinityMask(handle, ctypes.byref(available), ctypes.byref(system)):
            raise OSError("affinity")
        bits = [1 << n for n in range(64) if available.value & (1 << n)]
        if not kernel.SetProcessAffinityMask(handle, ctypes.c_size_t(sum(bits[-2:]))):
            raise OSError("affinity")
        if not kernel.SetPriorityClass(handle, 0x40):
            raise OSError("priority")
    else:
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[-2:])
        os.nice(15)


def watchdog(path):
    while True:
        try:
            if abs(time.time() - path.stat().st_mtime) > 24:
                os._exit(75)
        except OSError:
            os._exit(75)
        time.sleep(2)


def words(text):
    # Keep the studio's word boundaries, including contractions, when gating deployment.
    tokens = re.findall(r"[^\W_]+(?:['’][^\W_]+)*", unicodedata.normalize("NFC", text))
    return [word.casefold() for word in tokens]


def edits(expected, actual):
    line = list(range(len(actual) + 1))
    for i, a in enumerate(expected, 1):
        next_line = [i]
        for j, b in enumerate(actual, 1):
            next_line.append(min(line[j] + 1, next_line[-1] + 1, line[j-1] + (a != b)))
        line = next_line
    return line[-1]


def score(model_dir, samples):
    from faster_whisper import WhisperModel

    model = WhisperModel(str(model_dir), device="cuda", device_index=0, compute_type="float16",
                         cpu_threads=1, num_workers=1, local_files_only=True)
    total = mistakes = 0
    try:
        for sample in samples:
            # Match the unprompted resident decoder (including its Spanish number policy).
            spanish = sample["lang"] == "es"
            parts, _ = model.transcribe(
                sample["wav"], language=sample["lang"], beam_size=2 if spanish else 5,
                repetition_penalty=1.043 if spanish else 1., no_repeat_ngram_size=64,
                condition_on_previous_text=False, vad_filter=True, vad_parameters={"min_silence_duration_ms":500})
            truth = words(sample["text"])
            mistakes += edits(truth, words(" ".join(part.text for part in parts)))
            total += len(truth)
    finally:
        model.model.unload_model()
    return mistakes / total


def fit_decoder(job, path, train, torch):
    import soundfile
    import torchaudio
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    base = job["whisper"]
    processor = WhisperProcessor.from_pretrained(base, local_files_only=True)
    model = WhisperForConditionalGeneration.from_pretrained(
        base, local_files_only=True, use_safetensors=True, dtype=torch.float16,
    ).to("cuda").requires_grad_(False)
    model.config.use_cache = False
    model.eval()
    # Update only the final decoder's attention projections. Keep the acoustic encoder frozen.
    layer = model.model.decoder.layers[-1]
    params = []
    for attention in (layer.self_attn, layer.encoder_attn):
        for projection in (attention.q_proj, attention.v_proj):
            params.extend(projection.float().requires_grad_(True).parameters())
    optimizer = torch.optim.AdamW(params, lr=1e-5)
    tokenizer = processor.tokenizer
    random.Random(12).shuffle(train)
    steps = 0
    for sample in train:
        values, rate = soundfile.read(sample["wav"], dtype="float32")
        audio = torchaudio.functional.resample(torch.from_numpy(values).to("cuda"), rate, 16000)
        features = processor.feature_extractor(audio.cpu().numpy(), sampling_rate=16000,
                                               return_tensors="pt", device="cuda").input_features
        tokenizer.set_prefix_tokens(language=sample["lang"], task="transcribe", predict_timestamps=False)
        labels = tokenizer(sample["text"], return_tensors="pt").input_ids[:, 1:].to("cuda")
        if labels.size(1) > model.config.max_target_positions:
            raise ValueError("transcript")
        # Disable the weight cache so trainable projections are recast on every step.
        with torch.autocast("cuda", dtype=torch.float16, cache_enabled=False):
            loss = model(input_features=features.to("cuda", dtype=torch.float16), labels=labels).loss
        if not loss.isfinite().item():
            raise ValueError("loss")
        (loss / 4).backward()
        steps += 1
        if steps % 4 == 0 or steps == len(train):
            torch.nn.utils.clip_grad_norm_(params, 1., error_if_nonfinite=True)
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
    model.config.use_cache = True
    model.half().save_pretrained(path, safe_serialization=True)
    for filename in ("tokenizer.json", "preprocessor_config.json", "tokenizer_config.json",
                     "special_tokens_map.json", "merges.txt", "vocab.json", "added_tokens.json",
                     "normalizer.json"):
        shutil.copyfile(Path(base) / filename, path / filename)


def dictation(job, folder, train, test, torch):
    import ctranslate2

    before = score(job["baseline"], test)
    if job.get("previous"):
        before = min(before, score(job["previous"], test))
    if before == 0:
        return before, before
    fitted = folder / "fitted"
    fit_decoder(job, fitted, train, torch)
    gc.collect()
    torch.cuda.empty_cache()
    candidate = folder / "model"
    converter = ctranslate2.converters.TransformersConverter(
        str(fitted), copy_files=["tokenizer.json", "preprocessor_config.json"], load_as_float16=True)
    converter.convert(str(candidate), quantization="float16")
    return before, score(candidate, test)


def voice(job, folder, train, test, torch):
    from qwen_tts import Qwen3TTSModel

    model = Qwen3TTSModel.from_pretrained(job["qwen"], device_map="cuda:0", dtype=torch.bfloat16,
                                          attn_implementation="sdpa", local_files_only=True)

    def speaker(path):
        prompt = model.create_voice_clone_prompt(ref_audio=str(path), ref_text="", x_vector_only_mode=True)
        return prompt[0].ref_spk_embedding.detach().flatten().float().clone()

    source = speaker(job["reference"])
    fit = torch.stack([speaker(s["wav"]) for s in train])
    held = torch.stack([speaker(s["wav"]) for s in test])
    # Fit a regularized speaker vector on the unit sphere. Keep the authorized ICL audio for prosody.
    unit = torch.nn.functional.normalize
    anchor = unit(source, dim=0)
    target = unit(fit, dim=1)
    vector = torch.nn.Parameter(anchor.clone())
    optimizer = torch.optim.Adam([vector], lr=.001)
    for _ in range(80):
        optimizer.zero_grad()
        direction = unit(vector, dim=0)
        loss = (1 - target @ direction).mean() + .6 * (1 - anchor @ direction)
        loss.backward()
        optimizer.step()
    vector = unit(vector.detach(), dim=0) * source.norm()

    def distance(x):
        return float((1 - unit(held, dim=1) @ unit(x, dim=0)).mean().item())

    before = distance(source)
    if job.get("previous"):
        previous = json.loads(Path(job["previous"]).read_text(encoding="utf-8"))
        before = min(before, distance(source.new_tensor(previous["vector"])))
    result = {"profile": job["profile"], "vector": vector.tolist()}
    (folder / "speaker.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    return before, distance(vector)


def main(folder):
    restrict()
    threading.Thread(target=watchdog, args=(folder / "alive",), daemon=True).start()
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    uuid = job["uuid"]
    if not re.fullmatch(r"GPU-[0-9a-f-]{36}", uuid) or os.getenv("CUDA_VISIBLE_DEVICES") != uuid:
        raise RuntimeError("mask")
    import torch

    if os.name == "nt":
        dlls = Path(torch.__file__).parent / "lib"
        os.environ["PATH"] = str(dlls) + os.pathsep + os.environ.get("PATH", "")
        dll_handle = os.add_dll_directory(str(dlls))
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    if torch.cuda.device_count() != 1 or "RTX 5060 Ti" not in torch.cuda.get_device_name(0):
        raise RuntimeError("device")
    props = torch.cuda.get_device_properties(0)
    if str(props.uuid).lower().removeprefix("gpu-") != uuid[4:].lower():
        raise RuntimeError("uuid")
    torch.cuda.set_per_process_memory_fraction(.72, 0)
    torch.manual_seed(12)
    train, test = [], []
    for item in job["samples"]:
        if hashlib.sha256(Path(item["wav"]).read_bytes()).hexdigest() != item["sha"]:
            raise ValueError("changed")
        (test if item["holdout"] else train).append(item)
    if len(train) < 10 or len(test) < 5:
        raise ValueError("holdout")
    run = {"asr": dictation, "voice": voice}[job["kind"]]
    before, after = run(job, folder, train, test, torch)
    if not all(math.isfinite(x) for x in (before, after)):
        raise ValueError("score")
    (folder / "result.json").write_text(json.dumps({"before": before, "after": after}), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
