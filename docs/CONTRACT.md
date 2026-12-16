# Boltagon dictation v0

The Hub publishes this app as `boltagon`. During the transition the Hub accepts
`cyrano` as an input alias and reports its use in the log. The health endpoint
publishes `id: "boltagon"` and keeps the established `service: "cyrano-hoard"`
probe. Request and response versions stay `cyrano.dictation/v0` so deployed
clients can keep sending and reading the same payloads.

Use the `boltagon_hoard.client` Python import and `/boltagon-client.js` module.
The old public Python client import, console commands and module URL continue
to work and log their use. `x-boltagon-role` is the preferred field hint.
Existing schemas using `x-cyrano-role` are still accepted.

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
  "timings_ms": {"transcription": null, "rules": 1.2, "rewrite": 0, "validation": 0.2, "total": 1.5},
  "transcription_trace": null
}
```

Send exactly one of `text` and `audio`. Audio uses `{"mime_type":"audio/webm","data_base64":"..."}` with plain base64, up to 12 MiB decoded. The resident speech engine or the common transcription fallback produces `raw_transcript`. A 503 with `detail.code = "transcription_unavailable"` leaves the text path available. Empty audio recognition returns 422 with code `no_speech`. Invalid input returns 422.

`language` defaults to `es-ES`. Vocabulary gives recognition hints. `context.contacts` and `context.accounts` can provide records with `id` and `name`. `context.field` can name the expected schema property, be `auto`, or use a transfer alias such as `amount`, `destination`, `concept`, or `source`.

The optional `schema` is a JSON Schema 2020-12 object. Boltagon validates individual declared properties, including `enum`, numeric bounds, and supported formats such as `date` and `iban`. `missing` lists absent top-level `required` properties in declaration order. The caller validates cross-field constraints. When candidates span several fields, each affected field can carry one candidate. An ambiguous field can have an empty candidate list when its value is unresolved, as in “dos euros y pico” or “cincuenta euros, no, mejor”. Set the expected amount field while collecting a replacement from the user, for example `context.field: "amount"`, so “no, trece” proposes thirteen euros and an incomplete correction can clear the previous spoken amount. An omitted schema requests free dictation. Local schema references resolve within the submitted schema. Use the amount format and other parsing hints in the rule package for selection.

Each field contains its normalized `value` and a literal `quote` from the raw input. Manual values have a null quote. `confidence` is 0–1 when the engine can supply an estimate. Ambiguous choices arrive as `{"field":"destination_contact_id","candidates":["maria1","maria2"]}`. `changed` lists fields whose values were added, cleared, or replaced. `is_final` defaults to true. Explicit provisional input returns false. The optional `warnings` array carries machine-readable diagnostics for the latest turn, for example `invalid_iban` or `ambiguous_amount`.

Stage timings are milliseconds. Text skips transcription and gives that stage a null time.

### Confirmation after a structured correction

An explicit rejection such as «A ese no, gracias», «No va para Marta», «No transfieras a Marta» or «el importe no es 25 euros» can clear a field. The result omits the retracted value from `fields`, includes the field in `changed`, and returns `{"field":"destination_contact_id","candidates":[]}` in `ambiguous` for an unresolved recipient. It cites only accepted replacement values. The stateless route accepts current field values in `context.draft` to locate the active destination slot for pronouns. Sessions use the values they already hold. If the utterance identifies only a destination and its slot is unknown, each possible destination slot is marked unresolved.

On a final result with `warnings: ["confirmation_required"]` (possibly alongside other warnings), discard any previous approval of the draft. Apply validated proposals and clear explicitly retracted fields, including values entered manually. A mixed utterance such as «Not Marta, para Pablo» in an `es-ES` session still requires confirmation after a verified replacement. A directed prohibition such as «No le transfieras a Marta» requires confirmation and clears the destination slot when the draft already contains the excluded recipient. Ask for the missing or ambiguous value first. Once a recipient is available, show the resolved recipient prominently and request explicit confirmation before applying the action. Stateless callers carry the confirmation requirement into later turns. Sessions retain this warning while the draft is being resolved. Only the application can collect confirmation and apply the action.

A bare correction marker such as «no, mejor» or «perdón» supplies no concept. A complete turn such as «25 euros a Pablo por el alquiler» can supply an amount, recipient, and concept while `context.field` is `"concept"`.

## Draft edit commands

Free dictation keeps a conservative cleanup by default. Send `context.cleanup: "full"` for notes in Spanish or English: it also drops repeated starts and asides, applies spoken corrections («los movimientos, no, perdón, las facturas»), and turns spoken layout («punto y aparte», «nueva línea», «nueva viñeta», «abre paréntesis», “new paragraph”) into layout. Quoted passages stay literal. In this mode, `context.draft` also enables «cambia A por B» when A appears once in the draft, «borra la última frase», and «borra eso» or “scratch that”, which restore `context.edit_history.before`. Use `context.edit_mode: "dictation"` to turn orders off.

Free dictation (omit `schema`) can propose an edit to the text snapshot in `context.draft`. Choose the mode per utterance with `context.edit_mode`.

| Mode | Behaviour |
|---|---|
| `auto` (default) | With a string draft, try the Spanish command grammar on the whole utterance. Ordinary dictation keeps its cleaned text. |
| `dictation` | Treat the utterance as dictation, including phrases that sound like commands. |
| `command` | Interpret the whole utterance as an edit. When the rules cannot interpret it, return an empty `text_clean` with a warning. |

Last-sentence deletion is disabled by default in both `auto` and `command`. A recognized deletion or a replay of that deletion returns `edit_sentence_delete_disabled` (sentence deletion disabled), empty `text_clean` and no patches. Set `BOLTAGON_DELETE_SENTENCE=1` in the service environment to enable it. With the global option enabled, `BOLTAGON_AUTO_DELETE_SENTENCE=0` still reserves deletion and replay for `command`. Those utterances stay in dictation in `auto` while that option is `0`. The AUTO option defaults to `1`. The corresponding `CYRANO_` settings remain input aliases and emit a deprecation warning.

For example, `{"version":"cyrano.dictation/v0","text":"Cambia martes por jueves","context":{"draft":"🧭 El martes.","edit_mode":"command"}}` returns `text_clean: ""` and `edits: [{"op":"replace","start":5,"end":11,"text":"jueves"}]`. `raw_transcript` carries the original utterance. The patch offsets are half-open Unicode code points into the exact supplied draft. Apply patches only on a final result and against that same snapshot, in descending offset order. In JavaScript, use `Array.from(draft)` to translate code point offsets to slices.

Supported Spanish orders include:

| Utterance | Effect |
|---|---|
| «Borra la última frase» | Delete the last sentence, including its separator and trailing whitespace. If the start of the last sentence is uncertain, return `edit_target_ambiguous` with no patch. |
| «Cambia X por Y» | Replace the single literal occurrence of X with Y. Match X without case distinctions and keep accents and word boundaries. Preserve the supplied spelling of Y. |
| «Pon en mayúsculas X» or «Pon X en mayúsculas» | Uppercase the unique literal X, «la última frase», or «todo el borrador». «Ponlo en mayúsculas» applies to the whole draft. |
| «Deshaz» | Restore the draft before the last change applied by the caller. |
| «Repite lo anterior» | Replay the previous deterministic edit on the current draft, or append the same literal text if the previous change was dictation appended at the end. |

When deletion is enabled, it shares its sentence selector with uppercasing. A period, exclamation mark or question mark can separate sentences when followed by whitespace or the end of the draft. Punctuation inside balanced parentheses, brackets and quotes stays with its enclosing text. A closing quote can also end a sentence. Unclosed or mismatched delimiters make the selection uncertain. A standalone quote or aside containing several possible sentences stays intact. Periods inside numbers, versions, initials and abbreviations stay with those forms. The final period of an abbreviation may also end a sentence. If the following text does not clearly continue the sentence, as in `Firma J.R. Recibido el justificante.`, the order returns `edit_target_ambiguous` with no patch. An otherwise unclassified period before a lowercase letter or digit is also uncertain. The forms `...` and `…` follow the same rule. Glued punctuation and unpunctuated paragraph breaks, including newlines, U+2028 and U+2029, are uncertain. An unequivocal boundary after earlier ambiguous text still permits editing the final sentence.

Deletion adds a check on the proposed suffix. It abstains if that suffix contains a possible reply after a title, as in `Consulté al Ing. Excelente.`, an internal U+0085 line break or an internal U+3002 ideographic full stop. The patch must preserve a nonempty, strictly shorter prefix of the original draft unless an independent check confirms a single clear sentence. When an isolated name after a title is the only evidence for deleting the whole draft, the check requires additional surname evidence. Other cases return `edit_target_ambiguous`.

In auto mode, a literal edit needs a complete command and exactly one word-boundary match for its target in the draft. An absent or repeated literal stays in dictation, including when an apparent command is quoted. Quote the whole replacement to mark it as literal. An unquoted replacement must be a compact number, weekday, common color or personal pronoun, and the target must either be quoted or belong to the same group. Labels such as «la palabra», «la frase» and «el texto» can introduce a target. A label alone can also be part of ordinary dictation, as in «Cambia la palabra clave por turno». Text after a compact replacement keeps the whole utterance in dictation. A replacement entirely inside quotes can contain the same text literally.

In command mode the caller requests interpretation explicitly and can supply arbitrary unquoted replacements within the literal grammar. Missing or repeated targets produce diagnostics. Clause punctuation outside quoted operands blocks a replacement even when there is no space after it. Decimal punctuation and numeric slashes between digits are part of an operand. Quote other slashes to include them as literal text.

Use quotes such as `«»`, `“”` or `""` to delimit literal operands containing `por`, conjunctions, trailing punctuation or significant whitespace. A literal target must match exactly once at a boundary that preserves combining sequences and composed emoji. The rules read the utterance and draft in NFC before classification and matching. `raw_transcript` preserves the input, and edit offsets still address the exact original draft. Quoting preserves the operand text in NFC, including its case and punctuation. Questions, negations, reported speech and mixed commands fall through to dictation in auto mode when they fall outside the grammar. Existing style requests such as «Ponlo más formal» retain their style fallback.

For undo and repeat, include `context.edit_history: {"before":"Antes.","after":"Antes. Después."}` with the last change the caller actually applied. `after` must match the current draft exactly. For replay of an edit, also supply `command` with the original utterance. The rules verify that the command produced `after` from `before` before applying it to the current draft. An omitted command permits appending the previous suffix when `after` starts with `before`. The caller owns its history stack, including in incremental sessions. Move to the preceding entry after applying an undo. After a replay, record the underlying edit command or the appended dictation so the next repeat can use it.

Recognised deterministic orders have an empty `text_clean`. If a proposed change cannot be computed, `edits` stays empty and `warnings` gives the reason.

| Diagnostic | Meaning |
|---|---|
| `edit_draft_missing`, `edit_mode_invalid`, `edit_unrecognized` | Supply a string draft, a supported mode or a supported command. |
| `edit_target_missing`, `edit_target_ambiguous`, `edit_no_change` | The target is absent, appears more than once, has an uncertain sentence boundary, or already equals the replacement. |
| `edit_history_missing`, `edit_history_invalid`, `edit_history_stale` | Supply a valid history entry for the exact current draft. |
| `edit_sentence_delete_disabled` | Sentence deletion is disabled for the service. The draft stays intact. |

Speech and text use the same rules. The existing HTTP endpoint, Python and JavaScript clients, and MCP tools `dictation_understand` and `dictation_audio` accept the same context. The caller can offer a control to switch between dictation and commands. A JSON field schema selects structured dictation and disables deterministic draft edits.

## Speech transcription

Use [the live speech WebSocket](SPEECH-STREAM.md) for utterance partials and finals while recording.

Use `POST /api/speech/transcribe` or the read-only MCP tool `speech_transcribe` for speech to text. Send either the base64 audio object above or `path` for an absolute shared audio file. HTTP callers sending a path must provide the family's bearer token. Synchronous transcription and dictation return HTTP 413 with code `audio_too_long` before contacting either recognizer if the service measures a duration over 30 seconds. When the duration is unknown, the request proceeds to recognition. For formats that need the optional decoder, this can happen if the decoder is unavailable or cannot determine the duration. Submit a shared file path with `transcribe_file` (or `POST /api/agent/transcribe_file`) and poll `transcribe_status` (or `POST /api/agent/transcribe_status`) with its job ID. Both HTTP job endpoints require the instance's family token. The provider sets the job's file limits.

The optional arguments are `language`, `vocabulary`, `context`, `initial_prompt`, `vad` (default true), `fallback` (default true) and `timeout_s` (0.5–45). Context contact and account names become recognition hints. The resident engine applies distinct initial prompts and hotwords. When both contain identical text, the engine receives it once as hotwords, which also carry those hints into later windows. For equivalent audio and language settings without recognition hints, the compatible transcription route and dictation use the same resident decoder options. The resident decoder prevents a 64-token sequence from repeating within a decoding window to interrupt long loops. With `vad:true`, it uses the same 500 ms silence threshold as the family recognizer to trim quiet intervals before decoding. The response reports the original clip duration. A caller that handles its own fallback can pass `fallback:false`.

Set `word_timestamps: true` to include `words`, for example `[{"word":"Hola","start":0.21,"end":0.62,"probability":0.93}]`. Times are estimates in seconds from the start of the original audio, including pauses. The resident engine shortens leading silence within a word interval, retaining 30 ms of context. Confidence is a model estimate between zero and one or null. Silence and providers without timings return an empty array. Use `text` for the full transcript as some words may lack timestamps. Without this option, the response omits `words`. The upload clients accept the option in Python via `transcribe_audio` and JavaScript via `transcribeAudio`.

For complete audio requests without recognition hints that select Spanish or detect it with at least 90% confidence, the resident `large-v3-turbo` decoder uses a smaller beam and a mild repetition penalty to better preserve long runs of spoken digits. It uses the normal language detection and temperature fallback and returns the recognized text. Check digit sequences before using the result.

En peticiones de audio completo sin pistas de reconocimiento que eligen español o lo detectan con al menos un 90 % de confianza, el motor residente `large-v3-turbo` ajusta el haz y la penalización de repeticiones para conservar mejor las secuencias largas de dígitos dictados. Reutiliza la detección de idioma y mantiene los reintentos normales por temperatura. Comprueba los dígitos antes de usar el resultado.

The response contains `text`, `language`, `duration_s` (null when unavailable), `ms`, `engine` (`faster-whisper` or `family`) and `trace`. The response also carries `model` and `gpu` directly so a caller can label this specific turn without consulting health. Audio dictation exposes the trace as `transcription_trace`. Silence yields empty raw text or the dictation error `no_speech`. The dictation error and an unavailable transcription both include `trace` in their error details. On a 503 from the family fallback, the trace accompanies the provider diagnostics, including `cause`, `kind`, `provider` and any available outcome or receipt fields.

| Trace field | Meaning |
|---|---|
| `route` | `resident`, `family` (the common service), or `unavailable` on failure |
| `model`, `gpu` | The model and GPU that actually recognized the utterance on the resident path. Both are null for family results. |
| `fallback_reason` | Why the primary path was not used, for example `resident_lease_timeout`, `resident_model_load_failed`, `resident_inference_failed`, `resident_queue_timeout`, or `resident_disabled`. A successful alternate resident model retains the primary failure reason. |
| `input_ms`, `queue_ms`, `resident_ms`, `family_ms` | Input and hint preparation, wait for the resident worker, its elapsed work excluding the queue, and common-service time. A phase that did not run is null. |

The transcription `ms` covers preparation and recognition inside the speech adapter. Dictation `timings_ms` splits transcription, deterministic rules, rewrite processing and validation. A schema keeps rewrite time at zero unless the caller explicitly selects `context.edit_mode: "command"`. Use the HTTP `Server-Timing` metric `boltagon` to separate the app's request handling time from client and proxy work.

`GET /api/health` exposes `stt.engine`, `stt.model`, `stt.gpu`, `stt.warm` and `stt.state`. Startup exercises free and structured dictation with local rules and schema validation. The worker loads `large-v3-turbo` on GPU 1 and runs two passes on synthetic audio with automatic language detection. The first runs the decoder with VAD off. The second initializes VAD with the usual request settings. Startup waits up to 20 seconds for the resident before allowing requests while warm-up continues. Health reports the active model, or the preferred model before loading, and keeps `warm:false` until that model completes both startup passes and initializes the short live transcription window when supported. If the preferred model fails, the worker tries `small` on the same GPU before using the common transcription service. Requests share one inference worker. A timeout drops queued work and is checked between decoded segments. `fallback:false` disables the common service while keeping the local model reserve.

Production startup (`python -m boltagon_hoard` or `boltagon-hoard`) resolves the Hub address and passes an explicit `hub_client` to the app factory. On Windows the serving process starts at Above Normal CPU priority. Configure `BOLTAGON_CPU_PRIORITY` in the Hub's `launch_overrides.boltagon.env`. Set it to `normal` for Normal or `inherit` to keep the launcher's priority. The app can start if the OS refuses the change. Programmatic construction with `create_app(...)` or `ResidentSpeech.from_env(...)` defaults to `NO_HUB`. The resident reports `stt.state: "no_hub"` (sin Hub) when enabled, and skips GPU reservation, model load and startup warm-up. The common transcription service also requires a client. Each app sends both fallback transcription and cancellation to the injected client's Hub address with its own app token. Concurrent app instances do not share those credentials. The fallback starts one job on the explicit `funes` app and polls or cancels that same job. Audio without a resident or an explicit transcriber returns 503; text and session operations remain available. Tests can pass a `transcriber` or a `hub_client` double. A resident client double exposes `available` and `reserve(**options)`, which returns an unacquired lease.

An optional `person_id` selects the pronunciation dictionary for audio. The dictation session keeps the identifier supplied on opening. Raw speech and the shared file tool use the dictionary's written terms as transcription hints. Text already recognised or typed stays subject to the ordinary dictation rules.

## Family voice tools

The shared catalogue, MCP bridge and authenticated `POST /api/agent/<tool>` routes publish these tools alongside dictation, the phrase bank and the resident voice API. Direct transcription routes retain the `detail` error envelope. The direct synthesis route retains top-level `error` and `message`.

| Tool | Input | Result |
| --- | --- | --- |
| `transcribe_file` | Shared absolute `path`; `language`, `model`, `engine` (`auto`, `whisper`, `whistle`), `word_timestamps`, `initial_prompt`, `vad`, `wait_s` (0–150, default 0) | The Funes job ID, state, progress and engine. A completed job includes the transcript, duration, language, segments and any word timings from the engine. |
| `transcribe_status` | `job_id`, optional `wait_s` (0–150) | The existing job view. Empty text in a completed job is silence. A failed job retains its error and has `kind: "inference_failed"`. |
| `transcribe_cancel` | `job_id` | Requests cancellation. Repeated cancellation is safe and a terminal job retains its status. |
| `voice_tts` | `text`, optional `voice`, `lang`, `engine` and `speed` (0.5–2) | A readable shared WAV, its path and engine ID, plus the job receipt when the resident supplies one. |

File jobs and the rapid recognition fallback use the explicit `funes` app address. Initial submission happens once and returns its ID before any optional wait. If the wait fails, the last view carries `wait_error` and the existing ID. If the Hub connection closes after a submission may have been sent, `details.outcome_unknown` warns against resubmitting. The error identifies the provider and tool and carries any job or request ID received in full, even when the JSON is cut off in a later field. A connection refusal or DNS failure before sending reports `hub_down`. An explicit Hub report of an uncertain submission also keeps that warning. When the Hub reports a missing tool or stopped provider ambiguously, the app checks that provider's catalogue without resending the job. HTTP and MCP preserve typed errors such as `tool_missing`, `app_down`, `module_disabled` and `inference_failed`.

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

Session routes return `session_id`, `state`, `revision`, `expires_in_s`, `result`, and `undo_token`. Final turns merge their validated fields. A new ambiguity clears the previous spoken value of that field. Typed values hold until the user changes them, clears them, or explicitly rejects the field in a final turn. A provisional turn previews proposed values without advancing the revision. Stale concurrent writes return 409 `session_changed`. Sessions are in memory and expire after 15 minutes of inactivity. Cancellation can be undone within that window. The app handles questions, confirmation and application actions.

## Rules interface

Provide `boltagon_hoard.rules.understand(text, *, language, vocabulary, schema, context)`. The mapping contains `text` and may contain plain extracted `fields`, `evidence` per field, `ambiguities` per field, `operations`, `confidence`, `field_confidence`, diagnostic `warnings`, and `retracted_fields` for explicitly rejected properties, including those with a replacement. Boltagon checks the values and evidence. If rules omit evidence for a valid field, the quote is the complete raw utterance. Boltagon rejects an explicit quote missing from the original text. It infers missing and changed fields from session state and the declared schema.

The simulated transfer can declare `source_account_id`, `destination_account_id`, `destination_contact_id`, `destination_iban`, `amount_cents`, and `concept`. The banking app applies its exactly-one destination condition and confirms independently.


## Client calls

Python accepts audio bytes with a MIME type or a local file path. Session methods use the same result envelope as HTTP.

```python
from boltagon_hoard.client import DictationClient

with DictationClient() as boltagon:
    result = boltagon.understand_text("doscientos euros para Lucía", schema=app_schema)
    print(result["text_clean"])
```

The JavaScript module accepts a browser `Blob` for audio. Use the app's same-origin proxy as the base URL in an embedded page.

```js
import { DictationClient } from "./boltagon-client.js";

const boltagon = new DictationClient({ baseUrl: localProxy });
const result = await boltagon.understandAudio(recording, { schema: appSchema });
if (result.is_final) updateForm(result.fields, result.missing);
```


## Adaptive end of turn / Corte adaptativo

`POST /api/dictation/end-turn` and the read-only `dictation_end_turn` tool take a nonempty partial `text`, `dialogue` (`open`, `slots` or `confirm`) and the usual dictation version, language, vocabulary, schema and context. Set `context.field` to the field the caller is asking for and pass known contacts and accounts. The reply contains `decision`, `silence_ms`, `reason` and an optional `interpretation`. A validated complete order, cancellation or unambiguous expected value can use 650 ms. An affirmative response in the confirmation phase uses 1500 ms so a correction can follow. The caller should verify an authorizing confirmation against the final recording. Incomplete, unknown or open text uses 1650 ms. A bare negative in a confirmation can introduce a correction and uses the longer window.

An included interpretation always has `is_final:false`. The caller must discard it if speech resumes, the dialogue changes or the snapshot becomes stale. Reuse it only when capture has confirmed the same utterance. An acoustic pause cannot disambiguate every grammatically complete prefix. The application still owns confirmation, execution and undo. Boltagon keeps this operation stateless and runs local rules with zero rewrite time.

El calentamiento del residente usa detección automática de idioma. Primero ejecuta la decodificación con audio sintético sin VAD y luego inicializa el VAD. `/api/health` mantiene `stt.warm:false` hasta que el mismo modelo termina los dos pases y prepara la ventana corta de transcripción en vivo, si la admite. Si se agota la espera inicial del servidor y el residente sigue calentando, la transcripción devuelve `resident_prewarming` como motivo inmediatamente. La reserva configurada puede atender el turno mientras el residente acaba de arrancar. Con `fallback:false` se devuelve 503 y el cliente conserva el control de su propia reserva.

The root manifest retains cyrano as its compatibility identity so older Hub releases still apply the installed cyrano launch profile. The manifest also declares boltagon as its canonical identity for Hub releases that support the transition. The service continues to accept both module and environment names.
