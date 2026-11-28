# Live speech transcription / Transcripción en vivo

El WebSocket `/api/speech/stream` acepta audio binario según se graba. Devuelve parciales de un enunciado para que el cliente pueda preparar la interpretación mientras habla la persona. El cliente decide cuándo termina cada enunciado. Se aplican las restricciones de host y origen de Boltagon.

The `/api/speech/stream` WebSocket accepts binary audio as it is recorded. It yields utterance partials so clients can begin interpreting while the person speaks. The client decides where an utterance ends. The usual Boltagon host and origin restrictions apply.

## Entorno del servicio / Service environment

Instala el paquete y sus dependencias en el mismo entorno de Python que ejecuta el servicio. Si actualizas una copia que ya tiene un entorno, actualiza también las dependencias del paquete. Uvicorn usa la dependencia obligatoria `websockets` para atender esta ruta. Antes de cambiar la instancia que usa el Hub, comprueba las dependencias y abre la conexión en una instancia aislada. El mensaje `ready` confirma que el servidor admite la conexión.

Install the package and its dependencies in the Python environment that runs the service. When updating a checkout with an existing environment, update the package dependencies there as well. Uvicorn uses the required `websockets` dependency to serve this route. Check the dependencies and open the connection on an isolated instance before switching the instance used by the Hub. A `ready` message confirms the server can accept the connection.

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

Confirmed utterances take priority across WebSocket connections. Partials use a free slot and can stop before audio normalization, encoding or generation when a final is waiting. A native call already running finishes before the slot is reused. The final covers all received audio and can reuse an exact partial.

Los enunciados confirmados tienen prioridad entre conexiones WebSocket. Los parciales ocupan una ranura libre y pueden interrumpirse antes de normalizar audio, codificar o generar si hay un final esperando. Una llamada nativa en curso termina antes de reutilizar la ranura. El final cubre todo el audio recibido y puede reutilizar un parcial con la misma entrada.

The server spaces partials further apart within an utterance when a speculative decode takes longer than half a second. The end marker can dispatch a final immediately when the slot is free. Each utterance starts with the normal partial interval.

El servidor espacia los parciales de un enunciado cuando una decodificación especulativa tarda más de medio segundo. El mensaje de fin puede despachar el final en cuanto la ranura está libre. Cada enunciado empieza con el intervalo habitual de parciales.

The utterance final adds a `stream_timing` object. `boundary_to_final_ms` runs from the arrival of the end marker at the server to building the final message. `boundary_to_dispatch_ms` runs to the point where the current snapshot obtains the slot, including the wait for any superseded partial. `slot_wait_ms` reports time queued for the slot. `worker_wait_ms` and `audio_prepare_ms` distinguish dispatch and audio normalization. `partial_drain_ms` is a number when a superseded partial in this connection is still unwinding after its end marker. `reused_partial` identifies an exact snapshot reused for the final. Native resident timings are reported separately as `prepare_ms`, `encoder_ms` and `decoder_ms` inside `resident`. The client measures capture and receipt times.

El final de enunciado añade `stream_timing`. `boundary_to_final_ms` mide desde que el servidor recibe el fin hasta que prepara el mensaje final. `boundary_to_dispatch_ms` mide hasta que la captura obtiene la ranura, incluida la espera de un parcial que se esté cancelando. `slot_wait_ms` mide la cola de la ranura. `worker_wait_ms` y `audio_prepare_ms` distinguen el despacho y la normalización de audio. `partial_drain_ms` contiene un número si un parcial cancelado de esta conexión sigue terminando tras recibir el fin. `reused_partial` indica que se reutilizó un parcial con la misma entrada. Los tiempos del residente se detallan en `resident` mediante `prepare_ms`, `encoder_ms` y `decoder_ms`. Los tiempos de captura y recepción se miden en el cliente.
