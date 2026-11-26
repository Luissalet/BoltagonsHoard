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
los nombres de una transferencia se puede declarar `x-cyrano-role` con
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
Las órdenes de reescritura sobre un borrador se identifican con el diagnóstico
interno `edit_not_supported`. El banco deja el borrador intacto.

## Evaluación sin audio

Desde el directorio del proyecto, `python -m cyrano_hoard.rules.benchmark`
ejecuta el banco a través de la API en memoria. `--output` guarda un JSON
detallado en la ruta indicada. Para comparar otra revisión usa
`python cyrano_hoard/rules/benchmark.py --target RUTA_DE_LA_REVISION`.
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
Run `python -m cyrano_hoard.rules.benchmark` to evaluate the text-only API.
Draft rewrites and microphone accuracy are outside this text benchmark.
