# Voice profiles / Perfiles de voz

## Castellano

En **Probar → Grabación guiada**, carga un WAV sintético por lectura. Puedes reproducir la toma junto a los medidores de voz y ruido. **Comprobar toma** rechaza la saturación, el silencio, el ruido sostenido y un texto que no coincida. La transcripción usa el motor local en castellano, sin el texto del guion como pista. Tras aceptar las tres lecturas, indica quién consiente, el uso autorizado y qué aplicaciones podrán acceder. El reloj del servidor registra cuándo se concedió el consentimiento.

El perfil combina hasta seis clips de una misma voz con sus transcripciones. Qwen3-TTS 0,6B recibe el WAV combinado y el texto de referencia. La aplicación guarda los ficheros bajo `data/voice-profiles/<profile_id>/`. **Borrar perfil y audio** revoca el permiso, cancela la síntesis de ese perfil y elimina su referencia, consentimiento y caché WAV. Si el borrado queda pendiente o falla, usa el mismo token, incluso tras reiniciar. La concesión queda revocada mientras se completa la limpieza. Si el perfil y todos sus ficheros ya han desaparecido, la repetición confirma el borrado. El borrado no alcanza copias de audio que alguien ya haya descargado.

El almacén de perfiles es privado, incluidas las referencias y los WAV de caché. La transcripción y el dictado genéricos rechazan sus rutas con `profile_private_audio`. El audio generado se obtiene mediante la API de trabajos de voz con el permiso correspondiente. La síntesis de perfiles usa el proceso hijo de Qwen, que recibe el WAV y su transcripción para la inferencia.

## English

In **Try it → Guided recording**, load a synthetic WAV for each reading. Play it back alongside the voice and noise meters. **Check take** rejects clipping, silence, sustained background noise and a transcript mismatch. The local recogniser transcribes Spanish without the reading script as a hint. After accepting the three recordings, enter who grants consent, the permitted purpose and any apps that may use the voice. The server records the consent timestamp.

Qwen3-TTS 0.6B conditions on a single joined reference and its transcript, made from up to six clips of the same voice. The app stores the profile beneath `data/voice-profiles/<profile_id>/`. **Delete profile and audio** revokes access, cancels that profile's synthesis and erases its reference, consent record and cached WAVs. If deletion is pending or fails, retry with the same token, even after restarting. Grants stay revoked while cleanup finishes. If the profile and its files are already gone, a repeat succeeds. Copies already downloaded by a caller are outside the profile store.

The profile store is private, including references and cached WAVs. Generic file transcription and dictation refuse these paths with `profile_private_audio`. Retrieve generated audio from the voice job API with the grant. Profile synthesis uses the Qwen child process, which receives the reference WAV and transcript for inference.

## HTTP y MCP / HTTP and MCP

Every profile request and response uses `cyrano.voice-profile/v1`. The four agent tools use the same request fields as the HTTP routes. The local voice service continues to use `cyrano.voice/v0` for synthesis jobs. Errors carry a stable `code`, an English `message` and `details.message_es`.

| MCP | HTTP | Inputs / Entradas |
| --- | --- | --- |
| `voice_profile_create` | `POST /api/voice/profiles/create` | `name`, `clips[]`, `consent`, optional `language`, `allowed_apps[]` and `guided` |
| `voice_profile_list` | `POST /api/voice/profiles/list` | `grants[]` |
| `voice_profile_test` | `POST /api/voice/profiles/test` | `profile` grant, `conversation_id`, `text`, optional `lang` and `wait` |
| `voice_profile_delete` | `POST /api/voice/profiles/delete` | `profile_id` and the creation `undo_token` |
| | `GET /api/voice/profiles/guide` | Versioned guide, with Spanish text and ES/EN labels |
| | `POST /api/voice/profiles/takes/check` | `clip` and optional `language` |

Each `clip` is `{"audio":{"mime_type":"audio/wav","data_base64":"…"},"transcript":"…"}`. Use mono PCM16, a sample rate between 16 and 48 kHz, at most 25 seconds per clip and a 60-second combined limit. The reference `language` is `es-ES` or `en`. Enter `consent` as `{"confirmed":true,"source":"synthetic","who":"…","purpose":"…"}`. Check the language and clip text before submitting. Set `guided: true` to require local transcript validation at creation, as the Probar screen does. Acoustic checks always run.

Creation issues one independent grant `{"profile_id":"…","app_id":"…","key":"…"}` per authorised app, including the local owner app. Only these grants allow use of the profile. Send each app only its own grant. The owner grant also permits reading the consent metadata through `voice_profile_list`. The separate `undo_token` authorises deletion. The browser stores its credentials for the current origin. Keep a copy of the deletion token if you need access from elsewhere.

For regular conversation audio, send the grant as `profile` on `voice_speak`, along with the same `conversation_id` on every turn. The first accepted request for that ID fixes the voice across service restarts. A switch returns `voice_conversation_mismatch`. Deleting the profile closes its existing bindings. Use a new conversation ID to start again. All synthesis text goes through the required speech normaliser. For profile job status, audio, stream and cancel over HTTP, send the grant's `app_id` as `X-Voice-App` and `key` as `X-Voice-Key`. The MCP status and cancel tools accept those fields as `profile: {"app_id":"…","key":"…"}`. The web streaming player accepts the HTTP headers in its `headers` option. The job reply includes `audio_url` and has `path: null`. TTS utterances still return the usual job `undo_token` while queued or running.

In the take check, `quality` includes 20 ms RMS estimates for speech level (90th percentile) and background noise (10th percentile) in dBFS, duration and clipped sample fraction. The recognised words must match the reference after speech preparation. Spanish comparison folds accents while retaining ñ, compares EUR amounts by their value in cents and accepts both colon and dot notation after Spanish time markers.
