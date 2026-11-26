# Resident text to speech

The resident worker serves a FIFO queue, WAV cache and buffered PCM stream. It supports VoxCPM2 with local model weights and an explicitly configured voice reference. The CPU-only tone or silence double simulates synthesis time for automated tests. TTS starts disabled.

## Configure the worker

| Environment variable | Default | Effect |
|---|---|---|
| `CYRANO_TTS_ENGINE` | `off` | Use `voxcpm2` for local speech synthesis or `tone-double` for synthetic audio checks |
| `CYRANO_TTS_PREWARM` | `0` | Set `1` to load the engine on startup. Otherwise the first cache miss loads it |
| `CYRANO_TTS_PRELOAD` | `0` | Set `1` to prepare “Vale.”, “Un momento.”, “Okay.” and “One moment.” on startup in the default voice at speed 1 |
| `CYRANO_TTS_CACHE_DIR` | `<data>/voice-cache` | Directory for reusable mono PCM16 WAV files |
| `CYRANO_TTS_QUEUE_LIMIT` | `8` | Maximum waiting jobs. The active job is separate |
| `CYRANO_TTS_DRAIN_ON_CLOSE` | `0` | Set `1` to finish accepted work on shutdown. The default cancels queued jobs and signals the active engine to stop |
| `CYRANO_TTS_DOUBLE_RTF` | `0` | Simulated generation seconds per audio second |
| `CYRANO_TTS_DOUBLE_DELAY_S` | `0` | Fixed delay added to load and each synthesis |
| `CYRANO_TTS_DOUBLE_SILENCE` | `0` | Set `1` to generate silence |

Load, synthesis and release run on the same worker thread. The service applies its shutdown policy before the web server waits for active streams. After a second stop signal it cancels the queue. A load failure stays visible until the service restarts. Cache hits can succeed without loading the engine, including after a restart. The key includes text normalized to NFC with runs of whitespace collapsed, voice, locale, speed, engine revision and sample rate. Case and punctuation are preserved. Both complete utterances and their constituent chunks are cached. The cache persists independently of the recent in-memory job list. Clear the cache with the service stopped when its files are no longer needed.

## Configure local speech synthesis

VoxCPM2 needs a compatible installation of the voice runtime, PyTorch and CUDA. Start the process with `CUDA_VISIBLE_DEVICES=2` and `CYRANO_TTS_ENGINE=voxcpm2`. The adapter requires a GPU 2 lease from the family service before loading the model. The VoxCPM2 worker sees GPU 2 as CUDA ordinal 0. Run recognition that needs GPU 1 in its own process when using these CUDA settings.

| Environment variable | Default | Effect |
|---|---|---|
| `CYRANO_TTS_VOX_MODEL_DIR` | required | Absolute path to the local VoxCPM2 snapshot |
| `CYRANO_TTS_VOX_REFERENCE_WAV` | required | WAV of the configured voice |
| `CYRANO_TTS_VOX_REFERENCE_TEXT` | required | Exact transcript of the reference WAV |
| `CYRANO_TTS_VOX_STEPS` | `6` | Diffusion inference steps, from 1 to 32 |
| `CYRANO_TTS_VOX_VRAM_MB` | `8192` | GPU 2 lease size in MiB |
| `CYRANO_TTS_VOX_COMPILE` | `0` | Set `1` to request compilation with a compatible Triton installation |

The reference is encoded once per load and reused by every utterance. The compiled engine releases its graph cache and unused GPU memory on the resident thread before returning its reservation. The adapter serves a single reference voice under `default` and emits mono PCM at 48 kHz. The model infers spoken language from text. The speed setting resamples the PCM and also changes pitch. Cache keys incorporate the model snapshot, reference, transcript and inference settings. A changed voice or inference profile uses separate WAVs. [Engine sources](https://github.com/OpenBMB/VoxCPM)

## Versioned API

Requests and replies use `cyrano.voice/v0`. `voice_speak` shares the family TTS fields `text`, `voice`, `lang`, `speed` and optional `engine`. `text` has a 20,000-character limit, `voice` defaults to `default`, `lang` defaults to Spanish (Spain) and accepts `es`, `es-ES`, `en`, `en-GB` and `en-US`. `speed` ranges from 0.5 to 2.0 with 1.0 as the default.

| Agent tool | HTTP | Use |
|---|---|---|
| `voice_speak` | `POST /api/voice/speak` | Queue an utterance. Set `wait: true` to wait up to 55 seconds for the finished WAV |
| `voice_status` | `GET /api/voice/status?job_id=…` | Read engine health and, optionally, the status of a job |
| `voice_cancel` | `DELETE /api/voice/jobs/{job_id}` | Cancel a queued job with the returned `undo_token`. The HTTP route uses the same token as its job ID |
|  | `GET /api/voice/jobs/{job_id}/stream` | Read buffered PCM as line-delimited JSON |
|  | `GET /api/voice/jobs/{job_id}/audio` | Read the completed WAV |

For example, send `{"version":"cyrano.voice/v0","text":"Vale. Un momento.","lang":"es-ES"}` to `voice_speak`. Use the returned `stream_url` for playback during synthesis, or poll `status_url` for the final WAV. `wait: true` still returns a job receipt if the wait expires. Completed replies contain the family file fields `ok`, `path`, `bytes`, `engine_id` and `via`, plus `audio_url`. The URLs are relative to the service. The path points to its local cache and can be shared by several jobs. Read it or copy the audio for long-term use.

Jobs report `queued`, `running`, `succeeded`, `error` or `cancelled`, with queue wait, time to streaming readiness, synthesis time, total elapsed time, audio duration, measured RTF and estimated server underruns. Playback diagnostics include the estimated startup target (`buffer_target_ms`), the RTF used for that estimate (`buffer_rtf`) and the audio actually available at startup (`start_buffer_ms`). The undo token is present while the job is queued. Cancelling a job that has started returns HTTP 409. Engine health reports `disabled`, `cold`, `loading`, `ready`, `busy`, `error`, `stopping` or `closed`, along with load time, queue length and limit. A full queue returns HTTP 429 (`voice_queue_full`). A disabled engine returns HTTP 503 (`voice_disabled`). A failed load produces `voice_load_failed` in job status or as an error from a waiting call. A voice ID outside the configured engine's voices produces `voice_unknown`. Errors and warnings include English and Spanish messages. The standard family agent bridge exposes the same tools over MCP.

## Streaming and playback

The worker splits text at sentence and clause boundaries and at word boundaries when a clause is long. RTF is synthesis time divided by produced audio duration. Above 1, health reports degraded performance, the worker uses shorter chunks and the startup buffer grows to cover the projected production deficit plus the time to receive a complete chunk. It can buffer the full utterance on short requests. Unexpected changes in generation speed, audio duration or transport can cause an underrun. The job reports a server-side estimate separately from the browser's playback observation.

The stream emits one JSON object per line in this order.

1. `start` identifies the job, declares signed little-endian mono PCM16 and provides `sample_rate`, `buffer_frames` and `buffer_ms`.
2. Each `audio` line carries `offset_frames`, `frames` and `data_base64`. Accumulate at least `buffer_frames` before starting playback and schedule subsequent audio sample-contiguously.
3. `end` returns the final job status. A failure before any audio has only an `end` line.

The module `/cyrano-voice.js` implements this playback schedule. Pass an AudioContext activated through a user interaction. A caller can supply an AbortSignal to stop its local playback and an `onUnderrun` callback for gaps observed by the audio clock. Use `voice_cancel` to undo a job that still has a pending synthesis request.

```js
import { playVoiceStream } from "/cyrano-voice.js";

const reply = await fetch("/api/voice/speak", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ text: "Vale. Un momento.", lang: "es-ES" }),
});
if (reply.ok) {
  const job = await reply.json();
  await playVoiceStream(job.stream_url, { context: audioContext });
}
```
