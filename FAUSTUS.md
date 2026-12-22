# Boltagon's Hoard for agents

The Hub discovers `faustus-plugin.json` and resolves the local app and its stdio bridge. Open the app through the Hub on demand. Connecting to MCP leaves the app stopped until you open it. The normal local port is `5253`. The app uses `BOLTAGON_PORT`, `BOLTAGON_DATA_DIR` and `HOARD_HUB_URL`. The bridge uses `BOLTAGON_URL` and reads `mcp-token` in `BOLTAGON_DATA_DIR`. Set `BOLTAGON_TOKEN_FILE` in both processes to use a separate token file. If only the Hub launch override sets the data directory or token, pass the same absolute paths to the independent MCP connection. For standalone development, run the package entry point `boltagon-hoard` with the approved hidden launcher. Existing `CYRANO_*` variables are accepted with a log warning when the matching `BOLTAGON_*` variable is absent. On Windows the service defaults to Above Normal CPU priority. Set `BOLTAGON_CPU_PRIORITY` to `normal` or `inherit` in `launch_overrides.boltagon.env`.

| Tool | Use |
|---|---|
| `pronunciation_read` | Read a person's pronunciation dictionary and its revision |
| `pronunciation_replace` | Save that person's terms with the expected revision and return an undo action |
| `pronunciation_undo` | Restore the dictionary from the last change's undo receipt |
| `audio_capabilities` | Read the [audio capabilities document](docs/AUDIO-COMPATIBILITY.md) with local URLs, engines, languages, voices and limits |
| `speech_normalize` | Prepare text for speech in Spanish (Spain) or English using the read-only [speech normalization contract](docs/SPEECH-NORMALIZATION.md) |
| `speech_models` | What recognises speech, speaks and tells voices apart without a graphics card. `install` (`recognise`, `speak` or `speakers`) fetches one in the background; ask again for its progress. |
| `speech_transcribe` | Transcribe uploaded audio or an absolute path. Pass `word_timestamps: true` for `words` with estimated `start` and `end` in original audio seconds, `word` and optional confidence `probability`. |
| `transcribe_file` / `transcribe_status` / `transcribe_cancel` | Queue, follow or cancel a file transcription by job ID |
| `transcript_create` | Keep a local recording (`path`), existing phrases or a text, and transcribe it with phrase times. `start_ms` and `end_ms` limit the interval; times are always those of the original |
| `transcript_list` / `transcript_get` | Search the library and read phrases, speakers, final text and deliveries. `words: true` adds word intervals |
| `transcript_edit` | `edit`, `merge`, `split`, `remove` or `recognise` a phrase by `key`; `replace` a name everywhere; `rename`, `undo`, `retry`, `cancel`, `delete` and `restore`. Pass `revision` to detect a concurrent change |
| `proposal_open` / `proposal_add` / `proposal_ready` / `proposal_list` / `proposal_get` / `proposal_decide` / `proposal_undo` | Work on a transcript as a [proposal](docs/TRANSCRIPT-PROPOSALS.md): after `proposal_open`, `transcript_edit` keeps its corrections apart and reads show them, until the person keeps or discards each one |
| `transcript_export` | Return SRT, WebVTT, text, Markdown or JSON phrases |
| `transcript_send` | `target: "minutes"` sends the phrases to Talos; `target: "atlas"` files the recording and its phrases in `project_id` |
| `timed_transcript` / `family_delivery_get` | Family handoff v1: transcribe an interval of an Atlas recording and file `{language, media, segments}` as JSON in the project. The same `request_id` returns the same receipt |
| `dictation_compose` | Turn a note into polished text (`clean`), `message`, `email`, `list` or `brief` with the family's text model |
| `dictation_destinations` | List the [apps and things](docs/DESTINATIONS.md) that a text, or a kept transcript by `transcript_id`, can become now, and what was already made from it |
| `dictation_destination` | Understand the order at the end of a note ("apúntalo como tarea", "send it to Kafka"): the note without it and the app it means. Sends nothing |
| `dictation_deliver` / `dictation_delivery` | Take `text` or `transcript_id` to another app. Say where in `to` with plain words, pass a `route`, or let the text end with its own order; then follow it by `id` |
| `voice_tts` | Synthesize to a shared WAV. Requests outside the resident's language, engine or voice support go to Prospero |
| `voice_speak` | Queue speech or wait for a WAV. When `voice_status` advertises `lip_sync`, pass `lip_sync: true` to request [mouth shapes at absolute PCM frames](docs/VOICE.md#lip-sync). Optional phrase direction and short voice demos depend on the engine. |
| `voice_status` | Read resident voice health or the status of a job |
| `voice_cancel` | Cancel queued or running speech with its undo token |
| `reading_voices` / `reading_cast_suggest` | List the [voices for reading with a cast](docs/READING.md), or get a different voice per character from sex, age and personality as written in their cards |
| `voice_from_character` | Give a character of a world [a voice of their own](docs/CHARACTER-VOICES.md) from their card (`character`, as `character/json`) and its address (`source`). It is kept with the moment of the story it is of |
| `character_voices` / `character_voice_edit` / `character_voice_say` | List those voices, change one (voice, pace, delivery, sample), delete or restore it, or say a phrase with it and get the WAV |
| `reading_prepare` / `reading_status` / `reading_forget` | Speak phrases ahead with `voice`, `delivery` and `session`. The result has a `clip` id per phrase, kept by text and voice |
| `reading_export` / `reading_export_status` / `reading_export_cancel` | Join a chapter as WAV, MP3, M4B or Opus with SRT, labels and phrase times |
| `listening_add` / `listening_queue` / `listening_arrange` | The [list to listen to](docs/LISTENING.md): put on it a thing of any app (`uri`), a page (`url`), a text or a file; see it in order, with when it will be ready and, with `minutes`, what fits; reorder it, take things off or say by when it is needed |
| `listening_mark` | Keep the sentence that sounds at a moment. It goes to its place: a highlight in Links, or the memory with its address |
| `listening_create` | Read a `text` (plain or Markdown) or a document `path` aloud and keep it to listen. Headings become chapters. `voice` takes an id from `reading_voices`, and `source` keeps the address it came from |
| `listening_list` / `listening_get` | Search the readings, follow one (`state`, `done`, `total`) and get its chapters, place and audio path. `lines: true` adds every phrase with its time |
| `listening_edit` | Change `title`, `text`, `voice`, `speed` or `position_ms`, or pass `action` to retry, cancel, delete or restore. Only the sentences that change are spoken again |
| `listening_export` | Get a reading as MP3, M4B with chapters, Opus, WAV, SRT, Markdown or text |
| `voice_profile_check_take` | Check and preview a take, with optional channel or solo intervals and noise reduction |
| `voice_profile_create` | Save synthetic or self-recorded references, consent and per-app grants |
| `voice_profile_list` | List profiles visible to supplied grants |
| `voice_profile_test` | Render a sample in one granted voice for the conversation |
| `voice_profile_delete` | Erase a profile and its own cache with the creation undo token |
| `voice_detect_provenance` | Check a WAV for the profile audio mark |
| `voice_power` | Pause voice and release its child, or resume it. The result supplies the reverse argument |
| `dictation_understand` | Clean typed text and extract fields using the supplied schema |
| `dictation_end_turn` | Choose a pause for a partial transcript using dialogue context and local rules |
| `dictation_phrase_bank` | Read test phrases and expected dictation results |
| `dictation_audio` | Transcribe an absolute path on the same machine and extract fields |
| `dictation_session_open` / `dictation_session_get` | Open or inspect incremental dictation |
| `dictation_session_turn` | Add text or a local audio file. Use `is_final:false` for a provisional result |
| `dictation_session_fix` | Set or clear manually entered fields |
| `dictation_session_cancel` / `dictation_session_undo` | Cancel or restore the latest state using its undo token |

Session writes return a revision and undo token. Local file tools leave the original file in place. Audio recognition uses the resident engine on GPU 1 and falls back to the explicit Funes provider through the Hub. Both use the calling app's language and vocabulary. Handle an unavailable transcription service by switching to text. For applications that support actions, treat Boltagon fields as proposals. The application owns its dialogue, confirmation and execution.

The resident engine obtains a renewable lease on GPU 1 and initializes both decoding and VAD at startup. It uses synthetic audio and completes its first decode before reporting `warm:true`. Free and structured dictation also warm their local rules. A schema selects local extraction unless the caller explicitly requests a command through `context.edit_mode: "command"`. Speech results expose the actual route, resident model and GPU, fallback reason and per-stage times. The HTTP `Server-Timing` metric `boltagon` measures the app's portion of the request. The default order is `large-v3-turbo`, then `small`, then family transcription. Only one model is resident at a time. Set `BOLTAGON_STT_PREWARM=0` for lazy loading or `BOLTAGON_STT_ENABLED=0` for family transcription. `BOLTAGON_STT_GPU` accepts index `1`. Leave `CUDA_VISIBLE_DEVICES` unset or preserve native ordinal 1 with the mapping starting at `0,1`. A one-device mask such as `1` would remap it to ordinal 0 and is rejected.

When the card is not ready, `parakeet-tdt-0.6b-ultra` recognises on the processor with the same tools and routes ([details](docs/PROCESSOR-SPEECH.md)). `BOLTAGON_STT_ENGINE` accepts `auto`, `cpu` and `gpu`. `/api/health` reports it in `stt_processor`; `not_installed` means that `python -m boltagon_hoard.speech_models` has not been run.

Who is speaking: `transcript_voices` tells the voices of a kept transcript apart and names them; `speakers_separate` takes a recording (and optionally its phrases, to know who says each), `speakers_name` says who a voice is for the whole conversation, `speakers_people` and `speakers_forget` list and delete known voices. A live call goes through the WebSocket `/api/speech/speakers/stream`. A name nobody has confirmed comes with `confidence`: say it as a doubt ([details and measures](docs/SPEAKERS.md)).

`BOLTAGON_STT_MODEL` and `BOLTAGON_STT_FALLBACK_MODEL` select a cached model name or a local model path. `BOLTAGON_STT_MODEL_DIR` selects their cache directory, which defaults to `<data>/models/whisper`. Provision both weights in the app's data directory; server startup uses local files. The `speech` extra pins faster-whisper, CTranslate2, PyAV and the Windows CUDA libraries. The app registers CUDA wheel DLL directories before importing the recognizer and uses float16.

`GET /api/health` reports the resident recognizer under `stt`. A queued GPU reservation with verified inventory reports `state: "unavailable"` and `reason: "gpu_busy"`. An explicit CUDA allocation failure reports `reason: "gpu_memory_pressure"`. A request timeout on a loaded resident reports `state: "degraded"` with the timeout reason. A successful resident decode restores `ready` and clears the reason. Common transcription can still succeed while the resident is unavailable. The health read starts no work and leaves the `tts` diagnostics independent. The Probar page labels transcription and voice states in the page language and shows a warning with the available reason for reduced performance or an unavailable engine.

For incremental recognition, open the [speech WebSocket](docs/SPEECH-STREAM.md) at `/api/speech/stream`. Send PCM or WebM/Opus as it arrives and use the final for each utterance as its confirmed transcript. Send `end_input` to receive the session final before closing the connection.

Text to speech uses `cyrano.voice/v0`. Call `voice_speak` with `text`, `lang`, `voice` and `speed`, then poll `voice_status` with the returned `job_id` or read `stream_url` as audio becomes available. The player controls its startup buffer. A completed default job returns a local WAV path. A profile job returns a protected WAV URL. Qwen3-TTS 0.6B is the default and warms up at startup. Set `BOLTAGON_TTS_ENGINE=voxcpm2` for the alternative or `off` to disable synthesis. GPU inference runs in an owned child under `BOLTAGON_TTS_PYTHON` while dictation and transcription keep the service interpreter. `voice_status` exposes the child PID and sampled memory. `voice_power` with `{"paused":true}` releases that process and `{"paused":false}` restores the configured startup policy. A supplied conversation ID pins its first voice. A client can require marked profile audio by sending `require_watermark: true` with its profile grant. Use `voice_detect_provenance` to check the delivered WAV. Custom voice profiles require a conversation ID and a per-app grant. Speech preparation precedes chunking and caching. See [voice profiles](docs/VOICE-PROFILES.md). With a GPU engine configured and no injected Hub client, voice reports `no_hub`. The CPU test double generates tones or silence in-process. See the [voice contract](docs/VOICE.md).

The voice engine sets a five-minute expiry for the single resident personal prompt after its last reply. It checks expiry and reference changes every five seconds, allowing a reply using that prompt to finish. Each prompt uses a content-addressed WAV in the profile’s own cache. Opening a copy reconciles leftover cache WAVs and temporary files within that profile, leaving live copies available to synthesis. The worker retries blocked deletions during idle maintenance and when it closes. After a forced exit, reopening the profile recovers its leftover files.

An error with `outcome_unknown` means submission might have reached the provider. The client keeps complete IDs it can read from a truncated Hub reply, including after an HTTP error status. Use the returned provider and any available job or request ID to check its state before resubmitting.

Family pieces: `x-family.open` resolves `hoard://boltagon/transcript/{id}` (locators `phrase:{key}` and `ms:{time}`) to the review page and `hoard://boltagon/reading/{id}` (locator `ms:{time}`) and `hoard://boltagon/voice/{id}` to the listening page, and `x-family.handoffs` declares `timed_transcript`. `x-family.materials` declares both as things: transcripts export Markdown, text, SRT, WebVTT and their recording; readings export audio, subtitles and text. Boltagon accepts any recording (`transcript_create`), text or document (`listening_create`). Dictation sessions of other apps stay in memory for 15 minutes.

See the [dictation contract](docs/CONTRACT.md) for the result, exact field validation and HTTP integration.
