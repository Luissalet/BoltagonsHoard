# Voces de personajes / Voices of characters

[English](#english)

Un personaje de un mundo de la familia habla siempre con la misma voz. Se elige en **Escuchar > Lectura nueva > Personajes**, o la pide otra aplicación al convertir la ficha (`character/json`) en una voz (`voice/json`, `audio/wav`).

- La voz sale de lo que la ficha dice de cómo suena, del carácter, del sexo y de la edad en el momento elegido de la historia. El aspecto y la ropa no cuentan.
- Los demás personajes del mismo mundo conservan la suya, y la nueva se busca lejos de ellas.
- El mismo personaje en otro capítulo mantiene la voz mientras no cambie nada de lo que se oye. Si pasa de joven a anciano, recibe otra.
- La frase de muestra es una de sus citas, si la ficha las trae.
- Cada voz guarda de qué personaje y de qué momento es. Con el Hub, el panel avisa cuando la ficha ha cambiado y ofrece rehacerla: la nueva llega al lado de la anterior.
- Al leer un texto con un personaje elegido se usan su voz y su velocidad.

| Herramienta | HTTP |
|---|---|
| `voice_from_character` | `POST /api/character-voices` con `character`, `source?`, `voice?`, `sample?`, `lang?`, `speed?`, `delivery?` |
| `character_voices` | `GET /api/character-voices?query=&character=` |
| `character_voice_edit` | `PATCH`, `DELETE /api/character-voices/{id}`, `POST …/{id}/restore` |
| `character_voice_say` | `GET /api/character-voices/{id}/audio` (la muestra) |

Las voces borradas se recuperan durante 30 días. La dirección de una es `hoard://boltagon/voice/{id}`.

## English

A character of a world of the family always speaks with the same voice. Choose it in **Listen > New reading > Characters**, or let another application ask for it by turning the card (`character/json`) into a voice (`voice/json`, `audio/wav`).

- The voice comes from what the card says of how they sound, their temper, sex and age at the chosen moment of the story. Looks and clothes do not count.
- The other characters of the same world keep theirs, and the new one is looked for away from them.
- The same character in another chapter keeps the voice while nothing that is heard changes. If they go from young to old, they get another.
- The sample phrase is one of their quotes, when the card has any.
- Each voice keeps which character and which moment it is of. With the Hub, the panel says when the card has changed and offers to make it again: the new one arrives beside the one there was.
- Reading a text with a character chosen uses their voice and pace.

| Tool | HTTP |
|---|---|
| `voice_from_character` | `POST /api/character-voices` with `character`, `source?`, `voice?`, `sample?`, `lang?`, `speed?`, `delivery?` |
| `character_voices` | `GET /api/character-voices?query=&character=` |
| `character_voice_edit` | `PATCH`, `DELETE /api/character-voices/{id}`, `POST …/{id}/restore` |
| `character_voice_say` | `GET /api/character-voices/{id}/audio` (the sample) |

Deleted voices can be restored for 30 days. The address of one is `hoard://boltagon/voice/{id}`.
