# Capacidades de audio / Audio capabilities

## Castellano (España)

Consulta `GET /.well-known/audio-capabilities.json` en el servidor local. También se puede obtener su ruta en `audio_capabilities_url` de `GET /api/health` o pedir el mismo documento con la herramienta de solo lectura `audio_capabilities` de MCP. El campo `version` identifica el formato del documento. Resuelve todas las rutas de `urls` desde el origen del servicio.

- **Transcripción**. Envía `multipart/form-data` a `/v1/audio/transcriptions` con el archivo binario en `file` y `model=whisper-1`. El alias usa el motor local configurado y la misma alternativa de familia que la transcripción nativa. `language` acepta un código de dos letras como `es` o `en` y, por defecto, detecta el idioma (`auto`). El motor activo determina qué idiomas puede reconocer. `prompt` es opcional y admite hasta 1.000 caracteres. El audio puede ocupar hasta 12 MiB. `transcriptions.limits.duration_s` publica el límite de 30 segundos. Si el servicio comprueba que la duración supera ese límite, devuelve HTTP 413 con código `audio_too_long`. Si no puede calcular la duración, la solicitud pasa a la fase de reconocimiento. Para grabaciones más largas, usa `transcribe_file` y `transcribe_status`. `response_format=json` devuelve `{"text":"…"}`; `text` devuelve texto UTF-8.
- **Síntesis**. Envía JSON a `/v1/audio/speech` con `model` (`tts-1` o el identificador del motor configurado), `input` (hasta 20.000 caracteres) y `voice` (consulta `speech.voices`). `language` es una extensión opcional que acepta `es`, `es-ES`, `en`, `en-GB` y `en-US`. Por defecto usa `es-ES`. `speed` va de 0,5 a 2 y vale 1 por defecto. Usa `response_format=wav`, también el formato predeterminado. La respuesta correcta contiene audio WAV mono PCM de 16 bits. El servicio solicita cancelar la síntesis si se agotan los 55 segundos de espera y responde con HTTP 504.
- **Configuración**. `transcriptions` y `speech` contienen los formatos, motores y límites efectivos. `speech.engine.state` indica el estado actual. `cold` admite solicitudes con carga bajo demanda. `disabled`, `paused` y `no_hub` indican que la síntesis no está disponible. `family` con estado `configured` indica que existe una alternativa de transcripción, cuya disponibilidad se comprueba al solicitarla.

Ejemplo de cuerpo para síntesis

```json
{"model":"tts-1","input":"Buenos días.","voice":"default","response_format":"wav","language":"es-ES"}
```

Los errores de solicitud y del motor devuelven JSON con `error.code`, `error.message`, `error.type` y `error.param` cuando corresponda. Para datos detallados de reconocimiento, streaming, estado y cancelación explícita de voz, usa las rutas nativas en `urls`. [Contrato de dictado](CONTRACT.md) · [Contrato de voz](VOICE.md)

## English

Read `GET /.well-known/audio-capabilities.json` on the local server. Its path is also available in the `audio_capabilities_url` field of `GET /api/health`. The read-only MCP tool `audio_capabilities` returns the same document. The `version` field identifies the document schema. Resolve every path in `urls` against the service origin.

- **Transcription**. Send `multipart/form-data` to `/v1/audio/transcriptions` with a binary `file` and `model=whisper-1`. The alias uses the configured local recognizer and the same family fallback as native transcription. Supply a two-letter `language` hint such as `es` or `en`, or let the engine detect it (`auto`, the default). The active recognizer determines which languages it can handle. An optional `prompt` can contain up to 1,000 characters. Audio is limited to 12 MiB. `transcriptions.limits.duration_s` publishes the 30-second limit. If the service determines that the duration exceeds that limit, it returns HTTP 413 with code `audio_too_long`. If the service cannot determine the duration, the request proceeds to recognition. Use `transcribe_file` and `transcribe_status` for longer recordings. `response_format=json` returns `{"text":"…"}` by default. Use `text` for plain UTF-8 text.
- **Synthesis**. Send JSON to `/v1/audio/speech` with `model` (`tts-1` or the configured engine ID), `input` (up to 20,000 characters) and `voice` (see `speech.voices`). The optional `language` extension accepts `es`, `es-ES`, `en`, `en-GB` and `en-US`, and defaults to `es-ES`. `speed` ranges from 0.5 to 2 and defaults to 1. Set `response_format=wav`, which is also the default. A successful response contains mono 16-bit PCM WAV audio. If the 55-second wait expires, the service requests cancellation of the synthesis job and responds with HTTP 504.
- **Configuration**. `transcriptions` and `speech` describe the supported formats, engines and effective limits. `speech.engine.state` describes the current state. `cold` accepts requests and loads on demand. `disabled`, `paused` and `no_hub` indicate that synthesis is unavailable. The `configured` state of the `family` transcription fallback means it is wired up. Its availability is checked on request.

Example request body for synthesis

```json
{"model":"tts-1","input":"Good morning.","voice":"default","response_format":"wav","language":"en-GB"}
```

Request and engine errors return JSON with `error.code`, `error.message`, `error.type` and `error.param` where applicable. The native routes listed in `urls` provide detailed recognition results, streaming, voice status and explicit cancellation. [Dictation contract](CONTRACT.md) · [Voice contract](VOICE.md)
