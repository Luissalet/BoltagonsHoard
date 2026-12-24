# Boltagon's Hoard

[Español](README.es.md)

![Boltagon's Hoard](app-icon.png)

## What it is

Boltagon is a local voice service for applications. It transcribes audio, interprets typed or spoken dictation, and turns text into speech. Its Python package is `boltagon_hoard`. The manifest declares `cyrano` as its ID and `boltagon` as its canonical ID.

## What it does

- **Dictate.** The home page takes dictation continuously: it finds the pauses, shows partial text, cleans hesitations and repeated starts, applies corrections said aloud and spoken layout, and follows orders such as «cambia A por B» or «borra eso». The finished text is copied to the clipboard and kept with its audio. The same note can be turned into polished text, a message, an email, a task list or a summary with the family's text model. Names and terms, the pause that closes a phrase and automatic copying are saved as settings.
- **Taking what is said to its place.** A note can end with its destination: "add it to the shopping list", "save it as a task", "send it to Kafka". The order is matched to what [each installed app declares that it receives](docs/DESTINATIONS.md), the note is kept without it and lands in that app. When two apps fit, it asks and remembers the one chosen; when none does, the words stay in the note. Transcripts and readings offer the same destinations and show what has already come out of them.
- **Transcripts.** Recordings and dictations are kept in a searchable library as timed phrases. A recording of any length is transcribed on the resident recogniser in windows cut at silence, and gives way while somebody is dictating. Each phrase can be played, corrected, given a speaker, joined, split or recognised again without losing its times, and every change can be undone. The sound is drawn as a wave with a track for each voice: pressing it goes there, buttons step from phrase to phrase and the speed can be chosen. Transcripts export as SRT or WebVTT subtitles, text, Markdown or JSON phrases, and can be sent to Talos as meeting minutes or to an Atlas project with the recording. An agent can propose corrections instead of making them: each one shows in its phrase, speaker or title, to keep or discard one by one and to undo. A corrected word keeps the times of the words around it.
- **Who is speaking.** It tells the voices of a call apart while it lasts, and those of a whole recording, without a graphics card, and says who said each phrase even when people change in the middle. Somebody named once is recognised later, always with how far to trust it. Voice prints stay on this computer, are listed and can be deleted ([how it works and measures](docs/SPEAKERS.md)).
- **Transcription.** Recognises speech from an upload or a local audio file. [Live transcription](docs/SPEECH-STREAM.md) accepts PCM or WebM/Opus over WebSocket and returns partial transcripts and finals while the connection stays open. The caller can pass a language and vocabulary hints. In **Try it**, choose **Audio** and **Show word timings** to review confidence and play from a word. The API and MCP accept `word_timestamps: true` for these intervals. The resident recogniser uses local models and can fall back to family transcription through the Hub. The response reports which route handled the audio. The resident recogniser sends identical initial prompts and vocabulary hints to the decoder as vocabulary hints only.
- **Without a graphics card.** [Recognises speech on the processor](docs/PROCESSOR-SPEECH.md) in 25 languages when the card is missing, busy or still loading, on Windows and on Linux x86-64 or ARM64. Names in the vocabulary are favoured. A recording can be sent whole and come back in timed phrases, and a page can send a spoken turn in pieces over HTTP and see its text grow.
- **Dictation.** Cleans up dictated text and can interpret Spanish (Spain) corrections and editing commands. When the caller supplies a schema, Boltagon returns validated field values with quotes from the original utterance, plus missing or ambiguous fields. A separate tool suggests when to end a turn from a partial transcript. With a supplied draft, it can also [propose wording changes](docs/rewrite.md) through the Hub.
- **Dictation sessions.** Accumulate fields over several turns, including provisional results, typed corrections, cancellation and undo of the last change.
- **Text to speech.** Queues speech, streams PCM audio as it becomes available, and returns the completed WAV. It reuses cached phrases and can pause or release its voice worker while dictation remains available. The synthesis engine is configurable. Optional [lip sync](docs/VOICE.md#lip-sync) estimates mouth shapes from local phonemes and the generated audio. In **Try it**, select **Include lip sync** to follow and replay each gesture.
- **Reading with a cast.** Reads a chapter phrase by phrase with a narrator and a voice per character. It has a [catalogue of reading voices](docs/READING.md) with sex, age and character, suggests a cast from the character cards, speaks phrases ahead and keeps them by text and voice, and joins a chapter as WAV, MP3, M4B or Opus with marks and subtitles. The voices run on the processor, or on the resident engine with the same cast.
- **Listen.** Reads any text or document aloud (text, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB or PPTX) and keeps it in a [listening library](docs/LISTENING.md). Headings become chapters, the page follows each phrase and remembers the place, and playback can start before the whole text is ready. Changing the text or the voice only speaks the sentences that changed. Readings download as MP3, M4A, M4B with chapters, Opus, WAV or subtitles.
- **The list to listen to.** One list for the whole family, in order: saved pages, chapters, documents and recordings, picked on the page itself, from any app or by sharing a link with the Hub of the phone. It chooses what fits in the time there is, prepares the sound while the machine is free and says if it will not be ready in time. The [player](docs/LISTENING.md) shows the sentence that sounds and what is not read, keeps a mark in its place, goes on where another device left off and works on a phone without a connection.
- **Keys and drag.** Recordings dropped anywhere on the transcripts are added; a text or document dropped on the new-reading box is read, and Ctrl Enter reads what is pasted. The list to listen to reorders by dragging or with Alt and the arrows. R plays or pauses; on a reading, the arrows move by phrase, with Shift by paragraph, and M marks the place.
- **Voices of characters.** Choose a character of a world of the family and get the voice that fits their card (how they sound, temper, sex and age at that point of the story), unlike the others'. The voice remembers which moment it is of, and says when a later chapter leaves it behind. Details in [voices of characters](docs/CHARACTER-VOICES.md).
- **Materials.** Declares transcripts and readings for the family, with their sound, subtitles and text, and accepts recordings, texts and documents from any other app.
- **Speech preparation and voice profiles.** Normalises text for speech in Spanish (Spain) and English, including amounts, dates, times and units. [Speech preparation](docs/SPEECH-NORMALIZATION.md) supports explicit pronunciations, timed pauses and per-person dictionaries. The [**Try it** page](docs/PROBAR.md) lets you test dictation and voice, run the phrase bank, and check recording levels, noise and transcript. Guided recording can prepare local profiles from synthetic samples or your own recordings, with explicit consent and per-app grants.

## Local personalization

With `BOLTAGON_LEARNING_DIR` set, the resident Whisper Large V3 Turbo decoder reads the active revision at request boundaries. It reloads under the same reservation policy and recovers the base model on failure. Recognizer health reports `personalized` or `personalization_error`. The Qwen3-TTS adapter retains the reference audio and replaces the speaker vector only for its authorized profile. Each revision has a separate cache. Other profiles and the default voice keep their own settings.

Hyde Studio schedules the isolated `boltagon_hoard/training_worker.py` process. It uses a local environment with CUDA PyTorch, torchaudio, Transformers, SoundFile, Qwen3-TTS and speech recognition dependencies. Whisper adapts the last decoder layer’s query and value projections. Evaluation compares the converted CTranslate2 model against the base and active revision by word error rate. Voice adaptation fits a regularized speaker vector and compares cosine distance on held-out takes. It does not measure naturalness or change synthesis weights. Both original models remain intact.

## Limits

- Destinations need the Hub, which makes the conversion. Adding something to one particular thing of another app, such as a chapter, is done from that app or by dragging.
- The calling application handles dialogue, confirmation and any action taken with the proposed fields.
- Synchronous transcription and dictation reject audio longer than 30 seconds when its duration can be determined. When the duration is unknown, the request proceeds to recognition. This can happen when the audio format needs the optional decoder and it is unavailable. For longer recordings use the transcript library, or submit a `transcribe_file` job and follow it with `transcribe_status` when the result does not have to be kept. Both use the resident recogniser; a file job goes to the family's shared service when the resident is unavailable.
- The dictation rules are designed for Spanish (Spain). Resident speech synthesis supports Spanish (Spain) and English. The `voice_tts` gateway can route requests outside the resident's capabilities to a family provider through the Hub.
- Recognition on the graphics card and GPU synthesis require local model weights, a compatible runtime and Hub GPU admission. Recognition on the processor needs its own model, fetched once. Custom profiles require a compatible synthesis engine, a per-app grant and a conversation ID.
- A transcript has the address `hoard://boltagon/transcript/{id}`, with an optional `phrase:{key}` or `ms:{time}` locator. Dictation sessions opened by other apps live in memory for 15 minutes, and a one-turn transcription is returned without being stored. Deleted transcripts can be restored for 30 days.

## Run

Open **Boltagon's Hoard** on demand from Hoard Hub. Use **Try it** (`/probar`) to open the browser tools. The home and test pages are available in Spanish (Spain) and English. The default local address is `http://127.0.0.1:5253`.

It needs Python 3.11 or later:

Windows:

```powershell
git clone https://github.com/Luissalet/BoltagonsHoard.git
cd BoltagonsHoard
python -m venv .venv
.venv\Scripts\python -m pip install .
.venv\Scripts\python -m boltagon_hoard   # http://127.0.0.1:5253
```

Linux and macOS:

```sh
git clone https://github.com/Luissalet/BoltagonsHoard.git
cd BoltagonsHoard
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m boltagon_hoard   # http://127.0.0.1:5253
```

The default data directory is `data/`. Use `BOLTAGON_DATA_DIR` and `BOLTAGON_PORT`, or `--data-dir` and `--port`, to select a different directory and preferred port. Set `HOARD_HUB_URL` to use a different Hub address. Install `".[speech]"` in place of `.` for the resident recogniser, or `".[processor]"` to work without a graphics card. The [agent setup](FAUSTUS.md) covers recogniser configuration and model locations. The [voice guide](docs/VOICE.md) covers the separate synthesis runtime, weights and reference voice. Set `BOLTAGON_TTS_ENGINE=off` to disable resident synthesis while keeping dictation available.

## Connection with Faustus and Hoard Hub

The Faustus copilot is available when the service is configured to use the Hub. Set `HOARD_COPILOT=0` to disable the launcher.

The plugin manifest registers the service and its stdio MCP bridge, `mcp_server.py`. The bridge connects to a running instance without starting it. Set `BOLTAGON_URL` to override the service address. When the service uses its default `<data>/mcp-token` file, match its `BOLTAGON_DATA_DIR` in the bridge. If the service sets `BOLTAGON_TOKEN_FILE`, configure the same file path in the bridge.

| Group | MCP tools |
| --- | --- |
| Transcription | `audio_capabilities`, `speech_models`, `speech_transcribe`, `transcribe_file`, `transcribe_status`, `transcribe_cancel` |
| Transcripts | `transcript_create`, `transcript_list`, `transcript_get`, `transcript_edit`, `transcript_export`, `transcript_send`, `timed_transcript`, `family_delivery_get` |
| Who is speaking | `speakers_separate`, `speakers_get`, `speakers_name`, `speakers_people`, `speakers_forget`, `transcript_voices` |
| Dictation | `dictation_understand`, `dictation_compose`, `dictation_audio`, `dictation_end_turn`, `dictation_phrase_bank` |
| Destinations | `dictation_destinations`, `dictation_destination`, `dictation_deliver`, `dictation_delivery` |
| Sessions | `dictation_session_open`, `dictation_session_get`, `dictation_session_turn`, `dictation_session_fix`, `dictation_session_cancel`, `dictation_session_undo` |
| Speech and pronunciation | `speech_normalize`, `voice_speak`, `voice_tts`, `voice_status`, `voice_cancel`, `voice_power`, `pronunciation_read`, `pronunciation_replace`, `pronunciation_undo` |
| Reading with a cast | `reading_voices`, `reading_cast_suggest`, `reading_prepare`, `reading_status`, `reading_forget`, `reading_export`, `reading_export_status`, `reading_export_cancel` |
| Listening library | `listening_add`, `listening_queue`, `listening_arrange`, `listening_mark`, `listening_create`, `listening_list`, `listening_get`, `listening_edit`, `listening_export` |
| Voices of characters | `voice_from_character`, `character_voices`, `character_voice_edit`, `character_voice_say` |
| Voice profiles | `voice_profile_check_take`, `voice_profile_create`, `voice_profile_list`, `voice_profile_test`, `voice_profile_delete`, `voice_detect_provenance` |

Use `boltagon_hoard.client.DictationClient` from Python or `/boltagon-client.js` from a web app. For streaming playback, use `/boltagon-voice.js`. For direct calls from another local browser origin, list the exact origin in `BOLTAGON_WEB_ORIGINS`.

Use `POST /api/dictation/understand` for one turn and `GET /api/health` for service, recogniser and voice status. `GET /.well-known/audio-capabilities.json` describes supported audio formats and limits for `POST /v1/audio/transcriptions` and `POST /v1/audio/speech`. See the [dictation contract](docs/CONTRACT.md), [audio compatibility routes](docs/AUDIO-COMPATIBILITY.md) and [voice profile guide](docs/VOICE-PROFILES.md).

## Project layout

- `boltagon_hoard/` contains the service, clients, dictation rules, audio workers and browser pages.
- `docs/` contains the API contracts. `tests/` contains the test suite, and the `dev` extra installs the test runner.

## Licence

[MIT](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md).

## Central memory

The manifest's `x-knowledge` block declares central-memory writes (none) and events available for indexing (none).
