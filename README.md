# Cyrano's Hoard

[Castellano](README.es.md)

Cyrano is the Hoard family's local voice input service. It converts speech or typed dictation into clean text and, when an app supplies a schema, validated fields with literal evidence.

## What it does

- Processes typed text and audio with the same versioned result. Its dictation rules cover Spanish (Spain).
- Shares resident GPU speech recognition between plain transcription and dictation. The calling app supplies vocabulary, and the family transcription service handles a resident engine failure.
- Accumulates fields across utterances. Sessions support typed corrections, cancellation and undo.
- Exposes a Python client, a JavaScript module, a local HTTP API and MCP tools. The calling app handles dialogue and confirmation.

## Run and connect

Install the package in the app's Python environment and start it on demand from the Hub. The manifest declares port `5253` and the MCP bridge. Rename the app using `name` in `faustus-plugin.json`.

Use `cyrano_hoard.client.DictationClient` from Python. Import `/cyrano-client.js` from a local web app or serve the module with your app and configure its local endpoint. Same-origin applications can use a local proxy. Direct browser calls from another local port require the exact origin in `CYRANO_WEB_ORIGINS`.

The [contract](docs/CONTRACT.md) documents both modes, session routes and response schemas. [FAUSTUS.md](FAUSTUS.md) lists the agent tools and service configuration.

`cyrano_hoard/` contains the service and clients. `docs/` contains the contract and `tests/` contains executable checks. [MIT license](LICENSE).
