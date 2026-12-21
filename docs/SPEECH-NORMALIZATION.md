
# Normalización de texto para voz / Text normalization for speech

## Castellano

`speech_normalize` es una herramienta MCP de lectura. Devuelve texto para el sintetizador y deja intacto el texto que custodia la aplicación. Acepta hasta 20.000 caracteres, incluso texto vacío, y devuelve `version`, `language`, `text` y `changed`. La versión es `cyrano.speech-normalize/v1`. El idioma por omisión es `es-ES`. También acepta `es`, `en`, `en-US` y `en-GB`, sin distinguir mayúsculas. El resultado lleva la etiqueta canónica.

Boltagon aplica reglas deterministas a cada tramo reconocido y conserva el texto que lo rodea, incluidos sus espacios y saltos de línea. Una segunda llamada con el mismo idioma y diccionario devuelve el mismo texto. Las combinaciones cuya interpretación cambiaría después de una pasada se conservan. El dictado y la extracción de campos siguen usando su propio contrato.

- `1.234,56 €` → «mil doscientos treinta y cuatro euros con cincuenta y seis céntimos». Admite símbolos y los códigos EUR, ESP, USD, CAD, AUD, GBP, CHF, JPY, CNY, MXN y BRL. Los precios por unidad como `5€/m²` se leen «cinco euros por metro cuadrado». Si los dos separadores del importe determinan un formato extranjero, el idioma de lectura sigue siendo el de la locución. Conserva la precisión si el importe tiene más de dos decimales.
- Lee cardinales de hasta 18 dígitos. Los enteros mayores o con ceros iniciales se leen dígito a dígito. Los importes, las unidades y nombres frecuentes como «personas» o «días» determinan el género del cardinal. Admite ordinales hasta el milésimo. `Hace 12º` se lee «hace doce grados» y `3º lugar`, «tercer lugar». La grafía ordinal con punto, como `1.º`, se conserva como ordinal. Los numerales romanos se leen en contextos como `siglo XXI`, `capítulo IV` y `Felipe II`.
- En castellano, `26/11/2026` y `2026-11-26` se leen «veintiséis de noviembre de dos mil veintiséis». `26-nov` conserva la fecha sin año. `25/11` se lee como fecha si la precede «fecha» o «día» o si va seguida de una hora. Mantiene las fechas u horas imposibles.
- `18:45` → «las dieciocho cuarenta y cinco». La lectura de veinticuatro horas conserva la hora escrita sin inferir la franja del día. Admite la abreviatura `h` pegada o separada. Si el artículo ya aparece, se conserva. `1:05` → «la una cero cinco». Las horas exactas se leen «en punto». `10:30:15` se lee «las diez, treinta minutos y quince segundos».
- Los IBAN reconocidos se leen en bloques de cuatro caracteres. La etiqueta `IBAN` también admite agrupaciones irregulares y números incompletos. Los DNI etiquetados y los números de tarjeta reconocidos se leen carácter a carácter.
- Los teléfonos con agrupación reconocida, como `91 123 45 67` o `+1 (212) 555 0100`, se leen dígito a dígito. Reconoce frases como «mi teléfono es el», «teléfono de contacto» y «el móvil de Lucía es». En castellano, nueve cifras seguidas que empiezan por 6, 7, 8 o 9 se leen como un teléfono cuando el contexto no indica un recuento.
- Los intervalos breves ascendentes se leen «diez a doce» para `10-12`. Con unidad o moneda, también admite `16-20 h` y `1.815-2.420 €`. Las fracciones sencillas como `3/4` se leen «tres cuartos» en ausencia de contexto de calendario. `2 €/ud.` se lee «dos euros por unidad».
- `RTX 5060` → «erre te equis cincuenta sesenta». Las siglas conocidas como `D.G.T.` se deletrean. `NASA`, `NATO`, `ONU` y `OTAN` se leen como palabras. Las matrículas españolas con su etiqueta y sin guion se leen carácter a carácter. La herramienta conserva las URL, el correo, las rutas, los códigos desconocidos y los emojis compuestos.

### Para escuchar

`style: "listen"` recibe una página o un documento en Markdown y devuelve lo que leería una persona, un párrafo por línea, y en `skipped` lo que se ha dejado fuera con su motivo y su sitio. La biblioteca de lecturas y la lectura con reparto preparan así todo lo que leen.

- Se dejan fuera los menús, los avisos, «Lee también», las direcciones, los pies de foto y de tabla, las notas al pie, las citas entre paréntesis con autor y año, la bibliografía y las cabeceras y los números de página de un PDF. Un párrafo cortado por un cambio de página se une.
- Una tabla de hasta ocho filas se cuenta fila a fila con el nombre de cada columna; de una más larga se dicen sus columnas, las tres primeras filas y el valor más alto y el más bajo de cada columna de cifras. Un código o una fórmula se anuncia y no se lee.
- Abreviaturas (`s. III a. C.`, `EE. UU.`, `art.`, `2.º dcha.`), unidades y ritmos (`µg/m³`, `coches/h`, `€/kWh`), fórmulas (`CO₂`), potencias, periodos (`3T de 2026`), marcadores (`3-1`), fracciones (`½ taza`), versiones (`v2.1.4`), ficheros y correos se dicen con palabras. Los decimales se leen como número: `42,195` es «cuarenta y dos coma ciento noventa y cinco».
- Las palabras en inglés o en francés dentro de un texto en castellano, y las castellanas dentro de uno en inglés, suenan en su idioma con las voces del procesador. Las listas están en `boltagon_hoard/rules/wording.json`.

## English

`speech_normalize` is a read-only MCP tool. It accepts up to 20,000 characters in `text`. Omitted `version` and `language` default to `cyrano.speech-normalize/v1` and `es-ES`. Results contain `version`, canonical `language`, normalized `text` and `changed`. Invalid arguments use the standard agent error code `invalid_arguments`.

English uses a decimal point and comma or space for thousands. Dates written with a leading four-digit year use year/month/day when hyphenated. Numeric dates with a trailing year use month/day/year in `en` and `en-US`, and day/month/year in `en-GB`. The letter Z is «zed» in `en-GB`. Identifiers, decimals and phone numbers keep their digit order. The English ordinal suffix has to agree with the value, as in `1st`, `22nd` and `113th`.

`$5/h` reads as «five dollars per hour» and `$3/lb` as «three dollars per pound». Recognized phone formats include `+1 (212) 555 0100`. A clock time can include seconds, as in `10:30:15`. Short ascending ranges and simple fractions read «ten to twelve» and «three quarters». Known acronyms can be spelled with or without periods, and word acronyms such as NASA are spoken as words. Roman numerals are read in explicit contexts such as `Chapter IV` and `Henry VIII`.

### To listen

`style: "listen"` takes a page or a document in Markdown and returns what a person would read, one paragraph per line, with what was left out in `skipped`, its reason and its place. The listening library and the reading with a cast prepare everything this way: menus, notices, addresses, captions, footnotes, citations, references and page furniture are left out; a table is told row by row, or described when it is long; code and formulas are announced. Abbreviations, units, scores, versions, file names and years («1887» is «eighteen eighty-seven») are said in words, and the words of another language sound in their own with the processor voices.

## Python y MCP / Python and MCP

```python
from boltagon_hoard.rules.speech import normalize_for_speech

spoken = normalize_for_speech("Quedan 1.234,56 €.", language="es-ES")
```

```json
{
  "name": "speech_normalize",
  "arguments": {
    "version": "cyrano.speech-normalize/v1",
    "language": "es-ES",
    "text": "Quedan 1.234,56 €."
  }
}
```

```json
{
  "version": "cyrano.speech-normalize/v1",
  "language": "es-ES",
  "text": "Quedan mil doscientos treinta y cuatro euros con cincuenta y seis céntimos.",
  "changed": true
}
```

## Pronunciaciones / Pronunciations

El archivo [speech_pronunciations.json](../boltagon_hoard/rules/speech_pronunciations.json) contiene los mapas `es` y `en`. Para usar otro fichero UTF-8 con ambos mapas, indica su ruta en `BOLTAGON_SPEECH_PRONUNCIATIONS`. Los cambios se leen en la siguiente llamada. Cada clave coincide con la grafía exacta y prima sobre el deletreo de una sigla conocida. Las claves de varias palabras empiezan con mayúscula en cada palabra. Escribe la pronunciación en letras minúsculas separadas por espacios.

The shipped JSON contains the `es` and `en` maps. Set `BOLTAGON_SPEECH_PRONUNCIATIONS` to the absolute path of an editable UTF-8 copy to override it. Keys match exact spelling and case and take priority over built-in acronym spelling. Multiword names start each word with a capital. A replacement is a nonempty lowercase pronunciation written with letters and spaces. Pronunciations cannot chain through another single-word entry.

## Entrada del sintetizador / Synthesizer input

El trabajador residente aplica `prepare_for_synthesis(text, language=...)` a todas las locuciones, incluidos el calentamiento y las precargas. Es obligatorio y se hace antes de dividir el texto o buscar el audio en caché. Las cifras decimales que quedan en formatos desconocidos se leen dígito a dígito. Una tecla emoji como `1️⃣` se conserva completa. Cada motor incluye el texto preparado y `SYNTHESIS_PROFILE` en su clave de caché.

The resident worker applies `prepare_for_synthesis(text, language=...)` to every utterance, including warm-up and preload phrases. Speech preparation is mandatory and takes place before splitting or looking up audio. Remaining decimal digits are spelled out and emoji clusters are preserved. The prepared text and `SYNTHESIS_PROFILE` are part of each engine's cache key.

## Diccionarios por persona / Personal dictionaries

En **Probar → Pronunciación por persona**, escribe un identificador con minúsculas ASCII, números, guiones o guiones bajos y carga su diccionario. Añade un nombre o una sigla por línea con el formato `texto = pronunciación`. Guarda los cambios o deshaz el último guardado. El dictado y el generador de muestras de esta página usan el diccionario activo. Las sesiones activas conservan el identificador con el que se abrieron.

In **Try it → Pronunciation by person**, load a dictionary using an identifier made of lowercase ASCII letters, digits, hyphens or underscores. Enter one name or acronym per line as `written = spoken`. Save the entries or undo the last save. Dictation and sample generation use the active dictionary. An existing dictation session retains the identifier selected when it opened.

| Agent tool | HTTP POST | Fields |
| --- | --- | --- |
| `pronunciation_read` | `/api/speech/pronunciations/read` | `person_id` |
| `pronunciation_replace` | `/api/speech/pronunciations/replace` | `person_id`, `expected_revision` from the read response (initially `null`), `entries: [{"written":"ONU","spoken":"ónu"}]` |
| `pronunciation_undo` | `/api/speech/pronunciations/undo` | `person_id` and `undo_token` from the save response |

The dictionary accepts up to 64 entries for each person. A save replaces the entries and returns an undo action. An empty list clears the dictionary. A stale revision returns `pronunciation_changed` (HTTP 409). The terms persist in the local data directory and work independently of voice profiles.

Use `person_id` on `voice_speak`, `voice_tts`, `voice_profile_test` and `speech_normalize`. Matching is case-insensitive at word boundaries, accepts canonically equivalent spellings and prefers the longest entry. An internal apostrophe is part of the name. URL and email spans keep their original characters. `[[ONU|o ene u]]` overrides one occurrence. Local voice renders `[[pause:350ms]]` as 350 ms of PCM silence on both the stream and the WAV. Durations range from 1 to 5,000 ms with up to 120 seconds in an utterance. The normalizer preserves pause marks. Delegated voices accept pronunciation overrides and return `voice_pause_unsupported` if the text calls for timed pauses.

Use the same `person_id` for `speech_transcribe`, `transcribe_file` or audio dictation. The written term enters the recognizer's vocabulary. For example, `cena = cena` gives the recognizer the word `cena` as a hint. The recognizer can still hear `Sena`.

Se reconocen las grafías canónicamente equivalentes y se conserva el apóstrofo interno como parte del nombre. Las URL y los correos conservan sus caracteres originales. Usa `[[ONU|o ene u]]` para cambiar la pronunciación solo en esa aparición y `[[pause:350ms]]` para insertar 350 ms de silencio con voz local. La pausa conserva la duración al cambiar la velocidad. Escribir `cena = cena` añade `cena` como pista para la transcripción.
