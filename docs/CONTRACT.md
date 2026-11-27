# Cyrano dictation v0

Use **POST /api/dictation/understand** for a single utterance or open a session to accumulate fields. Both paths return a [dictation result](dictation-v0.schema.json). The [request schema](dictation-v0.request.schema.json) describes the standalone endpoint.

```json
{
  "version": "cyrano.dictation/v0",
  "text": "doscientos euros para Lucía",
  "language": "es-ES",
  "vocabulary": ["Lucía"],
  "schema": {
    "type": "object",
    "properties": {
      "amount_cents": {"type": "integer", "format": "amount_cents", "minimum": 1},
      "destination_contact_id": {"type": "string", "format": "contact", "enum": ["lucia"]},
      "concept": {"type": "string", "minLength": 1}
    },
    "required": ["amount_cents", "destination_contact_id", "concept"]
  },
  "context": {"field": "auto", "contacts": [{"id": "lucia", "name": "Lucía"}]}
}
```

```json
{
  "version": "cyrano.dictation/v0",
  "raw_transcript": "doscientos euros para Lucía",
  "text_clean": "200 euros para Lucía.",
  "edits": [],
  "fields": {
    "amount_cents": {"value": 20000, "quote": "doscientos euros", "validation": "valid", "confidence": null},
    "destination_contact_id": {"value": "lucia", "quote": "Lucía", "validation": "valid", "confidence": null}
  },
  "missing": ["concept"],
  "ambiguous": [],
  "changed": ["amount_cents", "destination_contact_id"],
  "is_final": true,
  "warnings": [],
  "timings_ms": {"transcription": null, "rules": 1.2, "validation": 0.2, "total": 1.5}
}
```

Send exactly one of `text` and `audio`. Audio uses `{"mime_type":"audio/webm","data_base64":"..."}` with plain base64, up to 12 MiB decoded. The resident speech engine or the common transcription fallback produces `raw_transcript`. A 503 with `detail.code = "transcription_unavailable"` leaves the text path available. Empty audio recognition returns 422 with code `no_speech`. Invalid input returns 422.

`language` defaults to `es-ES`. Vocabulary gives recognition hints. `context.contacts` and `context.accounts` can provide records with `id` and `name`. `context.field` can name the expected schema property, be `auto`, or use a transfer alias such as `amount`, `destination`, `concept`, or `source`.

The optional `schema` is a JSON Schema 2020-12 object. Cyrano validates individual declared properties, including `enum`, numeric bounds, and supported formats such as `date` and `iban`. `missing` lists absent top-level `required` properties in declaration order. The caller validates cross-field constraints. When candidates span several fields, each affected field can carry one candidate. An ambiguous field can have an empty candidate list when its value is unresolved, as in “dos euros y pico” or “cincuenta euros, no, mejor”. Set the expected amount field while collecting a replacement from the user, for example `context.field: "amount"`, so “no, trece” proposes thirteen euros and an incomplete correction can clear the previous spoken amount. An omitted schema requests free dictation. Local schema references resolve within the submitted schema. Use the amount format and other parsing hints in the rule package for selection.

Each field contains its normalized `value` and a literal `quote` from the raw input. Manual values have a null quote. `confidence` is 0–1 when the engine can supply an estimate. Ambiguous choices arrive as `{"field":"destination_contact_id","candidates":["maria1","maria2"]}`. `changed` lists fields whose values were added, cleared, or replaced. `is_final` defaults to true. Explicit provisional input returns false. The optional `warnings` array carries machine-readable diagnostics for the latest turn, for example `invalid_iban` or `ambiguous_amount`.

`edits` reserve half-open Unicode code point offsets into `context.draft`. A replacement is `{"op":"replace","start":0,"end":3,"text":"..."}`. Spoken editing and rewriting are later capabilities. Stage timings are milliseconds. Text skips transcription and gives that stage a null time.

## Speech transcription

Use `POST /api/speech/transcribe` or the read-only MCP tool `speech_transcribe` for speech to text. Send either the base64 audio object above or `path` for an absolute shared audio file. HTTP callers sending a path must provide the family's bearer token.

The optional arguments are `language`, `vocabulary`, `context`, `initial_prompt`, `vad` (default true), `fallback` (default true) and `timeout_s` (0.5–45). Context contact and account names become recognition hints. The resident engine applies both the initial prompt and hotwords. A caller that handles its own fallback can pass `fallback:false`.

The response contains `text`, `language`, `duration_s` (null when unavailable), `ms` and `engine` (`faster-whisper` or `family`). Silence yields an empty text result. Dictation uses the same adapter and reports silence as `no_speech`.

`GET /api/health` exposes `stt.engine`, `stt.model`, `stt.gpu`, `stt.warm` and `stt.state`. The worker loads `large-v3-turbo` on GPU 1 and completes a synthetic transcription at startup. Health reports the active model, or the preferred model before loading, and sets `warm:true` after a successful decode. If the preferred model fails, the worker tries `small` on the same GPU before using the common transcription service. Requests share one inference worker. A timeout drops queued work and is checked between decoded segments. `fallback:false` disables the common service while keeping the local model reserve.

Production startup (`python -m cyrano_hoard` or `cyrano-hoard`) resolves the Hub address and passes an explicit `hub_client` to the app factory. Programmatic construction with `create_app(...)` or `ResidentSpeech.from_env(...)` defaults to `NO_HUB`. The resident reports `stt.state: "no_hub"` (sin Hub) when enabled, and skips GPU reservation, model load and startup warm-up. The common transcription service also requires a client. Each app sends both fallback transcription and cancellation to the injected client's Hub address with its own app token. Concurrent app instances do not share those credentials. The fallback starts one job on the explicit `funes` app and polls or cancels that same job. Audio without a resident or an explicit transcriber returns 503; text and session operations remain available. Tests can pass a `transcriber` or a `hub_client` double. A resident client double exposes `available` and `reserve(**options)`, which returns an unacquired lease.

## Family voice tools

The shared catalogue, MCP bridge and authenticated `POST /api/agent/<tool>` routes publish these tools alongside dictation, the phrase bank and the resident voice API. Direct transcription routes retain the `detail` error envelope. The direct synthesis route retains top-level `error` and `message`.

| Tool | Input | Result |
| --- | --- | --- |
| `transcribe_file` | Shared absolute `path`; `language`, `model`, `engine` (`auto`, `whisper`, `whistle`), `word_timestamps`, `initial_prompt`, `vad`, `wait_s` (0–150, default 0) | The Funes job ID, state, progress and engine. A completed job includes the transcript, duration, language, segments and any word timings from the engine. |
| `transcribe_status` | `job_id`, optional `wait_s` (0–150) | The existing job view. Empty text in a completed job is silence. A failed job retains its error and has `kind: "inference_failed"`. |
| `transcribe_cancel` | `job_id` | Requests cancellation. Repeated cancellation is safe and a terminal job retains its status. |
| `voice_tts` | `text`, optional `voice`, `lang`, `engine` and `speed` (0.5–2) | A readable shared WAV, its path and engine ID, plus the job receipt when the resident supplies one. |

File jobs and the rapid recognition fallback use the explicit `funes` app address. Initial submission happens once and returns its ID before any optional wait. If the wait fails, the last view carries `wait_error` and the existing ID. If the Hub connection closes after a submission may have been sent, `details.outcome_unknown` warns against resubmitting. The error identifies the provider and tool and carries any job or request ID received. A connection refusal or DNS failure before sending reports `hub_down`. An explicit Hub report of an uncertain submission also keeps that warning. When the Hub reports a missing tool or stopped provider ambiguously, the app checks that provider's catalogue without resending the job. HTTP and MCP preserve typed errors such as `tool_missing`, `app_down`, `module_disabled` and `inference_failed`.

`voice_tts` selects its provider before queuing anything. Requests supported by the resident invoke its public `voice_speak` once with `wait: true`. The default resident engine is Qwen3-TTS, with mandatory speech preparation before chunking and caching. Use `voice_status` and `voice_cancel` for a pending resident job. A wait timeout includes the existing job ID and status URL.

Unsupported resident languages, engines and voice names go to the explicit `prospero` app. The request keeps its original parameters, including the selected voice, language, engine and speed. This preserves requests such as French, Piper or a saved library voice during the migration. A resident job that fails or times out is never replayed through Prospero.

Health and tool audit events use each app's injected Hub address and its own token. A `NO_HUB` app reports events disabled even if other instances in the same process use the Hub. Treat `/api/health` as local status. It does not probe providers.

## Incremental dictation

Session creation accepts version, language, vocabulary, schema and context. Routes below are relative to `/api/dictation/sessions`.

| Method and suffix | Request | Effect |
|---|---|---|
| `POST /` | Options as above | Opens an empty session |
| `GET /{session_id}` | — | Reads the last committed result |
| `POST /{session_id}/turn` | `version`, text or audio, optional `context`, `is_final` and `revision` | Runs one utterance using the session schema and vocabulary |
| `PATCH /{session_id}/fields` | `{"fields":{"concept":"Alquiler"},"clear":[],"revision":0}` | Fixes typed fields or clears selected fields |
| `DELETE /{session_id}` | — | Cancels the session |
| `POST /{session_id}/undo` | `{"undo_token":"…"}` | Undoes the latest session write |

Session routes return `session_id`, `state`, `revision`, `expires_in_s`, `result`, and `undo_token`. Final turns merge their validated fields. A new ambiguity clears the previous spoken value of that field while preserving a typed value. A typed value holds until the user changes or clears it. A provisional turn previews proposed values without advancing the revision. Stale concurrent writes return 409 `session_changed`. Sessions are in memory and expire after 15 minutes of inactivity. Cancellation can be undone within that window. The app handles questions, confirmation and application actions.

## Rules interface

Provide `cyrano_hoard.rules.understand(text, *, language, vocabulary, schema, context)`. The mapping contains `text` and may contain plain extracted `fields`, `evidence` per field, `ambiguities` per field, `operations`, `confidence`, `field_confidence`, and diagnostic `warnings`. Cyrano checks the values and evidence. If rules omit evidence for a valid field, the quote is the complete raw utterance. Cyrano rejects an explicit quote missing from the original text. It infers missing and changed fields from session state and the declared schema.

The simulated transfer can declare `source_account_id`, `destination_account_id`, `destination_contact_id`, `destination_iban`, `amount_cents`, and `concept`. The banking app applies its exactly-one destination condition and confirms independently.


## Client calls

Python accepts audio bytes with a MIME type or a local file path. Session methods use the same result envelope as HTTP.

```python
from cyrano_hoard.client import DictationClient

with DictationClient() as cyrano:
    result = cyrano.understand_text("doscientos euros para Lucía", schema=app_schema)
    print(result["text_clean"])
```

The JavaScript module accepts a browser `Blob` for audio. Use the app's same-origin proxy as the base URL in an embedded page.

```js
import { DictationClient } from "./cyrano-client.js";

const cyrano = new DictationClient({ baseUrl: localProxy });
const result = await cyrano.understandAudio(recording, { schema: appSchema });
if (result.is_final) updateForm(result.fields, result.missing);
```
