# Biblioteca de lecturas / Listening library

[English](#english)

`POST /api/listening` recibe `text` (texto o Markdown) o `path` (un documento de este equipo) y devuelve una lectura con su dirección `hoard://boltagon/reading/{id}`. `POST /api/listening/upload?name=` recibe los bytes de un documento. Se leen TXT, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB y PPTX; el PDF necesita el extra `documents`.

- El texto se divide en frases y los títulos se convierten en capítulos. Lo que solo sirve para la vista (menús, notas, pies de foto, bibliografía, código) no se lee y sale en `skipped`; las reglas están en [preparación para escuchar](SPEECH-NORMALIZATION.md).
- `voice` es un id del [catálogo de voces de lectura](READING.md). Sin él se usa la voz de la última lectura. El idioma se deduce del texto.
- `GET /api/listening/{id}` da el estado (`queued`, `speaking`, `done`, `error`, `cancelled`), las frases con sus tiempos y los capítulos. Mientras se prepara, cada frase trae la dirección de su audio, y `POST /api/listening/{id}/ahead` con `start` adelanta las que se van a escuchar.
- `PATCH /api/listening/{id}` cambia `title`, `text`, `voice`, `lang`, `speed` o `position_ms`. Solo se vuelven a leer las frases que cambian.
- `GET /api/listening/{id}/file?format=` da `mp3`, `m4b`, `opus`, `wav`, `srt`, `md` o `txt`.
- Un reinicio continúa la lectura donde se quedó. Las lecturas borradas se recuperan durante 30 días.

En la página **Escuchar**, un clic en una frase la reproduce. Con el foco fuera de un campo, `R` escucha o para, y las flechas pasan de frase. Cada voz se puede oír antes de elegirla, con la primera frase del texto.

## English

`POST /api/listening` takes `text` (plain or Markdown) or `path` (a document on this computer) and returns a reading with its address `hoard://boltagon/reading/{id}`. `POST /api/listening/upload?name=` takes the bytes of a document. It reads TXT, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB and PPTX; PDF needs the `documents` extra.

- The text is divided into phrases and headings become chapters. What only serves the eye (menus, notes, captions, references, code) is not read and comes in `skipped`; the rules are in [speech preparation](SPEECH-NORMALIZATION.md).
- `voice` is an id from the [catalogue of reading voices](READING.md). Without it, the voice of the last reading is used. The language is worked out from the text.
- `GET /api/listening/{id}` gives the state (`queued`, `speaking`, `done`, `error`, `cancelled`), the phrases with their times and the chapters. While it is being prepared, each phrase carries the address of its audio, and `POST /api/listening/{id}/ahead` with `start` brings forward the ones about to be heard.
- `PATCH /api/listening/{id}` changes `title`, `text`, `voice`, `lang`, `speed` or `position_ms`. Only the sentences that change are spoken again.
- `GET /api/listening/{id}/file?format=` gives `mp3`, `m4b`, `opus`, `wav`, `srt`, `md` or `txt`.
- A restart goes on where the reading stopped. Deleted readings can be restored for 30 days.

On the **Listen** page, clicking a phrase plays it. With the focus outside a field, `R` plays or pauses and the arrows move between phrases. Every voice can be heard before choosing it, with the first sentence of the text.
