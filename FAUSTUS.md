# Cyrano's Hoard for agents

The Hub discovers `faustus-plugin.json` and resolves the local app and its stdio bridge. Open the app through the Hub on demand. Connecting to MCP leaves the app stopped until you open it. The normal local port is `5253`. The app uses `CYRANO_PORT`, `CYRANO_DATA_DIR` and `HOARD_HUB_URL`. The bridge uses `CYRANO_URL` and `CYRANO_TOKEN_FILE`. For standalone development, run the package entry point `cyrano-hoard` with the approved hidden launcher.

| Tool | Use |
|---|---|
| `dictation_understand` | Clean typed text and extract fields using the supplied schema |
| `dictation_audio` | Transcribe an absolute path on the same machine through the shared recognition service |
| `dictation_session_open` / `dictation_session_get` | Open or inspect incremental dictation |
| `dictation_session_turn` | Add text or a local audio file. Use `is_final:false` for a provisional result |
| `dictation_session_fix` | Set or clear manually entered fields |
| `dictation_session_cancel` / `dictation_session_undo` | Cancel or restore the latest state using its undo token |

Session writes return a revision and undo token. Local file tools leave the original file in place. Audio recognition uses the common owner through Hoard Link and applies the calling app's language and vocabulary. Handle an unavailable transcription service by switching to text. For applications that support actions, treat Cyrano fields as proposals. The application owns its dialogue, confirmation and execution.

See the [versioned contract](docs/CONTRACT.md) for the result, exact field validation and HTTP integration.
