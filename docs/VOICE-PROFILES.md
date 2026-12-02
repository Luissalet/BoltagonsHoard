# Voice profiles / Perfiles de voz

## Castellano

En **Probar → Grabación guiada**, graba una toma con el micrófono o carga un WAV por lectura. El micrófono muestra el nivel y el ruido en directo, se detiene a los 25 segundos y permite repetir la toma. Para escucharla, pulsa el reproductor. **Comprobar toma** rechaza la saturación, el silencio, el ruido sostenido y un texto que no coincida. La transcripción usa el motor local en castellano, sin el texto del guion como pista. Tras aceptar las tres lecturas, selecciona voz sintética o tu propia voz, indica quién consiente, el uso autorizado aquí y qué aplicaciones podrán acceder. Al guardar una voz propia se registra la declaración expresa y la hora del servidor.

En **Limpiar y separar la voz**, elige un canal que contenga solo la voz deseada o indica los tramos en los que solo se oye esa voz. Escribe un inicio y un fin en segundos por línea. Puedes combinar canal y tramos. Un WAV estéreo pide un canal explícito. Si dos voces se pisan en el mismo canal, elige los tramos sin solapamiento o usa una pista aislada.

Activa **Reducir el ruido constante** para atenuar un fondo estacionario, como un zumbido o un ventilador. La toma necesita una pausa que permita medir el ruido. **Comprobar toma** muestra los niveles, el motivo de rechazo si falla y el ruido antes y después si se ha aplicado la reducción. Puedes escuchar la toma preparada. La saturación se mide en el audio retenido antes de los fundidos y la reducción de ruido. Si el tramo saturado queda fuera de la selección, se evalúa el audio restante. El reconocedor comprueba el WAV preparado y el perfil guarda ese audio.

El perfil combina hasta seis clips de una misma voz con sus transcripciones. Qwen3-TTS 0,6B recibe el WAV combinado y el texto de referencia. La aplicación guarda los ficheros bajo `data/voice-profiles/<profile_id>/`. **Borrar perfil y audio** revoca el permiso, cancela la síntesis de ese perfil y elimina su referencia, consentimiento y caché WAV. Si el borrado queda pendiente o falla, usa el mismo token, incluso tras reiniciar. La concesión queda revocada mientras se completa la limpieza. Si el perfil y todos sus ficheros ya han desaparecido, la repetición confirma el borrado. El borrado no alcanza copias de audio que alguien ya haya descargado.

El almacén de perfiles es privado, incluidas las referencias y los WAV de caché. La transcripción y el dictado genéricos rechazan sus rutas con `profile_private_audio`. El audio generado se obtiene mediante la API de trabajos de voz con el permiso correspondiente. La síntesis de perfiles usa el proceso hijo de Qwen, que recibe el WAV y su transcripción para la inferencia.

## English

In **Try it → Guided recording**, record a take from the microphone or upload a WAV for each reading. The microphone shows the voice and noise levels live and stops at 25 seconds. To hear a take, select play. **Check take** rejects clipping, silence, sustained background noise and a transcript mismatch. The local recogniser transcribes Spanish without the reading script as a hint. After accepting the three takes, select a synthetic voice or your own voice, enter who grants consent, the permitted purpose on this device and any apps that may use the voice. The server records the explicit statement for an own-voice recording along with the consent timestamp.

In **Clean and isolate the voice**, choose a channel containing only the intended voice or enter the intervals where that voice is heard on its own. Enter one start and end time per line, in seconds. You can combine a channel with intervals. A stereo WAV requires an explicit channel. Where two voices overlap in one channel, use solo intervals or an isolated track.

Enable **Reduce steady background noise** to attenuate stationary noise such as hum or a fan. Include a quiet pause so the processor can estimate the noise. **Check take** shows levels, any rejection reason and before and after noise readings if reduction was applied. You can replay the prepared take. Clipping is measured on the retained audio before fades and noise reduction. If the selection excludes the clipped part, the remaining audio is evaluated. Local recognition checks the prepared WAV and the profile saves that audio.

Qwen3-TTS 0.6B conditions on a single joined reference and its transcript, made from up to six clips of the same voice. The app stores the profile beneath `data/voice-profiles/<profile_id>/`. **Delete profile and audio** revokes access, cancels that profile's synthesis and erases its reference, consent record and cached WAVs. If deletion is pending or fails, retry with the same token, even after restarting. Grants stay revoked while cleanup finishes. If the profile and its files are already gone, a repeat succeeds. Copies already downloaded by a caller are outside the profile store.

The profile store is private, including references and cached WAVs. Generic file transcription and dictation refuse these paths with `profile_private_audio`. Retrieve generated audio from the voice job API with the grant. Profile synthesis uses the Qwen child process, which receives the reference WAV and transcript for inference.

## Prompt residente / Resident prompt

Tras una respuesta con un perfil, su prompt queda preparado cinco minutos para la siguiente (un solo perfil a la vez). El motor lo construye desde una copia de la referencia nombrada por su contenido (`cache/prompt/<sha256>.wav` dentro del perfil); la copia se borra cuando el prompt caduca, cuando la referencia cambia, cuando se usa otro perfil, al cerrar el motor y al borrar el perfil. Una respuesta que falla antes de construir el prompt no deja copia. La voz por defecto nunca lee archivos de un perfil. Si el proceso de voz muere, o Windows impide borrar una copia al cerrar, la copia la retira la primera respuesta con un perfil de la siguiente carga, aunque ese perfil no se vuelva a usar.

After a reply in a profile, its prompt stays prepared for five minutes (one profile at a time). The engine builds it from a copy of the reference named by its content (`cache/prompt/<sha256>.wav` inside the profile); the copy is removed when the prompt expires, when the reference changes, when another profile is used, when the engine closes and when the profile is deleted. A reply that fails before the prompt is built leaves no copy. The default voice never reads a profile's files. If the voice process dies, or Windows refuses to delete a copy at close, the first reply in a profile on the next load removes it, even if that profile is never used again.

## Procedencia del audio generado / Generated audio provenance

El audio sintetizado con un perfil lleva una marca en las muestras PCM y un comentario RIFF `LIST/INFO/ICMT` en el WAV. El trabajo y los eventos `start` y `end` del stream incluyen `provenance` con `version: "cyrano.voice-provenance/v1"`, `generated: true`, `source: "voice_profile"` y `watermark: "pcm-spectrum/v2"`. El WAV se entrega con `X-Voice-Generated: true` y `X-Voice-Watermark: pcm-spectrum/v2`. La marca y los metadatos carecen de datos de la persona, el perfil o el texto. La primera solicitud tras actualizar regenera las locuciones de una caché anterior.

Hyde debe enviar `require_watermark: true` en `voice_speak` junto con su permiso de perfil y el identificador de conversación. Sin perfil, la solicitud devuelve `voice_profile_required`. Hyde debe comprobar `provenance` antes de reproducir el stream y exigir `detected: true` y `metadata.generated: true` al verificar un WAV recibido. Si falla la síntesis o la verificación, conserva la respuesta escrita y descarta el audio. La ruta de perfiles marca el audio aunque otra aplicación omita el indicador.

Profile synthesis marks the PCM samples and adds a RIFF `LIST/INFO/ICMT` comment to the WAV. The job and the stream's `start` and `end` events include the versioned `provenance` object. Hyde must set `require_watermark: true` with its own profile grant and conversation ID. Check `provenance` before playing the stream. For WAV delivery, use the detector and require both `detected: true` and `metadata.generated: true`. If synthesis or verification fails, keep the text and discard the audio.

Use `voice_detect_provenance` or `POST /api/voice/provenance/detect` with `{"version":"cyrano.voice-provenance/v1","data_base64":"…"}` for a mono PCM16 WAV of up to 12 MiB. `detected` reports the signal and `metadata` reports the recognised RIFF declaration separately. The public spectral mark repeats every 40 ms. Tests cover cropping, gain between 0.5× and 2× without clipping, and FLAC, MP3 and AAC round-trips to PCM16 at the original rate. The lossy tests use 96 kb/s. A negative result gives no assurance that an arbitrary recording is human.

`detected` indica si la señal conserva la marca y `metadata` recoge la declaración RIFF reconocida. La marca espectral pública se repite cada 40 ms. Las pruebas cubren recortes, ganancias de 0,5× a 2× sin saturación y vueltas a PCM16 a la frecuencia original desde FLAC, MP3 y AAC. Las pruebas con pérdida usan 96 kb/s. Un negativo deja sin confirmar el origen de una grabación.

La caché busca la marca en todo el WAV para conservar también las locuciones que empiezan con una pausa. / The cache searches the whole WAV for the mark, including utterances that start with a pause.

The stream and the WAV carry the same marked PCM. The detector also checks shorter sections where a loud sound would otherwise hide the mark. Quality checks on the completed take determine whether it can go into the reusable cache.

El flujo y el WAV contienen el mismo PCM marcado. El detector también examina tramos más cortos cuando un sonido fuerte puede ocultar la marca. Los controles de la toma completa determinan si se puede guardar en la caché reutilizable.

When the duration guard ends a stream with `truncated: true` and `reason: duration_guard`, the emitted prefix carries the mark. With `wait: false`, the WAV contains that exact PCM. With `wait: true`, the service can finish a different, also marked WAV for the same job. Wait for the job to succeed before downloading it.

Si el límite de duración cierra un flujo con `truncated: true` y `reason: duration_guard`, el fragmento emitido lleva la marca. Con `wait: false`, el WAV contiene ese mismo PCM. Con `wait: true`, el servicio puede completar un WAV distinto, también marcado, para la misma solicitud. Espera a que termine antes de descargarlo.

## HTTP y MCP / HTTP and MCP

Every profile request and response uses `cyrano.voice-profile/v1`. The agent tools use the same request fields as the HTTP routes. The local voice service continues to use `cyrano.voice/v0` for synthesis jobs. Errors carry a stable `code`, an English `message` and `details.message_es`.

| MCP | HTTP | Inputs / Entradas |
| --- | --- | --- |
| `voice_profile_create` | `POST /api/voice/profiles/create` | `name`, `clips[]`, `consent`, optional `language`, `allowed_apps[]` and `guided` |
| `voice_profile_list` | `POST /api/voice/profiles/list` | `grants[]` |
| `voice_profile_test` | `POST /api/voice/profiles/test` | `profile` grant, `conversation_id`, `text`, optional `lang` and `wait` |
| `voice_profile_delete` | `POST /api/voice/profiles/delete` | `profile_id` and the creation `undo_token` |
| | `GET /api/voice/profiles/guide` | Versioned guide, with Spanish text and ES/EN labels |
| `voice_profile_check_take` | `POST /api/voice/profiles/takes/check` | `clip` and optional `language` and `preview` |
| `voice_detect_provenance` | `POST /api/voice/provenance/detect` | `data_base64`, optional `version` |

Each `clip` is `{"audio":{"mime_type":"audio/wav","data_base64":"…"},"transcript":"…"}`. Use PCM16 at 16–48 kHz and at most 25 seconds per uploaded clip. The combined prepared reference is limited to 60 seconds. The reference `language` is `es-ES` or `en`. Enter `consent` as `{"confirmed":true,"source":"synthetic","who":"…","purpose":"…"}` for synthetic audio. For your own voice that you recorded yourself, use `"source":"own_voice"` and confirm the stated purpose. Existing synthetic profiles and their grants use the same stored data. Check the language and clip text before submitting. Set `guided: true` to require local transcript validation at creation, as the Probar screen does. Acoustic checks always run.

Creation issues one independent grant `{"profile_id":"…","app_id":"…","key":"…"}` per authorised app, including the local owner app. Only these grants allow use of the profile. Send each app only its own grant. The owner grant also permits reading the consent metadata through `voice_profile_list`. The separate `undo_token` authorises deletion. The browser stores its credentials for the current origin. Keep a copy of the deletion token if you need access from elsewhere.

For regular conversation audio, send the grant as `profile` on `voice_speak`, along with the same `conversation_id` on every turn. The first accepted request for that ID fixes the voice across service restarts. A switch returns `voice_conversation_mismatch`. Deleting the profile closes its existing bindings. Use a new conversation ID to start again. All synthesis text goes through the required speech normaliser. For profile job status, audio, stream and cancel over HTTP, send the grant's `app_id` as `X-Voice-App` and `key` as `X-Voice-Key`. The MCP status and cancel tools accept those fields as `profile: {"app_id":"…","key":"…"}`. The web streaming player accepts the HTTP headers in its `headers` option. The job reply includes `audio_url` and has `path: null`. TTS utterances still return the usual job `undo_token` while queued or running.

The optional `clip.cleanup` object accepts `channel` (1 or 2), `keep` (up to 32 ordered non-overlapping ranges with inclusive `start_ms` and exclusive `end_ms` as integers) and `denoise` (boolean). An empty `keep` means the whole selected channel. Range boundaries are rounded inward to whole samples. The caller supplies the ranges containing only the intended voice and its transcript. If a channel or intervals are selected, profile creation verifies the prepared WAV even when `guided` is false. Requests without cleanup retain the mono path. Voices overlapping on the same channel require a separate track or a new take.

Noise reduction estimates a steady noise spectrum from quiet frames and applies bounded attenuation on the CPU. If a reliable pause is absent, the reduction is skipped. The `cleanup` report gives the source duration and channel count, selected channel, retained and excluded frame counts, the quality of the selected signal before fades and filtering, and whether reduction ran. `quality` reports 20 ms RMS estimates for level and noise (90th and 10th percentiles) in dBFS, their spread, peak, duration, estimated active duration and clipped sample fraction. An unsuccessful check gives a stable code and a message in Spanish and English. Creation errors also identify the clip by its one-based index.

Set `preview: true` on the take check to receive `preview_audio` as a mono PCM16 WAV in the same base64 form as the input. The check is read-only and the HTTP response uses `Cache-Control: no-store`. The owner profile includes per-take reports for newly saved samples. Recognition compares the words after speech preparation. Spanish comparison folds accents while retaining ñ, compares EUR amounts by their value in cents and accepts colon or dot notation after Spanish time markers.
