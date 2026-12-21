# Llevar lo dicho a su sitio / Taking what is said to its place

[English](#english)

Una nota termina con una orden hablada y acaba en la app que toca: «Leche y huevos. Añádelo a la lista de la compra», «Pagar la derrama. Apúntalo como tarea», «Mándalo a Kafka».

- La orden se busca al final de la nota. Sus palabras se comparan con lo que cada app instalada declara que recibe (su nombre, lo que hace con un texto y cómo se llama el resultado), que se pregunta al Hub. Una app nueva funciona sin cambiar nada aquí. El nombre de una app se reconoce también por cómo suena: «cafca» vale por «Kafka».
- Si las palabras no encajan con ninguna app, se quedan en la nota. «Mándalo mañana a primera hora» no es una orden.
- Una orden en su propia frase se cumple: termina el dictado, guarda la nota sin la orden y la entrega. Al final de una frase más larga («…y guárdalo en Mopple») se pregunta antes. También se pregunta cuando encajan dos apps, y la siguiente vez se usa la que se eligió.
- El botón **Llevar a** del dictado y el apartado **Convertir en** de una transcripción o una lectura ofrecen los mismos destinos con el ratón. **Ha salido de aquí** enseña lo que ya se ha creado, y si se ha quedado desactualizado.
- «Entender órdenes», en los ajustes del dictado, apaga las órdenes habladas.

## Rutas y herramientas

| Ruta | Herramienta | Qué hace |
|---|---|---|
| `POST /api/dictation/destination` `{text}` | `dictation_destination` | `{found, rest, said, phrase, sentence, destination, choices}`. No envía nada |
| `PUT /api/dictation/destination` `{phrase, target}` | | Recuerda la app elegida para esas palabras |
| `GET /api/destinations?uri=&limit=` | `dictation_destinations` | Destinos de un texto, o de una transcripción o lectura por su dirección, y lo que ya ha salido de ella |
| | `dictation_deliver` | Entrega `text` o `transcript_id`. El destino va en `to` con palabras normales, en `route`, o al final del propio texto |
| | `dictation_delivery` | Sigue una entrega por su `id` y da la dirección de lo creado |

`several_destinations` (409) y `no_destination` (404) traen `choices` con las rutas posibles. La conversión la hace el Hub; sin Hub, las palabras se quedan en la nota.

## English

A note ends with a spoken order and lands in the right app: "Milk and eggs. Add it to the shopping list", "Pay the plumber. Save it as a task", "Send it to Kafka".

- The order is looked for at the end of the note. Its words are matched to what each installed app declares that it receives (its name, what it does with a text and what the result is called), asked to the Hub. A new app works without changing anything here. The name of an app is also recognised by how it sounds.
- When the words fit no app, they stay in the note. "Send it tomorrow" is not an order.
- An order in its own sentence is carried out: it ends the dictation, keeps the note without the order and delivers it. At the end of a longer sentence it is asked first. It is also asked when two apps fit, and the one chosen is used the next time.
- The **Take to** button of the dictation and the **Turn into** section of a transcript or a reading offer the same destinations with the mouse. **Made from this** shows what has already been created, and whether it is out of date.
- "Follow orders", in the dictation settings, turns the spoken orders off.

The routes and tools are the ones in the table above. `several_destinations` (409) and `no_destination` (404) carry `choices` with the possible routes. The Hub makes the conversion; without it, the words stay in the note.
