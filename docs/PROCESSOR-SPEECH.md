# Voz sin tarjeta gráfica / Speech without a graphics card

## Castellano

Boltagon reconoce la voz en el procesador cuando la tarjeta gráfica no está, está ocupada o aún carga su modelo. Sirve en un portátil, en un equipo Linux ARM64 y con la tarjeta ocupada por otro modelo. Las rutas y las herramientas son las mismas; la respuesta dice `engine: "parakeet"` y `trace.route: "processor"`.

- **Modelo.** `parakeet-tdt-0.6b-ultra` en enteros de 8 bits, con `sherpa-onnx`. Entiende 25 idiomas europeos y escribe puntuación y mayúsculas. Ocupa 671 MB en disco y algo más de 1 GB de memoria mientras se usa. Se carga con la primera frase y se suelta tras diez minutos sin uso.
- **Nombres propios.** Los términos de `vocabulary`, los contactos y el diccionario de pronunciación de la persona se favorecen al reconocer.
- **Orden de los motores.** `BOLTAGON_STT_ENGINE=auto` usa la tarjeta si está lista y si no el procesador; `cpu` no toca la tarjeta; `gpu` no usa el procesador. El servicio común de la familia queda como último recurso.
- **Ajustes.** `BOLTAGON_CPU_STT_DIR` (carpeta del modelo; por defecto `<data>/models/parakeet-tdt-0.6b-ultra`), `BOLTAGON_CPU_STT_THREADS` (hasta 4 por defecto) y `BOLTAGON_CPU_STT_KEEP_S` (600; `0` no lo suelta nunca).

### Instalar

```bash
python -m venv .venv && .venv/bin/pip install ".[processor]"
.venv/bin/python -m boltagon_hoard.speech_models        # descarga y comprueba los dos modelos
```

`speech_models` baja el reconocedor (487 MB) y las voces para el procesador (121 MB), comprueba su huella y sigue donde se quedó si se corta. Con `--check` solo dice qué falta. También se puede pedir con `POST /api/speech/models/{recognise|speak}/install` y seguir con `GET /api/speech/models`, con la herramienta `speech_models` o desde Motores, en la página de prueba.
En Linux, `scripts/install_linux.sh` hace todo lo anterior y deja el servicio de usuario en marcha.
Con el Hub de viaje no hay que instalar nada: el manifiesto (`x-family.travel`) dice qué paquetes, ajustes y modelos necesita en la Spark, y la preparación del viaje los pone.

### Una grabación en texto, sin guardarla

`POST /api/speech/file?language=es-ES&wait_s=120&vocabulary=Nereida,El%20faro&words=1` con los bytes de la grabación en el cuerpo y su `Content-Type`. Devuelve `text` y `segments` con `start_s` y `end_s`. Si `wait_s` se acaba antes, `GET /api/speech/file/{job_id}?wait_s=60`; `DELETE` la cancela. Las grabaciones van de una en una y ceden el paso a quien esté hablando.

### Un turno de voz en directo por HTTP

Para una página que no llega al WebSocket. `POST /api/speech/turns` `{language, vocabulary, encoding}` abre el turno y prepara el modelo. `POST /api/speech/turns/{turn_id}/audio` `{seq, data_base64, final}` añade un trozo de audio mono de 16 kHz y devuelve el texto hasta ahí; con `final` devuelve el definitivo. Los trozos se numeran desde 0: repetir uno no cambia nada y los desordenados esperan al que falta. `encoding: "adpcm"` ocupa la cuarta parte. Un turno dura hasta tres minutos.

## English

Boltagon recognises speech on the processor when there is no graphics card, when it is busy, or while it is still loading its model. It works on a laptop, on Linux ARM64 and with the card taken by another model. Routes and tools are the same; the answer says `engine: "parakeet"` and `trace.route: "processor"`.

- **Model.** `parakeet-tdt-0.6b-ultra` in 8-bit integers, through `sherpa-onnx`. It understands 25 European languages and writes punctuation and capitals. It takes 671 MB on disk and a little over 1 GB of memory in use. It loads with the first phrase and is released after ten idle minutes.
- **Names.** The terms in `vocabulary`, the contacts and the person's pronunciation dictionary are favoured.
- **Order of engines.** `BOLTAGON_STT_ENGINE=auto` uses the card when it is ready and the processor otherwise; `cpu` leaves the card alone; `gpu` leaves the processor out. The family's shared service is the last resort.
- **Settings.** `BOLTAGON_CPU_STT_DIR` (model folder, `<data>/models/parakeet-tdt-0.6b-ultra` by default), `BOLTAGON_CPU_STT_THREADS` (up to 4 by default) and `BOLTAGON_CPU_STT_KEEP_S` (600; `0` keeps it for good).

Install with the commands above. `speech_models` fetches the recogniser (487 MB) and the voices for the processor (121 MB), checks their digests and resumes a broken download; `--check` only says what is missing. The tool `speech_models` and Engine status, in the trial page, do the same. On Linux, `scripts/install_linux.sh` does it all and leaves the user service running. On a trip of the Hub nothing has to be installed: the manifest (`x-family.travel`) says which packages, settings and models it needs on the Spark, and getting the trip ready puts them there.

**A recording to text, without keeping it.** `POST /api/speech/file` with the recording as the body and its `Content-Type`; `language`, `wait_s`, `vocabulary` and `words` go in the query. It returns `text` and `segments` with `start_s` and `end_s`. Follow it with `GET /api/speech/file/{job_id}?wait_s=60`; `DELETE` cancels it.

**A live turn over HTTP**, for a page that cannot reach the WebSocket. `POST /api/speech/turns` opens it and gets the model ready. `POST /api/speech/turns/{turn_id}/audio` `{seq, data_base64, final}` adds a piece of mono 16 kHz audio and answers with the text so far. Pieces are numbered from 0; repeating one changes nothing. `encoding: "adpcm"` takes a quarter of the bytes. A turn lasts up to three minutes.
