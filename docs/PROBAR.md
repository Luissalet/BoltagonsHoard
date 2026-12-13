# Probar / Try it

## Castellano

Abre **Probar** desde la página principal del Hoard o visita `/probar` en su servidor local.
Elige **Texto** para escribir una frase o **Audio** para subir una grabación de hasta 12 MiB.
Los dos orígenes usan el contrato de dictado normal. El selector de idioma de la página
es independiente del idioma del dictado. Si el motor de transcripción no está disponible,
la página te permite continuar con una frase escrita.

- En **Audio**, escribe los términos que quieras sugerir en **Vocabulario opcional**.
  Fuera de una sesión, **Ver tiempos por palabra** transcribe el fichero y muestra los
  intervalos estimados en segundos y la confianza disponible. Pulsa una palabra para
  escuchar desde ese punto. **Procesar** sigue aplicando las reglas del dictado.
  **Descargar tiempos para Dorian (JSON)** guarda el idioma y las palabras con sus intervalos y confianza.
  Abre **Analizar el ritmo de una transcripción** en la ficha del reflejo e importa el archivo.
- En modo **Libre**, el Hoard limpia el texto y devuelve las operaciones de edición. En modo
  **Estructurado**, puedes editar el esquema JSON de campos. En **Contexto del turno** puedes
  indicar el campo activo (`field`) o pasar un borrador (`draft`).
- **Abrir sesión** conserva los campos entre turnos. Usa texto o audio en cada turno, con el
  mismo esquema e idioma. **Deshacer** revierte el último cambio cuando hay un token
  disponible. **Cancelar sesión** permite volver a procesar entradas sueltas.
- **Resultado** muestra la transcripción original, el texto limpio, las ediciones, los campos
  con su evidencia, los campos que faltan, las ambigüedades, los cambios y los tiempos en
  milisegundos. **Contrato completo (JSON)** incluye también la versión y los avisos.
- **Banco de frases** ejecuta el corpus de referencia del Hoard. Para probar grabaciones,
  selecciónalas en bloque y usa el identificador de la frase como nombre de fichero
  (por ejemplo, `initial_fillers.wav`). Solo se ejecutan los casos con fichero asociado.
  Abre cada fila para ver la salida esperada, el contrato devuelto y las claves que difieren.
- **Grabación guiada** muestra tres lecturas en castellano. Graba una toma con el micrófono
  o carga un WAV por lectura. El perfil admite muestras sintéticas o de tu propia voz.
  Los medidores muestran el nivel y el ruido. **Comprobar toma** detecta
  saturación, silencio, ruido o palabras distintas del guion. Con las tres tomas aceptadas,
  indica quién autoriza el perfil, para qué y qué aplicaciones podrán usarlo.
- El estado de transcripción y voz se consulta al abrir la página y con **Actualizar estado**.
  La síntesis muestra el estado del motor cuando la ruta local de voz está disponible.

## English

**Guided recording** displays a three-part Spanish script. Record with the microphone or upload one WAV per reading. Profiles accept synthetic samples or your own voice. Open **Clean and isolate the voice** for an isolated channel, solo intervals or steady noise reduction. Use **Check take** to play and assess the prepared audio and verify its local transcript. Once all three takes pass, record who grants consent, its purpose and any additional authorised apps. Saved profiles can be tested or deleted in the same section.

Open **Try it** from the Hoard home page or visit `/probar` on its local server. Select
**Text** to enter a phrase or **Audio** to upload a recording up to 12 MiB. Either source
uses the standard dictation contract. The page and dictation languages are set separately.
If the transcription engine is unavailable, you can continue with a typed phrase.

- In **Audio**, enter hints in **Optional vocabulary**. Outside a session, **Show word
  timings** transcribes the file and displays estimated intervals in seconds and available
  confidence. Select a word to play from that point. **Process** still applies dictation rules.
  **Download timings for Dorian (JSON)** saves the language, words, intervals and confidence scores.
  Open **Analyze transcript rhythm** on the reflection sheet and import the file.
- **Free** mode cleans text and returns edit operations. **Structured** mode lets you edit
  the JSON field schema. In **Turn context**, provide the active field (`field`) or a
  draft (`draft`).
- **Open session** retains fields across turns. Each turn accepts text or audio with the
  same schema and language. **Undo** reverts the last change when its token is available.
  **Cancel session** returns to processing individual inputs.
- **Result** shows the original transcript, clean text, edits, field evidence, missing
  fields, ambiguities, changes and timings in milliseconds. **Full contract (JSON)**
  includes the version and warnings.
- **Phrase bank** runs the Hoard's reference corpus. To test recordings, give each file
  its phrase ID as the name (for example, `initial_fillers.wav`) and select them together.
  Only cases with a matching recording run in audio mode. Expand a row to see the expected
  result, the returned contract and the keys that differ.
- Transcription and voice status load on entry and when you select **Refresh status**.
  Voice reports the engine's state when the local synthesis route is available.

## Contract and agent entry points

The page uses the [dictation contract](CONTRACT.md) and the existing session routes. The
read-only `dictation_phrase_bank` tool and `GET /api/probar/cases` return the same source
cases. Agents can submit case requests to `dictation_understand` or use `dictation_audio`
with their own local recordings and the case options.

The bank compares cleaned text, normalised fields, expected quotations, missing fields,
ambiguities, edits and changes. Exact raw text is checked in text mode. In audio mode the
returned transcript is available in the contract, where it can be compared with the source
phrase even if recognition introduced different punctuation. Each case includes elapsed
times for inspection.
