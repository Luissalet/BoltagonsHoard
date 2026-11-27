# Live speech transcription / Transcripción en vivo

El WebSocket `/api/speech/stream` acepta audio binario según se graba. Devuelve parciales de un enunciado para que el cliente pueda preparar la interpretación mientras habla la persona. El cliente decide cuándo termina cada enunciado. Se aplican las restricciones de host y origen de Boltagon.

The `/api/speech/stream` WebSocket accepts binary audio as it is recorded. It yields utterance partials so clients can begin interpreting while the person speaks. The client decides where an utterance ends. The usual Boltagon host and origin restrictions apply.

## Mensajes del cliente / Client messages

1. Envía / Send `{"type":"start","version":"cyrano.speech.stream/v0","encoding":"pcm_s16le","language":"es-ES"}`. Wait for / Espera `{"type":"ready","version":"cyrano.speech.stream/v0"}`.
2. Envía bloques binarios de hasta 256 KiB. Elige `pcm_s16le` para PCM crudo mono a 16 kHz, signo de 16 bits y orden little-endian. Elige `webm_opus` para un único flujo WebM/Opus. Los fragmentos WebM de un mismo enunciado pertenecen al mismo contenedor. El primer bloque de cada enunciado WebM inicia un contenedor nuevo.
3. Envía `{"type":"end_utterance"}` para confirmar un enunciado. Espera su `final` antes de seguir enviando audio. Envía `{"type":"end_input"}` para confirmar el último enunciado pendiente y recibir el final de sesión. El servidor deja el WebSocket abierto para que el cliente reciba los finales y cierre la conexión.

After `ready`, send binary chunks up to 256 KiB. `pcm_s16le` is raw mono 16 kHz signed 16-bit little-endian audio. `webm_opus` is a single WebM/Opus stream. WebM fragments in one utterance share a container; each new WebM utterance starts with a fresh container header. Send `end_utterance` to flush one utterance and wait for its `final` before sending more audio. Send `end_input` to flush any pending audio and receive the session final. The server keeps the WebSocket open for delivery and client closure.

El mensaje `start` admite también `vocabulary`, `context`, `initial_prompt`, `vad` y `fallback` de la transcripción normal. `fallback` permite usar el servicio común para un final cuando falla el residente. Los parciales usan el residente y son de mejor esfuerzo.

The `start` message also accepts regular transcription options `vocabulary`, `context`, `initial_prompt`, `vad` and `fallback`. `fallback` permits the common service for a final when the resident is unavailable. Partials use the resident and are best effort.

## Respuestas / Responses

- `{"type":"partial","scope":"utterance","utterance":1,"text":"…"}` replaces the preceding hypothesis for the same utterance. Sustituye la hipótesis previa del mismo enunciado.
- `{"type":"final","scope":"utterance","utterance":1,"text":"…"}` is the authoritative transcript for the supplied audio. El silencio válido devuelve texto vacío. Utterance messages also carry `audio_bytes`, `language`, `duration_s`, `ms`, `engine`, `model`, `gpu` and `trace`.
- `{"type":"final","scope":"session","utterances":1,"text":"…"}` aggregates the confirmed utterances after `end_input`. La sesión vacía devuelve cero enunciados y texto vacío.
- `{"type":"error","code":"invalid_audio","message":"…"}` reports a protocol or engine error. A failure ends the stream with an error. El cierre normal del cliente cancela las esperas y descarta su audio pendiente.

Cada enunciado admite hasta 30 segundos de audio. Una sesión admite hasta 100 enunciados y se cierra tras 60 segundos de inactividad. WebM requiere el decodificador PyAV del extra `speech`. Cuando un parcial ya cubre todo el audio recibido, el final reutiliza esa transcripción. Un final con audio adicional vuelve a reconocer el enunciado completo.

An utterance is limited to 30 seconds of audio. A session accepts up to 100 utterances and closes after 60 seconds of inactivity. WebM requires PyAV from the `speech` extra. If the latest partial already covers all received audio, the final reuses it. A final with additional audio recognizes the full utterance again.

The resident uses greedy text decoding on this route. For normalized snapshots up to eight seconds it sends a shorter mel window to the encoder, retaining the complete input and four seconds of right padding (at least eight seconds total). Longer snapshots use the normal encoder window. The batch transcription endpoint keeps its existing decoding settings.

En esta ruta, el motor residente decodifica texto con una sola hipótesis. Para audio normalizado de hasta ocho segundos, acorta la ventana del codificador y conserva toda la entrada más cuatro segundos de relleno a la derecha, con un mínimo de ocho segundos en total. El audio más largo usa la ventana habitual. La transcripción por lotes conserva sus ajustes.

When an end marker arrives after more audio, the service asks the older speculative decode to stop at the next encoder or segment boundary. It finishes on the complete snapshot. An in-flight decode already covering that snapshot can supply the final.

Si llega el fin con audio adicional, el servicio pide cancelar el parcial anterior en el siguiente límite de codificador o segmento. El final cubre la captura completa. Si el parcial en curso ya abarca esa captura, se reutiliza.
