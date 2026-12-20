# Resident text to speech

The service owns the FIFO queue, WAV cache and buffered PCM stream. Qwen3-TTS 0.6B is the default with local weights and a configured reference voice. VoxCPM2 is selectable in configuration. Both synthesize in an owned child reached through private pipes. Each engine and PCM format has its own cache namespace. The CPU-only tone or silence double simulates synthesis time for automated tests.

## Configure the worker

| Environment variable | Default | Effect |
|---|---|---|
| `BOLTAGON_TTS_ENGINE` | `qwen3-tts` | Set `kokoro` for stock voices on CPU, `voxcpm2` for another GPU engine, `off` to disable synthesis, or `tone-double` for synthetic audio checks |
| `BOLTAGON_KOKORO_DIR` | `<data>/models/kokoro` | Absolute directory containing the local ONNX model and voice bank |
| `BOLTAGON_TTS_PREWARM` | `1` for `qwen3-tts`, `0` for other engines | Set `1` to load on startup and synthesize a short warm-up utterance on Qwen3-TTS or VoxCPM2. With `0`, the first cache miss loads the engine |
| `BOLTAGON_TTS_PRELOAD` | `0` | Set `1` to prepare “Vale.”, “Un momento.”, “Okay.” and “One moment.” on startup in the default voice at speed 1 |
| `BOLTAGON_TTS_CACHE_DIR` | `<data>/voice-cache` | Directory for reusable mono PCM16 WAV files |
| `BOLTAGON_TTS_PYTHON` | Service interpreter | Absolute path to the voice interpreter. Use a separate environment with the voice runtime in production |
| `BOLTAGON_TTS_EXPECTED_GPU_UUID` | unset | Optional physical GPU UUID to check before loading voice weights |
| `BOLTAGON_TTS_WORKER_LOAD_TIMEOUT_S` | `240` | Seconds allowed for the child to start and load weights |
| `BOLTAGON_TTS_WORKER_CALL_TIMEOUT_S` | `120` | Seconds allowed for each engine inference call, including the warm-up utterance |
| `BOLTAGON_TTS_QUEUE_LIMIT` | `8` | Maximum waiting jobs. The active job is separate |
| `BOLTAGON_TTS_DRAIN_ON_CLOSE` | `0` | Set `1` to finish accepted work on shutdown. The default cancels queued jobs and signals the active engine to stop |
| `BOLTAGON_TTS_DOUBLE_RTF` | `0` | Simulated generation seconds per audio second |
| `BOLTAGON_TTS_DOUBLE_DELAY_S` | `0` | Fixed delay added to load and each synthesis |
| `BOLTAGON_TTS_DOUBLE_SILENCE` | `0` | Set `1` to generate silence |

Load, synthesis and normal release run on the same worker thread. The service applies its shutdown policy before the web server waits for active streams. A second stop signal cancels the queue. Cache hits can succeed without loading the engine, including after a restart when startup preparation is disabled.

The product entry point resolves the Hub address at launch and passes a shared client to the service's voice and transcription workers. The service acquires, renews and releases voice admission and sends the matching lease ID, physical GPU and budget to its owned child. The child receives a one-device CUDA mask and uses ordinal 0. The service keeps its transcription interpreter. Torch loads only in the voice child. In Windows the child joins a job object before loading the model, and closing the service's last job handle terminates its workers. On normal release the service first requests child shutdown and gives it a bounded interval to exit. If the Hub reports the reservation is gone, the owner stops the child and voice health stops reporting it as loaded. The next uncached synthesis requests a fresh reservation. If a network failure interrupts a queued reservation, the owner attempts to release the known request ID.

Si el Hub confirma que la reserva ha desaparecido, el supervisor detiene el hijo y el estado de voz deja de indicarlo como cargado. La siguiente síntesis sin caché pide otra reserva. Si un fallo de red interrumpe la espera en cola, el supervisor intenta liberar el identificador de solicitud que ya conoce.

`create_app()` and `ResidentVoice.from_env()` accept `hub_client` explicitly. With a GPU voice configured and no client supplied, health reports `no_hub` and synthesis returns HTTP 503. This mode skips warm-up and phrase preload, and opens no child, socket or GPU reservation. The CPU-only tone double remains available in-process.

All utterances go through [speech preparation](SPEECH-NORMALIZATION.md) in the selected locale before splitting text or looking it up in the cache. The same rules apply to warm-up and preload phrases. Cache keys include the prepared utterance with NFC and collapsed whitespace, `SYNTHESIS_PROFILE`, voice, locale, speed, engine, duration guard and quality revisions, sample rate and the conversation seed when supplied. Checked utterances and chunks can be reused from disk. Use `speech_normalize` to preview the spoken text and its pause marks. Pass an optional `person_id` to apply its [pronunciation dictionary](SPEECH-NORMALIZATION.md#diccionarios-por-persona--personal-dictionaries). Invalid markup returns `invalid_speech_markup` and an invalid pronunciation dictionary returns `voice_normalization_failed` before inference.

## Synthesis quality / Calidad de síntesis

Qwen and VoxCPM2 send PCM16 packets as they produce them. The first voiced packet sets the gain towards −20 dBFS RMS, with at most +18 dB of gain and a −1 dBFS peak limit on every packet. The stream and its WAV use the same samples unless the duration guard replaces a bounded live prefix in the WAV.

After publishing the audio, the service checks the phrases and their joins for clipping, continuous silence over 1.2 seconds and abrupt sustained level changes. The local recognizer transcribes each candidate for reuse without the expected text as a hint. The comparison accepts equivalent numeric notation and ignores punctuation. A mismatch, unavailable transcription or acoustic problem appears in `quality_warnings` on the completed job and on regular stream ends. After a marked live cut, read the completed job for warnings on the saved WAV. Audio with a warning remains available in the job WAV. The affected phrase or combined WAV is skipped for reuse.

A take with no usable PCM16 gets one automatic retry. If both takes have no usable PCM16, the job reports `voice_quality_failed` with its cause. If a packet is malformed after usable packets have already played, the job keeps those packets and reports the warning. The conversation ID fixes the first seed and the retry uses a different, reproducible seed.

An explicit pause contributes PCM silence to both output paths, independent of speed. The join check reads the synthesized speech on either side of the marker.

Qwen y VoxCPM2 envían los bloques PCM16 a medida que los generan. El primer bloque con voz fija la ganancia para aproximarse a −20 dBFS de RMS, con un máximo de +18 dB de ganancia y un límite de pico de −1 dBFS en cada bloque. El flujo y su WAV usan las mismas muestras salvo cuando la guarda de duración sustituye en el WAV el fragmento recortado en directo.

Tras publicar el audio, el servicio comprueba la saturación, los silencios seguidos de más de 1,2 segundos y los saltos bruscos de nivel sostenido en las frases y sus uniones. El reconocedor local transcribe las frases candidatas a reutilización sin usar el texto esperado como pista. La comparación acepta notaciones numéricas equivalentes e ignora la puntuación. Una discrepancia, una transcripción no disponible o un problema acústico se indica en `quality_warnings` en el trabajo terminado y en los finales de flujo sin corte. Tras un corte marcado, consulta el trabajo terminado para ver los avisos del WAV guardado. El audio con aviso sigue disponible en el WAV del trabajo. La frase o el WAV combinado afectados se omiten de la caché reutilizable.

Una toma sin PCM16 utilizable se repite una vez. Si las dos tomas carecen de PCM16 utilizable, el trabajo devuelve `voice_quality_failed` con su causa. Si llega un bloque inválido después de haberse reproducido audio válido, el trabajo conserva ese audio e indica el aviso. El identificador de conversación fija la primera semilla y el reintento usa otra semilla reproducible.

Una pausa explícita añade silencio PCM al flujo y al WAV con la duración indicada, con independencia de la velocidad. La comprobación de la unión examina la voz sintetizada a ambos lados de la marca.

## Kokoro on CPU / Kokoro en CPU

Install `python -m pip install ".[kokoro]"` in the service environment. Put
[`kokoro-v1.0.int8.onnx` and `voices-v1.0.bin`](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0)
in `<data>/models/kokoro` and set `BOLTAGON_TTS_ENGINE=kokoro` before starting the service.
Synthesis runs locally on CPU at 24 kHz. The first uncached phrase loads the model.
Cancellation takes effect between phrases or as soon as the current inference returns.
Personal voice profiles require the default engine.

Para usar las voces de serie en CPU, instala el extra `.[kokoro]` en el entorno del servicio,
guarda los dos archivos anteriores en `<data>/models/kokoro` e inicia con `BOLTAGON_TTS_ENGINE=kokoro`.
En **Probar → Pronunciación por persona**, escribe una frase y pulsa **Generar muestra**.
El modelo se carga al solicitar la primera frase sin caché. Los perfiles personales utilizan el motor predeterminado.

| `lang` | `voice=default` | Other voices / Otras voces |
|---|---|---|
| `es-ES` | `ef_dora` | `em_alex`, `em_santa` |
| `en-US` | `af_heart` | `am_michael` |
| `en-GB` | `bf_emma` | `bm_george` |

Use the same arguments with `voice_speak` or `POST /api/voice/speak`.

```json
{"text":"La biblioteca abre a las diez.","lang":"es-ES","voice":"em_alex","wait":true}
```

## Configure Qwen3-TTS 0.6B

Provision the local Base snapshot, its speech tokenizer and a compatible `faster-qwen3-tts` PyTorch/CUDA runtime for the default engine. At startup the worker loads the model and runs one short Spanish utterance to prepare the reference and capture CUDA graphs. Health reports `loading` while that utterance runs. The warm-up runs even if its text already has a cached WAV.

| Environment variable | Default | Effect |
|---|---|---|
| `BOLTAGON_TTS_QWEN_MODEL_DIR` | required | Absolute path to the local 0.6B Base snapshot with its speech tokenizer |
| `BOLTAGON_TTS_QWEN_REFERENCE_WAV` | required | WAV of the configured voice |
| `BOLTAGON_TTS_QWEN_REFERENCE_TEXT` | required | Exact transcript of the reference WAV |
| `BOLTAGON_TTS_QWEN_GPU` | `2` | Physical GPU index, 1 or 2, when using a numeric CUDA mask |
| `BOLTAGON_TTS_CUDA_DEVICE_UUID` | unset | Full `GPU-…` UUID mask for the Qwen child, independent of the service's CUDA mask |
| `BOLTAGON_TTS_QWEN_VRAM_MB` | `4096` | GPU reservation in MiB |

The service reserves the configured GPU before creating the voice child. To share GPU 1 with recognition, set `BOLTAGON_TTS_QWEN_GPU=1` and preserve CUDA ordinal 1 in the service for the recognizer, for example with the native `0,1` mapping. The voice child gets its own singleton mask for GPU 1 and uses ordinal 0. The combined admission budget is 10,240 MiB, with 4,096 MiB for Qwen and 6,144 MiB for Whisper large-v3-turbo. The adapter emits PCM at 24 kHz and maps the contract's Spanish and English locales to the corresponding model languages. It serves the configured reference under `default`. The weights are Apache-2.0 and the Faster runtime is MIT. [Model snapshot](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) · [Runtime](https://github.com/andimarafioti/faster-qwen3-tts)

For UUID-based selection, set a single full NVIDIA GPU UUID in `BOLTAGON_TTS_CUDA_DEVICE_UUID` or, for a voice-only service, in `CUDA_VISIBLE_DEVICES`. Set `BOLTAGON_TTS_EXPECTED_GPU_UUID` to the same UUID, with or without the `GPU-` prefix. The owner looks up the selected UUID for the Hub's integer lease API. The child receives the UUID mask, verifies the device identity and loads on CUDA ordinal 0. The voice-specific setting preserves the service's CUDA mapping for transcription. A missing or mismatched expected UUID or a failed inventory lookup reports `voice_config_invalid` in voice status. Dictation and transcription still start.

Para elegir por UUID, configura un UUID completo de NVIDIA en `BOLTAGON_TTS_CUDA_DEVICE_UUID` o, si el servicio solo sintetiza voz, en `CUDA_VISIBLE_DEVICES`. Indica el mismo UUID en `BOLTAGON_TTS_EXPECTED_GPU_UUID`, con o sin el prefijo `GPU-`. El supervisor consulta ese UUID para solicitar la reserva al Hub. El hijo recibe la máscara por UUID, verifica la identidad del dispositivo y carga en el ordinal 0 de CUDA. La variable específica de voz conserva la asignación de CUDA del servicio para la transcripción. Si falta el UUID esperado, no coincide o falla su consulta en el inventario, el estado de voz informa de `voice_config_invalid`. El dictado y la transcripción siguen arrancando.

## Configure VoxCPM2

VoxCPM2 needs a compatible installation of the voice runtime, PyTorch and CUDA in the configured voice interpreter. Set `BOLTAGON_TTS_ENGINE=voxcpm2` and ensure GPU 2 is allowed by the service's CUDA mask. The service acquires a GPU 2 lease before creating the child. The VoxCPM2 child sees GPU 2 as CUDA ordinal 0. On Windows, a Triton installation outside the runtime's site-packages may need explicit `CC` and `CUDA_PATH` pointing to the wheel's TinyCC and CUDA toolchain. `TORCHINDUCTOR_COMPILE_THREADS=1` keeps compilation on one worker.

| Environment variable | Default | Effect |
|---|---|---|
| `BOLTAGON_TTS_VOX_MODEL_DIR` | required | Absolute path to the local VoxCPM2 snapshot |
| `BOLTAGON_TTS_VOX_REFERENCE_WAV` | required | WAV of the configured voice |
| `BOLTAGON_TTS_VOX_REFERENCE_TEXT` | required | Exact transcript of the reference WAV |
| `BOLTAGON_TTS_VOX_STEPS` | `6` | Diffusion inference steps, from 1 to 32 |
| `BOLTAGON_TTS_VOX_VRAM_MB` | `8192` | GPU 2 lease size in MiB |
| `BOLTAGON_TTS_VOX_COMPILE` | `0` | Set `1` to request compilation with a compatible Triton installation |

The reference is encoded once per load and reused by every utterance. Set `BOLTAGON_TTS_PREWARM=1` to run a short utterance at startup so the first user request avoids the initial inference work. The warm-up audio and its RTF are discarded. The compiled engine releases its graph cache and unused GPU memory on the resident thread before returning its reservation. The adapter serves a single reference voice under `default` and emits mono PCM at 48 kHz. The model infers spoken language from text. The speed setting resamples the PCM and also changes pitch. Cache keys incorporate the model snapshot, reference, transcript and inference settings. A changed voice or inference profile uses separate WAVs. [Engine sources](https://github.com/OpenBMB/VoxCPM)

## Phrase direction and demonstration voices / Estilo por frase y voces de demostración

Send an optional `style` field on `voice_speak` or `POST /api/voice/speak`. It describes how to say the text, for example `"calm and unhurried"`. Send a separate request for each phrase that needs a different direction. Only the spoken text runs through pronunciation and number normalization. The instruction has its own cache key.

VoxCPM2 puts the instruction in parentheses at the very start of the model input and uses the configured reference without audio continuation. It retains its existing reference and continuation mode for requests without a style. The installed Qwen clone wrapper exposes a separate `instruct` argument in ICL mode even though the upstream architecture table does not advertise instruction control for the Base checkpoints. The officially supported instruction variants are 1.7B CustomVoice for its preset speakers and 1.7B VoiceDesign for description-driven creation. The 0.6B CustomVoice variant has presets without instruction control. Boltagon's Qwen adapter uses Base cloning, and returns `voice_style_unavailable` if a runtime without `instruct` receives a direction. The effectiveness of an instruction depends on the model and take.

For a demonstration, use `demo_description` with VoxCPM2 and at most 300 characters of spoken text. This is one synthesis without reference or continuation conditioning. It returns a job marked `demo: true` and uses the usual audio and cancel links. A demonstration cannot select or create a voice profile, pin a conversation, or use a personal dictionary. Use plain instructions and descriptions without parentheses. The demonstration accepts no explicit pause markup. Qwen Base returns `voice_demo_unavailable` for voice design.

En `voice_speak` o `POST /api/voice/speak` puedes indicar el estilo por frase con `style`. Envía una llamada por cada frase que necesite un estilo distinto. El normalizador trabaja sobre lo que se va a decir. VoxCPM2 pasa la indicación al principio entre paréntesis y utiliza la referencia sin continuación de audio. El adaptador de clonación Qwen pasa la indicación por `instruct` si el runtime lo admite. La respuesta del modelo a la indicación puede variar.

Para escuchar una voz de demostración desde una descripción, envía `demo_description` con VoxCPM2 y un texto de hasta 300 caracteres. Se sintetiza una sola muestra sin condicionar su voz con una referencia. La solicitud queda marcada como `demo: true` y conserva los enlaces de audio y cancelación. Usa texto sin marcas explícitas de pausa e indica la descripción sin paréntesis. Los perfiles, las conversaciones y el diccionario personal quedan fuera de este modo.

[Modelo y modos de VoxCPM2](https://huggingface.co/openbmb/VoxCPM2#quick-start) · [Variantes de Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS#released-models-description-and-download) · [Argumento instruct en el runtime](https://github.com/andimarafioti/faster-qwen3-tts#base-model-instruct)

## Versioned API

Requests and replies use `cyrano.voice/v0`. `voice_speak` shares the family TTS fields `text`, `voice`, `lang`, `speed` and optional `engine`. `text` has a 20,000-character limit, `voice` defaults to `default`, `lang` defaults to Spanish (Spain) and accepts `es`, `es-ES`, `en`, `en-GB` and `en-US`. `speed` ranges from 0.5 to 2.0 with 1.0 as the default. Both local adapters use the configured reference as `default`. Qwen also accepts the per-app grants documented in [Voice profiles](VOICE-PROFILES.md). The child drops the request and its profile settings before waiting for another turn. The model prompt cache follows the rules in the profile documentation. Send `conversation_id` on every turn to pin the voice from the first accepted request. The optional `engine` field asserts the active engine. Model or reference changes take effect on restart.

| Agent tool | HTTP | Use |
|---|---|---|
| `voice_speak` | `POST /api/voice/speak` | Queue an utterance. Set `wait: true` to wait up to 55 seconds for the finished WAV |
| `voice_status` | `GET /api/voice/status?job_id=…` | Read engine health and, optionally, the status of a job |
| `voice_cancel` | `DELETE /api/voice/jobs/{job_id}` | Cancel a queued or running job with the returned `undo_token`. The HTTP route uses the same token as its job ID |
| `voice_power` | `POST /api/voice/power` | Send `{"paused":true}` to cancel pending voice work and release the child. Use `{"paused":false}` to resume |
|  | `GET /api/voice/jobs/{job_id}/stream` | Read buffered PCM as line-delimited JSON |
|  | `GET /api/voice/jobs/{job_id}/audio` | Read the completed WAV |

For example, send `{"version":"cyrano.voice/v0","text":"Vale. Un momento.","lang":"es-ES"}` to `voice_speak`. Use the returned `stream_url` for playback during synthesis, or poll `status_url` for the final WAV. `wait: true` still returns a job receipt if the wait expires. Completed default replies contain the family file fields `ok`, `path`, `bytes`, `engine_id` and `via`, plus `audio_url`. The URLs are relative to the service. The path points to its local cache and can be shared by several jobs. Read it or copy the audio for long-term use.

Jobs report `queued`, `running`, `succeeded`, `error` or `cancelled`, with queue wait, time to streaming readiness, synthesis time, total elapsed time, audio duration, measured RTF and estimated server underruns. Playback diagnostics include the estimated startup target (`buffer_target_ms`), the RTF used for that estimate (`buffer_rtf`) and the audio actually available at startup (`start_buffer_ms`). The undo token is available while a job is queued or running. Running jobs report `cancelling: true` while the engine finishes its current inference block and discards the rest. The child keeps its model loaded for the next job. If a running inference does not acknowledge cancellation within two seconds, the service closes that child and starts warming its replacement in the background. A model already loading can finish for the next job. Cancelling a finished job returns HTTP 409.

Engine health includes `paused`, load time, queue length and limit. The child status adds its PID, physical GPU, last exit code and the most recent working set and CUDA allocator samples. The CUDA samples cover the allocator inside that process. They differ from device-wide VRAM usage. A full queue returns HTTP 429 (`voice_queue_full`). Invalid TTS settings, a reservation denial or a child failure affect voice independently of dictation and transcription. A failed or timed-out child request returns `voice_worker_unavailable`. The next cache miss can start a fresh child. Errors and warnings include English and Spanish messages.

The `stt` object in the same health response reports why resident transcription is unavailable. `gpu_busy` means the Hub queued the GPU reservation with verified inventory. `gpu_memory_pressure` means CUDA reported a memory allocation failure. Those reasons include English and Spain Spanish messages. A timeout from a loaded recognizer reports `degraded` and keeps its request timeout reason. The next successful resident decode restores `ready`. The health read uses observed outcomes and does not query the GPU.

El apartado `stt` de la misma respuesta de salud indica por qué la transcripción residente no está disponible. `gpu_busy` indica que el Hub dejó la reserva en cola con el inventario verificado. `gpu_memory_pressure` indica que CUDA informó de un fallo al asignar memoria. Un timeout del residente cargado muestra `degraded` y conserva el motivo del timeout. La siguiente transcripción residente correcta recupera `ready`. La consulta de salud usa resultados observados y no consulta la GPU.

Choose **Release voice VRAM** in Probar to pause just voice while playing. It cancels active and queued voice jobs and waits for the child to exit. Voice stays paused until **Resume voice** or the matching `voice_power` call. Resume follows the configured warm or lazy startup policy. The API returns an `undo` argument when its pause state changes. Dictation, transcription, completed audio and the phrase cache remain available.

## Lip sync

Install `.[lip-sync]` in the service environment to enable local Spanish and English phonemization. The Kokoro extra also includes the two dependencies. Check `lip_sync` on `voice_status` or `GET /api/voice/status`. In **Try it**, select **Include lip sync** in the pronunciation sample, then generate a sample. Play the audio to follow the highlighted shape or select a shape to seek.

Send `{"text":"Mamá. [[pause:350ms]] Foto.","lang":"es-ES","lip_sync":true}` with `voice_speak` or `POST /api/voice/speak`. This buffers each clause before streaming it. Normal requests keep packet-level playback. The worker converts prepared text to IPA locally using eSpeak NG. It estimates relative phone lengths from vowel stress and length, fits them to the audible portions of the actual PCM and adjusts nearby word boundaries at pauses. The timing resolution is 10 ms within a clause. Cue boundaries are estimates and can shift in quiet speech. Recent cached jobs reuse their cues. Older WAVs are aligned again from their audio.

Each `audio` event contains `visemes`, for example `[{"frame":720,"shape":"MBP"}]`. Frames are absolute, increasing mono sample offsets from the first stream sample. Divide by the `start` event's `sample_rate` for seconds. A change belongs to the half-open interval from `offset_frames` to `offset_frames + frames`. Hold the last shape across empty arrays and return to rest at the end. Completed jobs include `sample_rate` and the full `visemes` list unless the duration guard cut the stream. On `lip_sync_error: "alignment_unavailable"`, keep playing audio without relying on cues.

| Shape | Mouth gesture |
| --- | --- |
| `rest` | Silence |
| `MBP`, `FV` | Lips together, lower lip against upper teeth |
| `A`, `E`, `I`, `O`, `U` | Open, mid front, spread, rounded, pursed |
| `L`, `S` | Liquid consonants, sibilants |
| `T`, `K` | Dental and alveolar consonants, velar and glottal consonants |

En **Probar**, marca **Sincronizar los labios** y pulsa **Generar muestra**. Durante la reproducción se resalta el gesto estimado. Pulsa cualquier marca para volver a escucharla. La opción `lip_sync` espera a tener el audio de cada frase y calcula las marcas a la velocidad de la voz generada.

## Streaming and playback

The worker splits text at sentence and clause boundaries and at word boundaries when a clause is long. RTF is synthesis time divided by produced audio duration. Above 1, health reports degraded performance and the worker uses shorter clauses. It still forwards each available block. The job estimates the gaps a player would see if it played as soon as the first PCM was available. A buffered player can avoid those gaps.

At normal speed, Qwen sends native PCM through the pipe as it is produced, in packets of up to 160 ms. Other playback speeds retain whole-clause resampling to keep adjacent blocks aligned. The service opens the stream with the first available packet and forwards later packets without a playback threshold. The complete WAV becomes available after successful synthesis.

The child counts native audio per synthesized clause before applying playback speed. The budget is 0.085 seconds per prepared character plus 2 seconds, with a floor of 6 seconds and a ceiling of 45 seconds. Authored pauses are inserted separately. When a clause exceeds the budget, the live stream ends immediately after its bounded prefix with `state: "succeeded"`, `truncated: true` and `reason: "duration_guard"`.

El hijo cuenta el audio nativo de cada fragmento antes de aplicar la velocidad de reproducción. El límite es de 0,085 segundos por carácter preparado más 2 segundos, con un mínimo de 6 segundos y un máximo de 45. Las pausas explícitas se insertan por separado. Si un fragmento supera el límite, el directo termina tras el prefijo acotado con `state: "succeeded"`, `truncated: true` y `reason: "duration_guard"`.

After the estimated time for a prepared clause (0.065 seconds per character, with a 2-second minimum), the child also checks for 1.2 seconds of low-energy PCM or four repetitions of a short, clearly varying energy and timbre pattern. It checks the native PCM in 20 ms windows without buffering playback. Explicit pauses are inserted outside this check. A sustained artifact uses the same duration-guard marker and retry rules. The hard duration cap still applies.

Tras el tiempo estimado del fragmento preparado (0,065 segundos por carácter y un mínimo de 2 segundos), el hijo también busca 1,2 segundos de PCM de muy baja energía o cuatro repeticiones de un patrón corto con variación de energía y timbre. Analiza el PCM nativo en ventanas de 20 ms sin retrasar la reproducción. Las pausas explícitas se insertan fuera de este análisis. Si detecta un tramo sostenido, aplica la misma marca de guarda y las mismas reglas de reintento. Se mantiene el tope duro de duración.

With `wait: false`, the job's temporary WAV contains exactly the emitted prefix. Its final status reports `retries: 0` and `wav_truncated: true`. The worker can take the next job as soon as it stores that prefix. The capped take stays outside cache verification and reuse. Requests for a complete WAV, including `wait: true`, retry the guarded clause once and continue through the remaining clauses and pauses. The status URL can report work in progress while this happens. A retry that reaches the limit is clipped and the final WAV is marked. A completed retry clause can enter the reusable cache if it uses at most 80% of its native budget and passes the acoustic and transcription checks. An unusable retry leaves the bounded prefix in the WAV and reports `invalid_duration_retry`. The final job status includes `duration_guard` with the retry count, truncation flags and WAV duration. The usual `duration_s` measures the stream.

Con `wait: false`, el WAV temporal del trabajo contiene exactamente el prefijo emitido. El estado final indica `retries: 0` y `wav_truncated: true`. El motor puede atender al siguiente trabajo en cuanto guarda ese prefijo. La toma recortada queda fuera de la comprobación y la reutilización en caché. Las solicitudes de WAV completo, entre ellas `wait: true`, reintentan una vez el fragmento acotado y continúan con los fragmentos y las pausas restantes. Mientras tanto, la URL de estado puede indicar que el trabajo sigue en curso. Si el reintento llega al límite, se recorta y el WAV final lleva la marca. Un fragmento reintentado y completo puede entrar en la caché reutilizable si ocupa como máximo el 80 % de su presupuesto nativo y supera los controles acústicos y de transcripción. Si el reintento carece de PCM16 utilizable, el WAV conserva el prefijo acotado y se indica `invalid_duration_retry`. El estado final incluye `duration_guard` con el número de reintentos, las marcas de recorte y la duración del WAV. El campo habitual `duration_s` mide el flujo.

Voice profiles keep the detectable mark in the emitted PCM and generated-audio metadata in the WAV after a live cutoff or complete-WAV retry. The caller can require a granted profile and a detectable mark with `require_watermark: true`.

Los perfiles de voz conservan la marca detectable en el PCM emitido y los metadatos de audio generado en el WAV tras un corte en directo o un reintento para completar el WAV. La aplicación puede exigir un perfil autorizado y una marca detectable con `require_watermark: true`.

The stream emits one JSON object per line in this order.

1. `start` identifies the job, declares signed little-endian mono PCM16 and provides `sample_rate`, `buffer_frames` and `buffer_ms` for the initial PCM. Optional `buffer_target_ms` and `buffer_rtf` are playback guidance. A zero target means no clause-based estimate.
2. Each `audio` line carries `offset_frames`, `frames` and `data_base64`. The client chooses when to start playback and schedules audio sample-contiguously.
3. `end` returns the final job status. A failure before any audio has only an `end` line.

The module `/boltagon-voice.js` uses a 550 ms local buffer by default when no positive target is available. If the known RTF is above 1 and no target is available, it waits for completion. The caller can set `startupBufferMs` to another duration, `0` for immediate playback or `Infinity` to wait for the complete utterance. A successful stream shorter than the chosen buffer plays at completion. Pass an AudioContext activated through a user interaction. A caller can supply an AbortSignal to stop local playback immediately and an `onUnderrun` callback for gaps observed by the audio clock. Use `voice_cancel` to stop the server job too.

```js
import { playVoiceStream } from "/boltagon-voice.js";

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

The previous `CYRANO_TTS_*` settings and `/cyrano-voice.js` route remain aliases during migration.
