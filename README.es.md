# Boltagon's Hoard

[English](README.md)

![Boltagon's Hoard](app-icon.png)

## Qué es

Boltagon es un servicio local de voz para aplicaciones. Transcribe audio, interpreta dictados escritos o hablados y convierte texto en voz. Su paquete de Python es `boltagon_hoard`. El manifiesto declara `cyrano` como identificador y `boltagon` como identificador canónico.

## Qué hace

- **Dictar.** La portada recoge el dictado de forma continua: detecta las pausas, enseña el texto parcial, quita titubeos y arranques repetidos, aplica las correcciones dichas en voz alta y el formato hablado, y entiende órdenes como «cambia A por B» o «borra eso». El texto terminado se copia al portapapeles y se guarda con su audio. La misma nota se puede convertir en texto pulido, mensaje, correo, lista de tareas o resumen con el modelo de texto de la familia. Los nombres y términos, la pausa que cierra una frase y la copia automática se guardan como ajustes.
- **Llevar lo dicho a su sitio.** Una nota puede terminar con su destino: «añádelo a la lista de la compra», «apúntalo como tarea», «mándalo a Kafka». La orden se compara con lo que [cada app instalada declara que recibe](docs/DESTINATIONS.md), la nota se guarda sin ella y llega a esa app. Si encajan dos apps, pregunta y recuerda la elegida; si no encaja ninguna, las palabras se quedan en la nota. Las transcripciones y las lecturas ofrecen los mismos destinos y enseñan lo que ya ha salido de ellas.
- **Transcripciones.** Las grabaciones y los dictados se conservan en una biblioteca con búsqueda, como frases con sus tiempos. Una grabación de cualquier duración se transcribe con el reconocedor residente en ventanas cortadas en los silencios, y cede el paso mientras alguien dicta. Cada frase se puede escuchar, corregir, asignar a un hablante, unir, separar o reconocer otra vez sin perder sus tiempos, y todos los cambios se pueden deshacer. El sonido se ve como una onda con una pista por voz: al pulsarla se va a ese punto, se pasa de frase en frase y se elige la velocidad. Las transcripciones se exportan como subtítulos SRT o WebVTT, texto, Markdown, frases en JSON o el audio original, y se envían a Talos como acta de reunión o a un proyecto de Atlas con la grabación. Un agente puede proponer correcciones en lugar de hacerlas: cada una se ve en su frase, su hablante o el título, para conservarla o descartarla de una en una, y se puede deshacer. Una palabra corregida conserva los tiempos de las que la rodean.
- **Quién habla.** Separa las voces de una llamada mientras dura y las de una grabación entera, sin tarjeta gráfica, y dice quién dijo cada frase aunque cambien a mitad. A quien se le pone nombre una vez se le reconoce después, siempre con cuánto se fía. Las huellas de voz se quedan en este ordenador, se ven y se borran ([cómo funciona y medidas](docs/SPEAKERS.md)).
- **Transcripción.** Reconoce voz a partir de una subida o de un archivo de audio local. La [transcripción en vivo](docs/SPEECH-STREAM.md) acepta PCM o WebM/Opus por WebSocket y devuelve textos parciales y finales mientras la conexión sigue abierta. La aplicación puede indicar el idioma y aportar vocabulario. En **Probar**, elige **Audio** y **Ver tiempos por palabra** para revisar la confianza y escuchar desde una palabra. La API y MCP admiten `word_timestamps: true` para obtener los intervalos. El reconocedor residente usa modelos locales y puede recurrir a la transcripción de la familia a través del Hub. La respuesta indica qué vía ha procesado el audio. Si el contexto inicial y las pistas de vocabulario son idénticos, el reconocedor residente envía ese texto al decodificador solo como pistas de vocabulario.
- **Sin tarjeta gráfica.** [Reconoce la voz en el procesador](docs/PROCESSOR-SPEECH.md) en 25 idiomas cuando la tarjeta no está, está ocupada o aún carga, en Windows y en Linux x86-64 o ARM64. Favorece los nombres del vocabulario. Una grabación se puede enviar entera y vuelve en frases con sus tiempos, y una página puede enviar un turno de voz a trozos por HTTP y ver crecer el texto.
- **Dictado.** Limpia el texto dictado e interpreta correcciones y órdenes de edición en castellano de España. Si la aplicación aporta un esquema, Boltagon devuelve los valores validados con citas del enunciado original e indica qué campos faltan o son ambiguos. Una herramienta aparte propone cuándo dar por terminado un turno a partir de una transcripción parcial. Si la aplicación aporta un borrador, también puede [proponer cambios de redacción](docs/rewrite.md) a través del Hub.
- **Sesiones de dictado.** Acumulan campos a lo largo de varios turnos y admiten resultados provisionales, correcciones escritas, cancelación y deshacer el último cambio.
- **Síntesis de voz.** Encola locuciones, transmite audio PCM a medida que se genera y devuelve el WAV completo. Reutiliza frases de la caché y permite pausar o liberar el proceso de voz mientras sigue disponible el dictado. Se puede elegir el motor de síntesis en la configuración. La [sincronización labial](docs/VOICE.md#lip-sync) estima gestos a partir de los fonemas y el audio generado en el equipo. En **Probar**, activa **Sincronizar los labios** para seguir cada gesto y escucharlo.
- **Lectura con reparto.** Lee un capítulo por frases, con un narrador y una voz por personaje. Tiene un [catálogo de voces de lectura](docs/READING.md) con sexo, edad y carácter, propone el reparto a partir de las fichas, genera las frases por adelantado y las guarda por texto y voz, y une el capítulo en WAV, MP3, M4B u Opus con marcas y subtítulos. Las voces funcionan en el procesador, o en el motor residente con el mismo reparto.
- **Escuchar.** Lee en voz alta cualquier texto o documento (texto, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB o PPTX) y lo guarda en una [biblioteca de lecturas](docs/LISTENING.md). Los títulos se convierten en capítulos, la página sigue cada frase y recuerda por dónde ibas, y puede empezar a sonar antes de que esté todo listo. Al cambiar el texto o la voz solo se vuelven a leer las frases que cambian. Las lecturas se descargan en MP3, M4A, M4B con capítulos, Opus, WAV o subtítulos.
- **La lista para escuchar.** Una sola para toda la familia, en orden: páginas guardadas, capítulos, papeles y grabaciones, elegidos en la propia página, desde cualquier aplicación o compartiendo un enlace con el Hub del móvil. Elige lo que cabe en el rato que hay, prepara el sonido con la máquina libre y avisa si no va a dar tiempo. El [reproductor](docs/LISTENING.md) enseña la frase que suena y lo que no se lee, guarda una marca en su sitio, sigue donde lo dejó otro aparato y funciona en el móvil sin conexión.
- **Teclas y arrastrar.** Una grabación soltada en cualquier punto de las transcripciones se añade; un texto o documento soltado en la caja de lectura nueva se lee, y Ctrl Intro lee lo pegado. La lista para escuchar se ordena arrastrando o con Alt y las flechas. R reproduce o pausa; en una lectura, las flechas van de frase en frase, con Mayús de párrafo en párrafo, y M marca el sitio.
- **Voces de personajes.** Elige un personaje de un mundo de la familia y recibe la voz que le va según su ficha (cómo suena, carácter, sexo y edad en ese punto de la historia), distinta de las de los demás. La voz recuerda de qué momento es, y avisa si un capítulo posterior la deja atrás. Detalles en [voces de personajes](docs/CHARACTER-VOICES.md).
- **Materiales.** Declara sus transcripciones y lecturas a la familia, con su sonido, sus subtítulos y su texto, y acepta grabaciones, textos y documentos de cualquier otra aplicación.
- **Preparación de texto y perfiles de voz.** Normaliza texto para locutar en castellano de España y en inglés, incluidos importes, fechas, horas y unidades. La [preparación de texto para locución](docs/SPEECH-NORMALIZATION.md) admite pronunciaciones explícitas, pausas con duración y diccionarios por persona. En [**Probar**](docs/PROBAR.md) puedes probar el dictado y la voz, ejecutar el banco de frases y comprobar el nivel, el ruido y la transcripción de una grabación. La grabación guiada permite preparar perfiles locales con muestras sintéticas o grabaciones de tu propia voz, con consentimiento explícito y permisos por aplicación.

## Ajustes personales locales

Con `BOLTAGON_LEARNING_DIR`, el dictado residente de Whisper Large V3 Turbo lee la revisión activa al empezar cada petición. Si cambia, descarga la anterior y carga la nueva con la misma reserva. Si falla, recupera el modelo original. La salud del reconocedor indica `personalized` o `personalization_error`. La revisión de Qwen3-TTS conserva el audio de referencia y solo modifica el vector de hablante del perfil autorizado. Cada revisión separa su caché. Los demás perfiles y la voz predeterminada siguen usando su configuración.

El Estudio de Hyde gestiona los turnos de ajuste del proceso aislado `boltagon_hoard/training_worker.py`. Usa un entorno local con PyTorch CUDA, torchaudio, Transformers, SoundFile, Qwen3-TTS y las dependencias de reconocimiento. Whisper adapta las proyecciones de consulta y valor de la última capa del decodificador. La evaluación compara el modelo convertido a CTranslate2 con la base y la revisión activa mediante errores por palabra. La voz ajusta un vector regularizado y compara distancias de coseno en tomas reservadas. No mide la naturalidad del habla ni cambia los pesos de síntesis. Los pesos iniciales se conservan.

## Límites

- Los destinos necesitan el Hub, que es quien hace la conversión. Una orden que pide añadir algo a un elemento concreto de otra app, como un capítulo, se hace desde esa app o arrastrando.
- La aplicación que llama al servicio gestiona el diálogo, la confirmación y cualquier acción que use los campos propuestos.
- La transcripción y el dictado síncronos rechazan audios de más de 30 segundos cuando se puede calcular su duración. Si la duración es desconocida, la solicitud pasa a la fase de reconocimiento. Esto puede ocurrir si el formato de audio necesita el decodificador opcional y este no está disponible. Para archivos compartidos más largos, encola la transcripción con `transcribe_file` a través del Hub y consulta su estado con `transcribe_status`. La biblioteca de transcripciones y `transcribe_file` aceptan grabaciones largas y usan el reconocedor residente; si no está disponible, `transcribe_file` pasa al servicio común de la familia.
- Las reglas de dictado están pensadas para castellano de España. La síntesis residente admite castellano de España e inglés. La pasarela `voice_tts` puede derivar peticiones que queden fuera de las capacidades del motor residente a un proveedor de la familia a través del Hub.
- El reconocimiento residente y la síntesis por GPU requieren pesos locales, un entorno compatible y una reserva de GPU del Hub. Los perfiles personalizados necesitan un motor de síntesis compatible, un permiso por aplicación y un identificador de conversación.
- Una transcripción tiene la dirección `hoard://boltagon/transcript/{id}`, con un localizador opcional `phrase:{clave}` o `ms:{instante}`. Las sesiones de dictado que abren otras aplicaciones viven 15 minutos en memoria, y una transcripción de un solo turno se devuelve sin guardarse. Las transcripciones borradas se pueden recuperar durante 30 días.

## Arrancar

Abre **Boltagon's Hoard** bajo demanda desde Hoard Hub. Pulsa **Probar** (`/probar`) para abrir las herramientas del navegador. La página principal y la de pruebas están disponibles en castellano de España y en inglés. La dirección local predeterminada es `http://127.0.0.1:5253`.

Necesita Python 3.11 o posterior:

Windows:

```powershell
git clone https://github.com/Luissalet/BoltagonsHoard.git
cd BoltagonsHoard
python -m venv .venv
.venv\Scripts\python -m pip install .
.venv\Scripts\python -m boltagon_hoard   # http://127.0.0.1:5253
```

Linux y macOS:

```sh
git clone https://github.com/Luissalet/BoltagonsHoard.git
cd BoltagonsHoard
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m boltagon_hoard   # http://127.0.0.1:5253
```

La carpeta de datos predeterminada es `data/`. Usa `BOLTAGON_DATA_DIR` y `BOLTAGON_PORT`, o `--data-dir` y `--port`, para elegir otra carpeta y otro puerto preferente. Configura `HOARD_HUB_URL` para usar otra dirección del Hub. Instala `".[speech]"` en lugar de `.` para usar el reconocedor residente, o `".[processor]"` para trabajar sin tarjeta gráfica. La [guía para agentes](FAUSTUS.md) describe su configuración y dónde guardar los modelos. La [guía de voz](docs/VOICE.md) detalla el entorno de síntesis, los pesos y la voz de referencia. Configura `BOLTAGON_TTS_ENGINE=off` para desactivar la síntesis residente y seguir usando el dictado.

## Conexión con Faustus y Hoard Hub

El copiloto de Faustus está disponible cuando el servicio está configurado para usar el Hub. Configura `HOARD_COPILOT=0` para desactivar su botón.

El manifiesto del plugin registra el servicio y su puente MCP por stdio, `mcp_server.py`. El puente se conecta a una instancia en marcha sin iniciarla. Configura `BOLTAGON_URL` para cambiar la dirección del servicio. Cuando el servicio usa su fichero predeterminado `<data>/mcp-token`, indica al puente la misma `BOLTAGON_DATA_DIR`. Si el servicio fija `BOLTAGON_TOKEN_FILE`, configura en el puente la misma ruta al fichero.

| Grupo | Herramientas MCP |
| --- | --- |
| Transcripción | `audio_capabilities`, `speech_models`, `speech_transcribe`, `transcribe_file`, `transcribe_status`, `transcribe_cancel` |
| Transcripciones | `transcript_create`, `transcript_list`, `transcript_get`, `transcript_edit`, `transcript_export`, `transcript_send`, `timed_transcript`, `family_delivery_get` |
| Quién habla | `speakers_separate`, `speakers_get`, `speakers_name`, `speakers_people`, `speakers_forget`, `transcript_voices` |
| Dictado | `dictation_understand`, `dictation_compose`, `dictation_audio`, `dictation_end_turn`, `dictation_phrase_bank` |
| Destinos | `dictation_destinations`, `dictation_destination`, `dictation_deliver`, `dictation_delivery` |
| Sesiones | `dictation_session_open`, `dictation_session_get`, `dictation_session_turn`, `dictation_session_fix`, `dictation_session_cancel`, `dictation_session_undo` |
| Voz y pronunciación | `speech_normalize`, `voice_speak`, `voice_tts`, `voice_status`, `voice_cancel`, `voice_power`, `pronunciation_read`, `pronunciation_replace`, `pronunciation_undo` |
| Lectura con reparto | `reading_voices`, `reading_cast_suggest`, `reading_prepare`, `reading_status`, `reading_forget`, `reading_export`, `reading_export_status`, `reading_export_cancel` |
| Biblioteca de lecturas | `listening_add`, `listening_queue`, `listening_arrange`, `listening_mark`, `listening_create`, `listening_list`, `listening_get`, `listening_edit`, `listening_export` |
| Voces de personajes | `voice_from_character`, `character_voices`, `character_voice_edit`, `character_voice_say` |
| Perfiles de voz | `voice_profile_check_take`, `voice_profile_create`, `voice_profile_list`, `voice_profile_test`, `voice_profile_delete`, `voice_detect_provenance` |

Usa `boltagon_hoard.client.DictationClient` desde Python o `/boltagon-client.js` desde una aplicación web. Para reproducir audio en directo, usa `/boltagon-voice.js`. Para llamadas directas desde otro origen local en el navegador, indica el origen exacto en `BOLTAGON_WEB_ORIGINS`.

Usa `POST /api/dictation/understand` para un solo turno y `GET /api/health` para consultar el estado del servicio, el reconocedor y la voz. `GET /.well-known/audio-capabilities.json` indica los formatos de audio y los límites de `POST /v1/audio/transcriptions` y `POST /v1/audio/speech`. Consulta el [contrato de dictado](docs/CONTRACT.md), las [rutas de compatibilidad de audio](docs/AUDIO-COMPATIBILITY.md) y la [guía de perfiles de voz](docs/VOICE-PROFILES.md).

## Estructura del proyecto

- `boltagon_hoard/` contiene el servicio, los clientes, las reglas de dictado, los motores de audio y las páginas web.
- `docs/` contiene los contratos de API. `tests/` contiene la suite de pruebas y el extra `dev` instala el ejecutor de pruebas.

## Memoria central

El bloque `x-knowledge` del manifiesto declara los tipos de escritura en la memoria central (ninguno) y los eventos que se pueden indexar (ninguno).

## Licencia

[MIT](LICENSE). Consulta los [avisos de terceros](THIRD_PARTY_NOTICES.md).
