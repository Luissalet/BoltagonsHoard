# Cyrano's Hoard for agents

The Hub discovers `faustus-plugin.json` and resolves the local app and its stdio bridge. Open the app through the Hub on demand. Connecting to MCP leaves the app stopped until you open it. The normal local port is `5253`. The app uses `CYRANO_PORT`, `CYRANO_DATA_DIR` and `HOARD_HUB_URL`. The bridge uses `CYRANO_URL` and `CYRANO_TOKEN_FILE`. For standalone development, run the package entry point `cyrano-hoard` with the approved hidden launcher.

| Tool | Use |
|---|---|
| `speech_transcribe` | Transcribe uploaded audio or an absolute path into text, language, duration and elapsed time |
| `dictation_understand` | Clean typed text and extract fields using the supplied schema |
| `dictation_audio` | Transcribe an absolute path on the same machine and extract fields |
| `dictation_session_open` / `dictation_session_get` | Open or inspect incremental dictation |
| `dictation_session_turn` | Add text or a local audio file. Use `is_final:false` for a provisional result |
| `dictation_session_fix` | Set or clear manually entered fields |
| `dictation_session_cancel` / `dictation_session_undo` | Cancel or restore the latest state using its undo token |

Session writes return a revision and undo token. Local file tools leave the original file in place. Audio recognition uses the resident engine on GPU 1 and falls back to the common owner through Hoard Link. Both use the calling app's language and vocabulary. Handle an unavailable transcription service by switching to text. For applications that support actions, treat Cyrano fields as proposals. The application owns its dialogue, confirmation and execution.

The resident engine opens a renewable lease on GPU 1 and loads on the first request. Set `CYRANO_STT_PREWARM=1` to load it on startup or `CYRANO_STT_ENABLED=0` to select family transcription. `CYRANO_STT_GPU` accepts index `1`. Set `CYRANO_STT_MODEL` to a cached model name (default `small`) or a local model path. `CYRANO_STT_MODEL_DIR` selects the cache directory, which defaults to `<data>/models/whisper`. The app uses CUDA float16 and adds the CUDA wheel DLL directories before importing the recognizer. The dependencies and model are provisioned separately.

See the [versioned contract](docs/CONTRACT.md) for the result, exact field validation and HTTP integration.
