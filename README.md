# Cyrano's Hoard

[Castellano](README.es.md)

Cyrano provides local voice input and dictation services for the Hoard family. It converts speech or typed dictation into clean text and, when an app supplies a schema, validated fields with literal evidence.

## What it does

- Processes typed text and audio with the same versioned result. Its dictation rules cover Spanish (Spain).
- [Prepares written text for speech](docs/SPEECH-NORMALIZATION.md) in Spanish (Spain) and English. Deterministic rules expand amounts, dates, times, phone numbers, units and other recognized forms. A per-person dictionary guides pronunciation and transcription. Voice text can include one-off pronunciations and timed pauses.
- Shares speech recognition between transcription and dictation. `large-v3-turbo` warms up on GPU 1 at startup, with `small` and family transcription as fallbacks. The calling app supplies vocabulary.
- Queues text to speech with cached phrases and buffered audio streaming. Qwen3-TTS 0.6B is the default and warms up on startup. Qwen or VoxCPM2 runs in an owned process with a configurable Python interpreter. Probar can release the voice process while dictation and transcription continue. Text is prepared in Spanish (Spain) or English before splitting and caching. The test engine generates tones or silence. Qwen also supports local [voice profiles](docs/VOICE-PROFILES.md) made from consented synthetic clips. Probar guides the reading and checks levels, background noise and the transcript.
- Accumulates fields across utterances. Sessions support typed corrections, cancellation and undo.
- Exposes a Python client, a JavaScript module, a local HTTP API and MCP tools. The calling app handles dialogue and confirmation.

## Run and connect

Install the package in the app's Python environment and start it on demand from the Hub. The optional `speech` extra pins the resident engine and PyAV. Provision the two local models under `<data>/models/whisper` before opening Cyrano. The manifest declares port `5253` and the MCP bridge. Rename the app using `name` in `faustus-plugin.json`.

Use `cyrano_hoard.client.DictationClient` from Python. Import `/cyrano-client.js` from a local web app or serve the module with your app and configure its local endpoint. Same-origin applications can use a local proxy. Direct browser calls from another local port require the exact origin in `CYRANO_WEB_ORIGINS`.

The [contract](docs/CONTRACT.md) documents both modes, session routes and response schemas. See the [voice contract](docs/VOICE.md) for text to speech settings and the browser player. External HTTP clients can use the [audio compatibility contract](docs/AUDIO-COMPATIBILITY.md), which includes a discovery route. [FAUSTUS.md](FAUSTUS.md) lists the agent tools and service configuration.

`cyrano_hoard/` contains the service and clients. `docs/` contains the contract and `tests/` contains executable checks. [MIT license](LICENSE).
