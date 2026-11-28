# Boltagon's Hoard

[English](README.md)

![Boltagon's Hoard](app-icon.png)

## Qué es

Boltagon es un servicio local de voz para aplicaciones. Transcribe audio, interpreta dictados escritos o hablados y convierte texto en voz. Su paquete de Python es `boltagon_hoard` y su identificador de plugin es `boltagon`.

## Qué hace

- **Transcripción.** Reconoce voz a partir de una subida o de un archivo de audio local. La [transcripción en vivo](docs/SPEECH-STREAM.md) acepta PCM o WebM/Opus por WebSocket y devuelve textos parciales y finales mientras la conexión sigue abierta. La aplicación puede indicar el idioma y aportar vocabulario. El reconocedor residente usa modelos locales y puede recurrir a la transcripción de la familia a través del Hub. La respuesta indica qué vía ha procesado el audio. El reconocedor aplica una sola vez las pistas de vocabulario que coinciden con el contexto inicial.
- **Dictado.** Limpia el texto dictado e interpreta correcciones y órdenes de edición en castellano de España. Si la aplicación aporta un esquema, Boltagon devuelve los valores validados con citas del enunciado original e indica qué campos faltan o son ambiguos. Una herramienta aparte propone cuándo dar por terminado un turno a partir de una transcripción parcial.
- **Sesiones de dictado.** Acumulan campos a lo largo de varios turnos y admiten resultados provisionales, correcciones escritas, cancelación y deshacer el último cambio.
- **Síntesis de voz.** Encola locuciones, transmite audio PCM a medida que se genera y devuelve el WAV completo. Reutiliza frases de la caché y permite pausar o liberar el proceso de voz mientras sigue disponible el dictado. Se puede elegir el motor de síntesis en la configuración.
- **Preparación de texto y perfiles de voz.** Normaliza texto para locutar en castellano de España y en inglés, incluidos importes, fechas, horas y unidades. Admite pronunciaciones explícitas, pausas con duración y diccionarios por persona. En **Probar** puedes probar el dictado y la voz, comprobar el nivel, el ruido y la transcripción de una grabación, y preparar perfiles locales de voz con muestras sintéticas que cuentan con consentimiento.

## Límites

- La aplicación que llama al servicio gestiona el diálogo, la confirmación y cualquier acción que use los campos propuestos.
- Las reglas de dictado están pensadas para castellano de España. La síntesis residente admite castellano de España e inglés. La pasarela `voice_tts` puede derivar peticiones que queden fuera de las capacidades del motor residente a un proveedor de la familia a través del Hub.
- El reconocimiento residente y la síntesis por GPU requieren pesos locales, un entorno compatible y una reserva de GPU del Hub. Los perfiles personalizados necesitan un motor de síntesis compatible, un permiso por aplicación y un identificador de conversación.

## Arrancar

Abre **Boltagon's Hoard** bajo demanda desde Hoard Hub. Pulsa **Probar** en la aplicación para abrir las herramientas del navegador. La dirección local predeterminada es `http://127.0.0.1:5253`.

Para desarrollar desde el código fuente con Python 3.11 o posterior:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install .
.venv\Scripts\python -m boltagon_hoard --no-browser
```

Los datos se guardan en `data/`. Usa `BOLTAGON_DATA_DIR` y `BOLTAGON_PORT` para elegir otra carpeta y otro puerto. Instala `".[speech]"` en lugar de `.` para usar el reconocedor residente. La [guía para agentes](FAUSTUS.md) describe su configuración y dónde guardar los modelos. La [guía de voz](docs/VOICE.md) detalla el entorno de síntesis, los pesos y la voz de referencia. Configura `BOLTAGON_TTS_ENGINE=off` para usar el dictado sin síntesis.

## Conexión con Faustus y Hoard Hub

El manifiesto del plugin registra el servicio y su puente MCP por stdio, `mcp_server.py`. El puente se conecta a una instancia en marcha mediante `BOLTAGON_URL` y `BOLTAGON_TOKEN_FILE` (normalmente `<data>/mcp-token`).

| Grupo | Herramientas MCP |
| --- | --- |
| Transcripción | `audio_capabilities`, `speech_transcribe`, `transcribe_file`, `transcribe_status`, `transcribe_cancel` |
| Dictado | `dictation_understand`, `dictation_audio`, `dictation_end_turn`, `dictation_phrase_bank` |
| Sesiones | `dictation_session_open`, `dictation_session_get`, `dictation_session_turn`, `dictation_session_fix`, `dictation_session_cancel`, `dictation_session_undo` |
| Voz y pronunciación | `speech_normalize`, `voice_speak`, `voice_tts`, `voice_status`, `voice_cancel`, `voice_power`, `pronunciation_read`, `pronunciation_replace`, `pronunciation_undo` |
| Perfiles de voz | `voice_profile_check_take`, `voice_profile_create`, `voice_profile_list`, `voice_profile_test`, `voice_profile_delete` |

Usa `boltagon_hoard.client.DictationClient` desde Python o `/boltagon-client.js` desde una aplicación web. Para llamadas directas desde otro origen local en el navegador, indica el origen exacto en `BOLTAGON_WEB_ORIGINS`. Consulta el [contrato de dictado](docs/CONTRACT.md), las [rutas de compatibilidad de audio](docs/AUDIO-COMPATIBILITY.md) y la [guía de perfiles de voz](docs/VOICE-PROFILES.md).

## Estructura del proyecto

- `boltagon_hoard/` contiene el servicio, los clientes, las reglas de dictado, los motores de audio y las páginas web.
- `docs/` contiene los contratos de API. `tests/` contiene la suite de pruebas.

## Licencia

[MIT](LICENSE). Consulta los [avisos de terceros](THIRD_PARTY_NOTICES.md).
