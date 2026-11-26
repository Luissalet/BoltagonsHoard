# Cyrano's Hoard

[English](README.md)

Cyrano es el servicio de entrada por voz de la familia Hoard. Convierte el dictado hablado o escrito en texto limpio y, si una aplicación indica un esquema, en campos validados con citas literales.

## Qué hace

- Procesa texto escrito y audio con el mismo contrato versionado. Las reglas de dictado cubren el castellano de España.
- Comparte el reconocedor de transcripción y dictado. `large-v3-turbo` se calienta en la GPU 1 al arrancar, con `small` y la transcripción común como reservas. La aplicación aporta el vocabulario.
- Acumula campos a lo largo de varias intervenciones. Las sesiones admiten correcciones a mano, cancelación y deshacer.
- Ofrece cliente Python, módulo JavaScript, API HTTP local y herramientas MCP. La aplicación decide qué preguntar y cuándo confirmar.

## Arranque y conexión

Instala el paquete en el entorno de Python de la aplicación e iníciala bajo demanda desde el Hub. El extra opcional `speech` fija las versiones del motor residente y PyAV. Coloca los dos modelos locales bajo `<datos>/models/whisper` antes de abrir Cyrano. El manifiesto declara el puerto `5253` y el puente MCP. El nombre se puede editar en `name`, dentro de `faustus-plugin.json`.

Desde Python, usa `cyrano_hoard.client.DictationClient`. Una página local puede importar `/cyrano-client.js` o servir ese módulo con la aplicación y configurar una dirección local. Para otro puerto del mismo equipo, usa un proxy local o indica el origen exacto en `CYRANO_WEB_ORIGINS`.

El [contrato](docs/CONTRACT.md) documenta los dos modos, las rutas de sesión y los esquemas. [FAUSTUS.md](FAUSTUS.md) recoge la configuración y las herramientas para agentes.

`cyrano_hoard/` contiene el servicio y los clientes. `docs/` recoge el contrato y `tests/` contiene las comprobaciones ejecutables. [Licencia MIT](LICENSE).
