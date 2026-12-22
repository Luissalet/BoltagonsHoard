# Biblioteca de lecturas / Listening library

[English](#english)

`POST /api/listening` recibe `text` (texto o Markdown) o `path` (un documento de este equipo) y devuelve una lectura con su dirección `hoard://boltagon/reading/{id}`. `POST /api/listening/upload?name=` recibe los bytes de un documento. Se leen TXT, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB y PPTX; el PDF necesita el extra `documents`.

- El texto se divide en frases y los títulos se convierten en capítulos. Lo que solo sirve para la vista (menús, notas, pies de foto, bibliografía, código) no se lee y sale en `skipped`; las reglas están en [preparación para escuchar](SPEECH-NORMALIZATION.md).
- `voice` es un id del [catálogo de voces de lectura](READING.md). Sin él se usa la voz de la última lectura. El idioma se deduce del texto.
- `GET /api/listening/{id}` da el estado (`queued`, `speaking`, `done`, `error`, `cancelled`), las frases con sus tiempos y los capítulos. Mientras se prepara, cada frase trae la dirección de su audio, y `POST /api/listening/{id}/ahead` con `start` adelanta las que se van a escuchar.
- `PATCH /api/listening/{id}` cambia `title`, `text`, `voice`, `lang`, `speed` o `position_ms`. Solo se vuelven a leer las frases que cambian.
- `GET /api/listening/{id}/file?format=` da `mp3`, `m4a`, `m4b`, `opus`, `wav`, `srt`, `md` o `txt`.
- Los formatos comprimidos salen con el volumen de un pódcast (unos −17 LUFS) y sus capítulos. Los escribe FFmpeg o, donde no está, el códec que viene con el extra `processor`.
- Un reinicio continúa la lectura donde se quedó. Las lecturas borradas se recuperan durante 30 días.


## La lista para escuchar

Una sola lista para toda la familia, en el orden en que se escucha. Se añade desde la página, desde el vistazo, Ctrl K o la bandeja de cualquier app (**Escuchar luego**, por `POST /api/listen` del Hub) o con `listening_add`.

- `POST /api/listening/queue` recibe una cosa o varias en `things`: `uri` (página, capítulo, papel o grabación de cualquier app), `url` (la página se guarda además en Links), `text` o `path`. La misma cosa no entra dos veces; si ha cambiado, se vuelve a leer lo que cambia. Una grabación conserva su sonido, con sus capítulos y lo que se dice.
- `GET /api/listening/queue` da la lista con lo que queda de cada cosa, los ajustes y la previsión. `POST /api/listening/queue/arrange` recibe `order`, `remove`, `ready_by` y `when`. `DELETE` y `POST /api/listening/queue/{id}` quitan y devuelven una.
- `GET /api/listening/queue/fit?minutes=45&rate=1.2` elige lo que cabe, en su orden. Algo más largo entra hasta el final de un capítulo.
- El sonido se prepara con la máquina libre (`when: "free"`) o en cuanto llega (`"now"`). Con `ready_by` deja de esperar cuando el tiempo aprieta, y si no va a dar tiempo avisa.
- `POST /api/listening/{id}/place` guarda por dónde se va, con `at` en segundos y `device`; entre dos aparatos vale lo más reciente. `finished` la saca de la lista.
- `POST /api/listening/{id}/marks` guarda la frase que suena en `at`, o la anterior si acababa de terminar. La marca va a su sitio: un subrayado en Links, y para lo demás la memoria, con la dirección de la que sale.
- `style: "talk"` pide una conversación a dos voces, con cada afirmación unida a su frase del texto. La escribe el modelo de texto y se comprueban las citas, las cifras y los nombres.

## En la página y en el móvil

La página **Escuchar** lleva la lista con lo que cabe en un rato, el texto con la frase que suena, el reproductor (párrafos, capítulos, velocidad, apagar sola, pantalla bloqueada) y lo que no se lee, en su sitio. **Tenerla sin conexión** guarda en ese aparato el sonido y el texto de toda la lista, y la mantiene al día. Sin conexión se escucha y se marca igual, y lo hecho se envía al volver. El navegador solo lo permite en `localhost` o por HTTPS.

En **Lectura nueva**, **De tus apps** busca entre los artículos, capítulos, documentos y grabaciones de toda la familia: un toque deja cada uno en la lista y otro lo quita. Al pedir la lista sin conexión se prepara ya lo que esperaba a que la máquina estuviera libre. Sin cobertura, el Hub del móvil abre esta página donde la abrió la última vez.

Un clic en una frase la reproduce. Con el foco fuera de un campo, `R` escucha o para, `M` marca, y las flechas pasan de frase, o de párrafo con Mayús. En la lista, Alt con las flechas cambia de sitio. Cada voz se puede oír antes de elegirla, con la primera frase del texto.

## English

`POST /api/listening` takes `text` (plain or Markdown) or `path` (a document on this computer) and returns a reading with its address `hoard://boltagon/reading/{id}`. `POST /api/listening/upload?name=` takes the bytes of a document. It reads TXT, Markdown, HTML, PDF, DOCX, ODT, RTF, EPUB and PPTX; PDF needs the `documents` extra.

- The text is divided into phrases and headings become chapters. What only serves the eye (menus, notes, captions, references, code) is not read and comes in `skipped`; the rules are in [speech preparation](SPEECH-NORMALIZATION.md).
- `voice` is an id from the [catalogue of reading voices](READING.md). Without it, the voice of the last reading is used. The language is worked out from the text.
- `GET /api/listening/{id}` gives the state (`queued`, `speaking`, `done`, `error`, `cancelled`), the phrases with their times and the chapters. While it is being prepared, each phrase carries the address of its audio, and `POST /api/listening/{id}/ahead` with `start` brings forward the ones about to be heard.
- `PATCH /api/listening/{id}` changes `title`, `text`, `voice`, `lang`, `speed` or `position_ms`. Only the sentences that change are spoken again.
- `GET /api/listening/{id}/file?format=` gives `mp3`, `m4a`, `m4b`, `opus`, `wav`, `srt`, `md` or `txt`.
- Compressed formats come at the volume of a podcast (about −17 LUFS) and with their chapters. FFmpeg writes them or, where it is missing, the codecs of the `processor` extra.
- A restart goes on where the reading stopped. Deleted readings can be restored for 30 days.


### The list to listen to

One list for the whole family, in the order it is heard. Things are added from the page, from the quick look, Ctrl K or the tray of any app (**Listen later**, through the Hub's `POST /api/listen`) or with `listening_add`.

- `POST /api/listening/queue` takes one thing or several in `things`: `uri` (a page, a chapter, a document or a recording of any app), `url` (the page is also saved in Links), `text` or `path`. The same thing does not enter twice; if it has changed, what changes is read again. A recording keeps its sound, with its chapters and what is said.
- `GET /api/listening/queue` gives the list with what is left of each thing, the settings and the forecast. `POST /api/listening/queue/arrange` takes `order`, `remove`, `ready_by` and `when`. `DELETE` and `POST /api/listening/queue/{id}` take one out and put it back.
- `GET /api/listening/queue/fit?minutes=45&rate=1.2` chooses what fits, in order. Something longer goes in up to the end of a chapter.
- The sound is prepared while the machine is free (`when: "free"`) or as soon as it arrives (`"now"`). With `ready_by` it stops waiting when time is short, and says so if it is not going to be ready.
- `POST /api/listening/{id}/place` keeps where somebody is, with `at` in seconds and `device`; between two devices the newest counts. `finished` takes it off the list.
- `POST /api/listening/{id}/marks` keeps the sentence that sounds at `at`, or the one before if it had just ended. The mark goes to its place: a highlight in Links, and the memory for the rest, with the address it comes from.
- `style: "talk"` asks for a conversation between two voices, with each claim tied to its sentence of the text. The text model writes it, and its quotes, figures and names are checked.

### On the page and on a phone

The **Listen** page has the list with what fits in a while, the text with the sentence that sounds, the player (paragraphs, chapters, speed, turning off by itself, locked screen) and what is not read, in its place. **Have it offline** keeps the sound and the text of the whole list on that device, and keeps it up to date. Without a connection it plays and marks the same, and what was done is sent later. Browsers only allow it on `localhost` or over HTTPS.

In **New reading**, **From your apps** looks through the articles, chapters, documents and recordings of the whole family: a tap leaves each one in the list and another takes it out. Asking for the list offline prepares at once what was waiting for a quiet machine. Without coverage, the Hub on the phone opens this page where it opened it last.

Clicking a phrase plays it. With the focus outside a field, `R` plays or pauses, `M` marks, and the arrows move between phrases, or paragraphs with Shift. On the list, Alt with the arrows moves a thing. Every voice can be heard before choosing it, with the first sentence of the text.
