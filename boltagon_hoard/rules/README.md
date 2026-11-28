# Reglas de dictado en castellano

El servicio usa las mismas reglas para texto escrito y para el texto que entrega
el transcriptor. La limpieza conserva el idioma, las negaciones y las citas.
Normaliza las palabras en mayúsculas según su posición y conserva las siglas conocidas.
El esquema de la app decide qué campos se pueden proponer. Cada propuesta
incluye una cita literal de la intervención y una confianza de coincidencia.
Una coincidencia aproximada con el catálogo tiene menor confianza que una
coincidencia exacta. Los candidatos ambiguos quedan sin valor seleccionado.

## Esquema y contexto

| Tipo de campo | Declaración | Ejemplo |
|---|---|---|
| Importe en euros | `type: "integer"`, `format: "amount_cents"` | «cincuenta con cinco» → `5005`. «Cincuenta coma cinco» → `5050` |
| IBAN | `type: "string"`, `format: "iban"` | Agrupado, seguido o dictado por dígitos. Se comprueban longitud y MOD 97 |
| Fecha | `type: "string"`, `format: "date"` | Fecha ISO. «Mañana» usa `context.reference_date` en ISO |
| Contacto o cuenta | `type: "string"`, `format: "contact"` o `"account"` | IDs de `context.contacts` o `context.accounts`. Cada entrada tiene `id`, `name` y, opcionalmente, `aliases` |
| Elección | `type: "string"`, `enum: [...]` | Solo se propone una opción declarada |
| Número, sí/no, texto | `type: "number"`, `"integer"`, `"boolean"` o `"string"` | El esquema del servicio valida restricciones como `minimum` y `pattern` |

`context.field` acepta el nombre exacto de la propiedad o uno de `amount`,
`destination`, `source` y `concept`. `aliases` y `title` en la propiedad
permiten usar una etiqueta hablada como «importe» o «fecha». Para personalizar
los nombres de una transferencia se puede declarar `x-boltagon-role` con
`amount`, `destination`, `source` o `concept` y el formato de la tabla.
Por ejemplo, `importe_cent` con formato `amount_cents` y `origen` con formato
`account` y rol `source`.

Se puede dictar un IBAN y un importe en la misma frase y en cualquier orden.
Con «a esta cuenta» se reconocen igualmente los grupos y los dígitos dictados.
Cada campo cita su propio fragmento. Para separar un importe al final, usa
una indicación de moneda como «euros», una parte decimal como «con cincuenta»
o la etiqueta «por». Un grupo sobrante sin esa indicación sigue siendo
parte de la comprobación del IBAN.

Las correcciones claras de un importe sustituyen la cifra anterior. Se aceptan
fracciones como «doce euros y medio» y «veinte euros cincuenta». Con «dos euros
y pico» o con cifras sin una relación clara, el importe queda pendiente.
La API devuelve la ambigüedad, las alternativas exactas disponibles y el
aviso de diagnóstico. Al esperar el importe, «no, trece» sustituye la cifra
por 1300 céntimos y «perdón, trece y medio» por 1350. Si la persona termina
en «no, mejor», la sesión retira el importe hablado anterior hasta que
indique una cifra válida. Si el borrador contiene un importe, «no, mejor
cincuenta» propone corregir ese importe aunque la app esté esperando otro
campo. Una cifra sola tras un marcador de corrección no rellena el concepto.
Para sustituir un concepto en una sesión, repite su etiqueta, por ejemplo
«no, concepto comida».

El contrato HTTP calcula los campos ausentes y el servicio de sesión conserva
los campos entre intervenciones. Aquí solo se interpreta cada frase.
En modo libre, un `context.draft` de texto activa la detección de órdenes por
intervención. Se puede indicar `context.edit_mode` con `auto`, `dictation` o
`command`. Las reglas proponen parches para sustituir una coincidencia
literal, poner texto en mayúsculas, deshacer y repetir. El borrado de la
última frase está desactivado por defecto en `auto` y `command`. La orden y
su repetición devuelven `edit_sentence_delete_disabled` (borrado de frase
desactivado) con cero parches. `BOLTAGON_DELETE_SENTENCE=1` activa el borrado.
Una vez activado, `BOLTAGON_AUTO_DELETE_SENTENCE=0` lo reserva para `command`
y conserva esas intervenciones como dictado en `auto`.
El cliente conserva el borrador y el historial y aplica los parches sobre la
misma versión del texto. Las peticiones de estilo conservan la vía de
reescritura. Consulta el [contrato v0](../../docs/CONTRACT.md#draft-edit-commands)
para ver los ejemplos y los avisos.

En `auto`, una sustitución literal exige una orden completa y un objetivo
que aparezca una sola vez en el borrador. Cita el reemplazo completo para
marcarlo como literal. Sin comillas, el reemplazo debe ser una cantidad, un
día de la semana, un color común o un pronombre personal que encaje entero
en la regla. El objetivo debe estar citado o pertenecer al mismo grupo. Una
etiqueta como «la palabra» puede formar parte del dictado, igual que el
texto que continúe tras un reemplazo sin comillas. En `command`, puedes
usar un reemplazo sin comillas dentro de la gramática literal. Un objetivo
ausente o repetido produce un aviso. Cita el operando para incluir barras
que separen texto. Las barras entre cifras se conservan.

El clasificador y la selección analizan una vista NFC. El parche usa las
posiciones en el borrador original. Para elegir la última frase, el punto,
la exclamación o la interrogación van seguidos de espacio o del final del
borrador. La puntuación interior de paréntesis, corchetes o comillas
queda en el texto que encierran. Un delimitador abierto o cruzado deja la
selección en duda. Los puntos entre cifras, en iniciales y en abreviaturas
como «pág.», «p. ej.» y «e.g.» quedan con esas formas. El punto final de
una abreviatura también podría cerrar una frase. Esto incluye tratamientos
como «Dr.», «Dra.», «Prof.», «Sra.», «Sr.», «Ing.» y «Lic.». Si la
continuación es dudosa, como en «Se lo conté al Dr. Gracias.», el aviso
`edit_target_ambiguous` conserva el borrador. Las elipsis «...» y «…» siguen
el mismo criterio. Un salto sin puntuación anterior, incluido U+2028 o
U+2029, deja el límite en duda. Una frase posterior con un límite claro se
puede editar. El borrado también se abstiene ante una posible respuesta
tras un tratamiento, un salto U+0085 interno o un punto ideográfico U+3002
interno dentro del sufijo. El parche de borrado se comprueba sobre el
borrador original. Solo puede dejarlo vacío si una comprobación
independiente confirma una única frase clara. En los demás borrados se
conserva un prefijo no vacío.
Las coincidencias literales conservan los emojis compuestos.

El banco `tests/fixtures/edit_commands_es.json` incluye el texto esperado,
los parches, los avisos y el borrador resultante. Se prueba a través del
contrato HTTP con `tests/test_edit_commands.py`, junto con los 156 casos de
revisión en `tests/fixtures/edit_commands_reviews_es.json`.

## Evaluación sin audio

Desde el directorio del proyecto, `python -m boltagon_hoard.rules.benchmark`
ejecuta el banco a través de la API en memoria. `--output` guarda un JSON
detallado en la ruta indicada. Para comparar otra revisión usa
`python boltagon_hoard/rules/benchmark.py --target RUTA_DE_LA_REVISION`.
El banco usa frases sintéticas y transcripciones de prueba, contactos ficticios
e IBAN de prueba.
Cuenta aciertos por categoría y campo, errores de palabra y carácter,
omisiones, palabras sobrantes frente a la referencia, palabras ausentes
del original y exactitud del estado acumulado.

## English

The same deterministic Spanish rules process typed text and a transcript.
The caller supplies the schema and optional vocabulary or candidate lists.
Values include a literal quote from the turn. A valid IBAN and an amount can
share a turn in either order. Mark a trailing amount with a currency unit,
a decimal phrase or an explicit amount cue. Unclear amounts remain unset and
return an ambiguity with available exact candidates and a diagnostic code.
Relative dates require an ISO reference date.
The API validates schema constraints and can accumulate proposals in a session.
Run `python -m boltagon_hoard.rules.benchmark` to evaluate the text-only API.
Free mode proposes draft edits for replacing a unique literal, uppercasing
text, undoing and repeating. Set `context.edit_mode` to `auto`, `dictation` or
`command`. The caller owns the draft and its history. Last-sentence deletion
and replay of that deletion are disabled by default in `auto` and `command`.
They return `edit_sentence_delete_disabled` with no patches. Set
`BOLTAGON_DELETE_SENTENCE=1` to enable them. With that option enabled,
`BOLTAGON_AUTO_DELETE_SENTENCE=0` still requires `command` for deletion and its
replay.
For an automatic substitution, quote the full replacement, or use a compact
value with a quoted target or a target of the same type. Labels such as
«la palabra» can occur in ordinary dictation.
A sentence boundary requires a period, question mark or exclamation mark
followed by whitespace or end of text, with closing quotes allowed. Dotted
identifiers and punctuation inside balanced delimiters never supply an
internal boundary. When the final period of an abbreviation could end a
sentence, or a delimiter is unclosed, an uncertain selection keeps the draft
intact and returns `edit_target_ambiguous`.
The [v0 contract](../../docs/CONTRACT.md#draft-edit-commands) specifies patch
offsets, history and diagnostics. The Spanish command bank in
`tests/fixtures/edit_commands_es.json` checks classification, patches and the
resulting draft through the HTTP contract. Microphone accuracy requires an
audio benchmark. Draft rewrites are also outside the text benchmark.
