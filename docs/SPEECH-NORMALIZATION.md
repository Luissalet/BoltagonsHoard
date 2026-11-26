
# Normalización de texto para voz / Text normalization for speech

## Castellano

`speech_normalize` es una herramienta MCP de lectura. Devuelve texto para el sintetizador y deja intacto el texto que custodia la aplicación. Acepta hasta 20.000 caracteres, incluso texto vacío, y devuelve `version`, `language`, `text` y `changed`. La versión es `cyrano.speech-normalize/v1`. El idioma por omisión es `es-ES`. También acepta `es`, `en`, `en-US` y `en-GB`, sin distinguir mayúsculas. El resultado lleva la etiqueta canónica.

Boltagon aplica reglas deterministas a cada tramo reconocido y conserva el texto que lo rodea, incluidos sus espacios y saltos de línea. Una segunda llamada con el mismo idioma y diccionario devuelve el mismo texto. Las combinaciones cuya interpretación cambiaría después de una pasada se conservan. El dictado y la extracción de campos siguen usando su propio contrato.

- `1.234,56 €` → «mil doscientos treinta y cuatro euros con cincuenta y seis céntimos». Admite símbolos y los códigos EUR, ESP, USD, CAD, AUD, GBP, CHF, JPY, CNY, MXN y BRL. Conserva la precisión si el importe tiene más de dos decimales. Los decimales libres se leen dígito a dígito después de la coma.
- Lee cardinales de hasta 18 dígitos. Los enteros mayores o con ceros iniciales se leen dígito a dígito. Los importes, las unidades y nombres frecuentes como «personas» o «días» determinan el género del cardinal. Admite ordinales como `1.º`, `2.ª`, `1.er` y `3.º intento` hasta el milésimo.
- En castellano, `26/11/2026` y `2026-11-26` se leen «veintiséis de noviembre de dos mil veintiséis». `26-nov` conserva la fecha sin año. Mantiene las fechas u horas imposibles.
- `18:45` → «las dieciocho cuarenta y cinco». La lectura de veinticuatro horas conserva la hora escrita sin inferir la franja del día. Si el artículo ya aparece, se conserva. `1:05` → «la una cero cinco». Las horas exactas se leen «en punto».
- Los IBAN con estructura y longitud reconocidas se leen en bloques de cuatro caracteres, con cada letra o dígito por separado. La lectura conserva incluso un dígito de control incorrecto.
- Los teléfonos con agrupación reconocida y los números de nueve dígitos con una señal como «teléfono» se leen dígito a dígito. `+34` se lee «más tres cuatro» cuando identifica un teléfono.
- `RTX 5060` → «erre te equis cincuenta sesenta». Las siglas conocidas como GPU y MCP se deletrean. Los porcentajes, las unidades y los símbolos de uso habitual se desarrollan según el idioma. Las URL, direcciones de correo, rutas y códigos desconocidos se conservan.

## English

`speech_normalize` is a read-only MCP tool. It accepts up to 20,000 characters in `text`. Omitted `version` and `language` default to `cyrano.speech-normalize/v1` and `es-ES`. Results contain `version`, canonical `language`, normalized `text` and `changed`. Invalid arguments use the standard agent error code `invalid_arguments`.

English uses a decimal point and comma or space for thousands. Dates written with a leading four-digit year use year/month/day when hyphenated. Numeric dates with a trailing year use month/day/year in `en` and `en-US`, and day/month/year in `en-GB`. The letter Z is «zed» in `en-GB`. Identifiers, decimals and phone numbers keep their digit order. The English ordinal suffix has to agree with the value, as in `1st`, `22nd` and `113th`.

## Python y MCP / Python and MCP

```python
from cyrano_hoard.rules.speech import normalize_for_speech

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

El archivo [speech_pronunciations.json](../cyrano_hoard/rules/speech_pronunciations.json) contiene los mapas `es` y `en`. Para usar otro fichero UTF-8 con ambos mapas, indica su ruta en `CYRANO_SPEECH_PRONUNCIATIONS`. Los cambios se leen en la siguiente llamada. Cada clave coincide con la grafía exacta. Las claves de varias palabras empiezan con mayúscula en cada palabra. Escribe la pronunciación en letras minúsculas separadas por espacios. Una pronunciación puede contener varias palabras y se resuelve en un solo paso.

The shipped JSON contains the `es` and `en` maps. Set `CYRANO_SPEECH_PRONUNCIATIONS` to the absolute path of an editable UTF-8 copy to override it. Keys match exact spelling and case. Multiword names start each word with a capital. A replacement is a nonempty lowercase pronunciation written with letters and spaces. Pronunciations cannot chain through another single-word entry.

## Entrada del sintetizador / Synthesizer input

El trabajador de voz llama a `normalize_for_speech(text, language=...)` antes de trocear cada locución o buscarla en caché. Aplica las mismas reglas a las frases de calentamiento y de precarga de todos los motores. La clave de caché incluye el texto resultante y la versión de las reglas. Usa `CYRANO_TTS_NORMALIZE=0` solo al depurar. La síntesis sin las reglas usa su propia caché.

The resident voice worker calls `normalize_for_speech(text, language=...)` before splitting an utterance or looking it up in the cache. It applies the same rules to warm-up and preload phrases for every engine. Cache keys include the spoken text and the rules version. Use `CYRANO_TTS_NORMALIZE=0` for debugging only. Bypassing speech rules uses a separate cache.
