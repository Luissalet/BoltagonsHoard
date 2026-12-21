# Correcciones propuestas / Proposed corrections

[English](#english)

Un agente trabaja sobre una transcripción sin tocarla. Lo que cambia se guarda aparte hasta que la persona conserva o descarta cada cambio en su sitio.

```json
proposal_open  {"uri": "hoard://boltagon/transcript/{id}", "request": "Repasa los nombres"}
transcript_edit {"transcript_id": "{id}", "action": "edit", "key": "p4", "speaker": "Carmen"}
proposal_add   {"proposal": "…", "changes": [{"path": "segments/p7/text", "quote": "portones ribas", "after": "Portones Rivas", "reason": "Es el nombre de la empresa"}]}
proposal_ready {"proposal": "…", "summary": "Un nombre y un hablante"}
```

- Sitios: `title`, `document`, `segments/{clave}/text`, `speaker`, `language`, `start_ms` y `end_ms`, y `segments/{clave}` para añadir o quitar una frase entera.
- `transcript_edit` se ensaya con `edit`, `merge`, `split`, `remove`, `replace`, `rename` y `undo`. `recognise`, `retry`, `cancel`, `delete` y `restore` no son correcciones: repítelas con `_mode: "apply"`.
- Teclado en la página: J y K pasan de un cambio a otro, A conserva, X descarta y Z deshace.

## English

An agent works on a transcript without touching it. What changes is kept apart until the person keeps or discards each change in its place.

- Places: `title`, `document`, `segments/{key}/text`, `speaker`, `language`, `start_ms` and `end_ms`, and `segments/{key}` to add or remove a whole phrase.
- `transcript_edit` is rehearsed with `edit`, `merge`, `split`, `remove`, `replace`, `rename` and `undo`. `recognise`, `retry`, `cancel`, `delete` and `restore` are not corrections: repeat them with `_mode: "apply"`.
- Keyboard on the page: J and K move between changes, A keeps, X discards and Z undoes.
