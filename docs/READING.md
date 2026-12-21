# Lectura con reparto / Reading with a cast

## Castellano

Boltagon lee un texto por frases, cada una con la voz de quien la dice. La aplicación que tiene el texto decide las frases y los personajes. Boltagon pone las voces, guarda cada frase y une el capítulo.

- **Catálogo.** `reading_voices` devuelve diecisiete voces con sexo, edad y carácter. Cada una es una mezcla propia de las voces de serie, con su tono y su ritmo, y existe en castellano y en inglés.
- **Reparto.** `reading_cast_suggest` recibe los personajes con lo que dice su ficha (`gender`, `age`, `about`) y cuántas frases tienen (`lines`). Devuelve una voz distinta para cada uno, primero a quien más habla, con los motivos. Una voz ya elegida (`voice`) se respeta.
- **Frases por adelantado.** `reading_prepare` recibe las frases en orden de lectura. Devuelve al momento el identificador de cada una (`clip`) y las va generando. Si se repite la llamada con la misma `session`, lo que quedaba en espera se sustituye. `urgent` indica cuántas van delante.
- **Caché.** El identificador depende del texto preparado, la voz, el idioma, el ritmo, la forma de decirlo y el motor. Cambiar una frase genera solo esa frase. `BOLTAGON_READING_CACHE_MB` limita el espacio (2048 por defecto); se borra primero lo que lleva más tiempo sin usarse.
- **Forma de decirlo.** `delivery` admite `neutral`, `whisper`, `murmur`, `shout`, `exclaim`, `hurried`, `slow`, `trembling`, `cold` y `thought`.
- **Capítulo.** `reading_export` une las frases con sus pausas (`pause_ms`) y entrega el audio en WAV, MP3, M4B u Opus, subtítulos SRT, etiquetas para editores de audio y un JSON con el principio y el fin de cada frase. `mark` abre un capítulo dentro del audio. Los formatos distintos de WAV necesitan FFmpeg.

### Motores

| `engine` | Qué usa |
|---|---|
| `cpu` | El modelo de voces de serie en el procesador. Necesita el extra `kokoro` y sus dos archivos en `<data>/models/kokoro`. Se carga con la primera frase y se libera tras diez minutos sin uso |
| `gpu` | El motor residente Qwen3-TTS con una referencia sintética de cada voz, generada una vez. Envía las frases de una en una, así que una conversación espera como mucho una frase. Lleva la marca de audio generado |

`BOLTAGON_READING_ENGINE` admite `auto`, `tone-double` para pruebas y `off`.

## English

Boltagon reads a text phrase by phrase, each one in the voice of whoever says it. The app that owns the text decides the phrases and the characters. Boltagon provides the voices, keeps every phrase and joins the chapter.

- **Catalogue.** `reading_voices` returns seventeen voices with sex, age and character. Each is a blend of the stock voices with its own pitch and pace, available in Spanish and English.
- **Cast.** `reading_cast_suggest` takes the characters with what their card says (`gender`, `age`, `about`) and how many phrases they have (`lines`). It returns a different voice for each, the ones who speak most first, with the reasons. A voice already chosen (`voice`) is kept.
- **Phrases ahead.** `reading_prepare` takes the phrases in reading order, answers at once with the id of each (`clip`) and speaks them in turn. Calling again with the same `session` replaces what was still waiting. `urgent` says how many go first.
- **Cache.** The id depends on the prepared text, voice, language, pace, delivery and engine. Changing one phrase speaks only that phrase. `BOLTAGON_READING_CACHE_MB` limits the space (2048 by default); the least recently used goes first.
- **Delivery.** `delivery` accepts `neutral`, `whisper`, `murmur`, `shout`, `exclaim`, `hurried`, `slow`, `trembling`, `cold` and `thought`.
- **Chapter.** `reading_export` joins the phrases with their pauses (`pause_ms`) and gives WAV, MP3, M4B or Opus audio, SRT subtitles, labels for audio editors and a JSON with the start and end of every phrase. `mark` opens a chapter inside the audio. Formats other than WAV need FFmpeg.

| `engine` | What it uses |
|---|---|
| `cpu` | The stock voice model on the processor. It needs the `kokoro` extra and its two files in `<data>/models/kokoro`. It loads with the first phrase and is released after ten idle minutes |
| `gpu` | The resident Qwen3-TTS engine with a synthetic reference of each voice, generated once. Phrases go one at a time, so a conversation waits for one phrase at most. The audio carries the generated-audio mark |

`BOLTAGON_READING_ENGINE` accepts `auto`, `tone-double` for checks and `off`.

## HTTP

| MCP | HTTP |
|---|---|
| `reading_voices` | `GET /api/reading/voices` |
| `reading_cast_suggest` | `POST /api/reading/cast` |
| `reading_prepare` | `POST /api/reading/prepare` |
| `reading_status` | `POST /api/reading/status` |
| `reading_forget` | `POST /api/reading/forget` |
| `reading_export` | `POST /api/reading/exports` |
| `reading_export_status` | `GET /api/reading/exports/{export_id}` |
| `reading_export_cancel` | `DELETE /api/reading/exports/{export_id}` |
| | `GET /api/reading/clips/{clip}?wait_ms=…`: WAV, or 202 while it is being spoken |
| | `GET /api/reading/exports/{export_id}/files/{audio,srt,labels,marks}` |

```json
{"session":"chapter-3","urgent":2,"lines":[
  {"text":"Llovía sobre el puerto.","voice":"clara"},
  {"text":"Entra, que te mojas.","voice":"remedios","speaker":"Remedios","delivery":"murmur"}
]}
```
