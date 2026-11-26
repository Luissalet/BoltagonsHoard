# Cyrano dictation v0

HTTP endpoint **POST /api/dictation/understand**. Send JSON with `version: "cyrano.dictation/v0"` and exactly one of `text` or `audio`. Both forms return the same [response schema](dictation-v0.schema.json). See the [request schema](dictation-v0.request.schema.json).

```json
{
  "version": "cyrano.dictation/v0",
  "text": "doscientos euros para Lucía",
  "language": "es-ES",
  "vocabulary": ["Lucía"],
  "schema": {
    "type": "object",
    "properties": {
      "amount_cents": {"type": "integer", "minimum": 1},
      "destination_contact_id": {"type": "string", "enum": ["lucia"]},
      "concept": {"type": "string", "minLength": 1}
    },
    "required": ["amount_cents", "destination_contact_id", "concept"]
  },
  "context": {"field": "auto", "contacts": [{"id": "lucia", "name": "Lucía"}]}
}
```

Example result with a rules engine that resolves the amount and contact:

```json
{
  "version": "cyrano.dictation/v0",
  "text": "200 euros para Lucía.",
  "operations": [],
  "fields": {"amount_cents": 20000, "destination_contact_id": "lucia"},
  "missing": ["concept"],
  "confidence": null,
  "timings_ms": {"transcription": null, "rules": 1.2, "total": 1.6},
  "warnings": []
}
```

- `audio` carries `{"mime_type":"audio/webm","data_base64":"..."}`, with plain base64 and up to 12 MiB decoded. The common transcription service supplies the text. A 503 with `detail.code: "transcription_unavailable"` leaves the caller able to use the text path. Validation failures return 422.
- `language` defaults to `es-ES`. Vocabulary gives recognition hints. `context` is caller-supplied context, including optional `contacts` and `accounts` records with `id` and `name`, and `field: "auto" | "amount" | "destination" | "concept" | "source"`.
- `schema` describes the desired top-level object with JSON Schema 2020-12. Only declared properties with valid values are returned. `missing` lists absent names from top-level `required` in declaration order. The caller applies cross-field constraints and decides when to ask for clarification. Omitted `schema` requests clean text only.
- `operations` describe edits to `context.draft`. Each is `{"op":"replace","start":0,"end":3,"text":"..."}`, with half-open Unicode code point offsets into the original draft. V0 accepts an empty operations list and leaves edit commands to a later release.
- `confidence` is a number from 0 to 1 when the engine can supply an estimate, otherwise null. `warnings` contains machine-readable codes. `timings_ms` records wall time for transcription, rules and the full request. Text requests use null for transcription.
- The same request can be repeated. It does not write a draft, retain audio, confirm a transfer or perform another application action. Clients own their dialogue state and confirmation.

## Rules integration

Provide `cyrano_hoard.rules.understand(text, *, language, vocabulary, schema, context)` returning a mapping with `text` and optional `fields`, `operations`, `confidence`, `warnings`. The service adds the version, validates extracted values, and computes missing fields and timings. For the transfer profile the app can declare `source_account_id`, `destination_account_id`, `destination_contact_id`, `destination_iban`, `amount_cents` and `concept`. Ambiguous contact matches leave the destination unset and can emit a warning.
