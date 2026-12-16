# Transcript library

The library lives in `<data>/transcripts`: `transcripts.sqlite3` holds phrases, revisions and deliveries, and `media/` the uploaded recordings. A recording added by `path` is read where it is. Open `/#/transcripciones` to review it, or `/#/t/{id}?phrase={key}` for one phrase.

## Phrases

A phrase is `{key, start_ms, end_ms, text, speaker?, language, words}`. Times are milliseconds from the start of the original recording, also when only an interval was transcribed. Correcting a phrase keeps its interval; splitting it uses the time of the word when the words are still aligned and the share of the text otherwise. Each accepted change increases `revision` and can be undone.

## HTTP

| Route | Use |
| --- | --- |
| `GET /api/transcripts?query=&limit=&offset=` | List and search titles, phrases and final texts |
| `POST /api/transcripts` | Add a recording by `path`, finished `segments`, or a `document` |
| `POST /api/transcripts/upload?name=&language=&title=&vocabulary=` | Send the bytes of a recording as the request body |
| `GET`, `PATCH`, `DELETE /api/transcripts/{id}` | Read, change `title` or `document`, delete |
| `GET /api/transcripts/{id}/media` | The recording, with byte ranges |
| `GET /api/transcripts/{id}/export?format=srt` | `srt`, `vtt`, `txt`, `md` or `json` |
| `PUT /api/transcripts/{id}/segments` | Replace every phrase |
| `PATCH`, `DELETE /api/transcripts/{id}/segments/{key}` | Correct or remove one phrase |
| `POST /api/transcripts/{id}/segments/{key}/{merge,split,recognise}` | Join with the next, cut before `word`, or propose a new reading in `language` |
| `POST /api/transcripts/{id}/{replace,undo,retry,cancel,restore,send}` | Replace a name everywhere, undo, transcribe again, stop, recover, or send |
| `GET`, `PUT /api/dictation/preferences` | Language, vocabulary, pause, orders and automatic copying of the dictation page |
| `POST /api/dictation/compose` | Turn a note into `clean`, `message`, `email`, `list` or `brief` |

## Long recordings

The resident recogniser receives windows of up to 24 seconds, cut at the quietest point, through its usual single worker. A live turn pauses the library until two seconds after the last audio. `transcribe_file` uses the same path and keeps its answer in memory for an hour; it goes to the family's shared service when the resident is unavailable or the caller names another engine or model.

## Family handoffs

`timed_transcript` takes the v1 envelope with `payload: {audio: Asset, language, start_ms, end_ms}`. Boltagon downloads that revision from Atlas, checks its size and digest, and files `{language, media, segments}` as `application/json` in the request's project. Poll `family_delivery_get` while the answer is `pending`. The same request returns the same receipt, and different arguments under one `request_id` answer `request_mismatch`.

`transcript_send` with `target: "minutes"` calls `minutes_from_segments` in Talos with the phrases, language, title and, when a project is chosen, the registered recording. `target: "atlas"` files the recording and its JSON phrases. A closed destination is opened through the Hub.
