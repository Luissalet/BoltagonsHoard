# Cyrano's Hoard for agents

The Hub discovers `faustus-plugin.json` and resolves the local app and its stdio bridge. Open the app through the Hub on demand. Connecting to MCP leaves the app stopped until you open it. The normal local port is `5253`. The app uses `CYRANO_PORT`, `CYRANO_DATA_DIR` and `HOARD_HUB_URL`. The bridge uses `CYRANO_URL` and `CYRANO_TOKEN_FILE`. On Windows, the serving process uses Above Normal CPU priority by default. Override `CYRANO_CPU_PRIORITY` with `normal` or `inherit` in `launch_overrides.cyrano.env`. For standalone development, run the package entry point `cyrano-hoard` with the approved hidden launcher.

| Tool | Use |
|---|---|
| `speech_normalize` | Prepare text for speech in Spanish (Spain) or English using the read-only [speech normalization contract](docs/SPEECH-NORMALIZATION.md) |
| `speech_transcribe` | Transcribe uploaded audio or an absolute path into text, language, duration and elapsed time |
| `voice_speak` | Queue text for speech or wait for the finished WAV |
| `voice_status` | Read resident voice health or the status of a job |
| `voice_cancel` | Cancel queued or running speech with its undo token |
| `dictation_understand` | Clean typed text and extract fields using the supplied schema |
| `dictation_end_turn` | Choose a pause for a partial transcript using dialogue context and local rules |
| `dictation_audio` | Transcribe an absolute path on the same machine and extract fields |
| `dictation_session_open` / `dictation_session_get` | Open or inspect incremental dictation |
| `dictation_session_turn` | Add text or a local audio file. Use `is_final:false` for a provisional result |
| `dictation_session_fix` | Set or clear manually entered fields |
| `dictation_session_cancel` / `dictation_session_undo` | Cancel or restore the latest state using its undo token |

Session writes return a revision and undo token. Local file tools leave the original file in place. Audio recognition uses the resident engine on GPU 1 and falls back to the common owner through Hoard Link. Both use the calling app's language and vocabulary. Handle an unavailable transcription service by switching to text. For applications that support actions, treat Cyrano fields as proposals. The application owns its dialogue, confirmation and execution.

The resident engine obtains a renewable lease on GPU 1 and initializes both decoding and VAD at startup. It uses synthetic audio and completes its first decode before reporting `warm:true`. Free and structured dictation also warm their local rules. A schema selects local extraction unless the caller explicitly requests a command through `context.edit_mode: "command"`. Speech results expose the actual route, resident model and GPU, fallback reason and per-stage times. The HTTP `Server-Timing` metric `boltagon` measures the app's portion of the request. The default order is `large-v3-turbo`, then `small`, then family transcription. Only one model is resident at a time. Set `CYRANO_STT_PREWARM=0` for lazy loading or `CYRANO_STT_ENABLED=0` for family transcription. `CYRANO_STT_GPU` accepts index `1`. Leave `CUDA_VISIBLE_DEVICES` unset or preserve native ordinal 1 with the mapping starting at `0,1`. A one-device mask such as `1` would remap it to ordinal 0 and is rejected.

`CYRANO_STT_MODEL` and `CYRANO_STT_FALLBACK_MODEL` select a cached model name or a local model path. `CYRANO_STT_MODEL_DIR` selects their cache directory, which defaults to `<data>/models/whisper`. Provision both weights in the app's data directory; server startup uses local files. The `speech` extra pins faster-whisper, CTranslate2, PyAV and the Windows CUDA libraries. The app registers CUDA wheel DLL directories before importing the recognizer and uses float16.

Text to speech uses `cyrano.voice/v0`. Call `voice_speak` with `text`, `lang`, `voice` and `speed`, then poll `voice_status` with the returned `job_id` or use `stream_url` for buffered playback. A completed job returns a local WAV path. Qwen3-TTS 0.6B is the default and warms up at startup. Set `CYRANO_TTS_ENGINE=voxcpm2` for the alternative or `off` to disable synthesis. A conversation uses the configured reference voice for every utterance. Speech preparation is mandatory before chunking and caching. Set `CYRANO_TTS_PREWARM=1` to warm up VoxCPM2 at startup. With a GPU engine configured and no injected Hub client, `voice_status` reports `no_hub` and `voice_speak` returns HTTP 503. The CPU test double generates tones or silence in-process. See the [voice contract](docs/VOICE.md).

See the [dictation contract](docs/CONTRACT.md) for the result, exact field validation and HTTP integration.
