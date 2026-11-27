# Cyrano's Hoard

[English](README.md)

Cyrano ofrece servicios locales de entrada por voz y dictado para la familia Hoard. Convierte el dictado hablado o escrito en texto limpio y, si una aplicación indica un esquema, en campos validados con citas literales.

## Qué hace

- Procesa texto escrito y audio con el mismo contrato versionado. Las reglas de dictado cubren el castellano de España.
- [Prepara texto escrito para la voz](docs/SPEECH-NORMALIZATION.md) en castellano de España e inglés. Las reglas deterministas desarrollan importes, fechas, horas, teléfonos, unidades y otras formas reconocidas. Un diccionario por persona guía la pronunciación y la transcripción. El texto para voz admite pronunciaciones puntuales y pausas con duración.
- Comparte el reconocedor de transcripción y dictado. `large-v3-turbo` se calienta en la GPU 1 al arrancar, con `small` y la transcripción común como reservas. La aplicación aporta el vocabulario.
- Encola texto a voz con caché de frases y audio en flujo con búfer. Qwen3-TTS 0,6B es el motor predeterminado y se calienta al arrancar. Qwen o VoxCPM2 se ejecuta en un proceso propio con intérprete Python configurable. Desde Probar se puede liberar el proceso de voz mientras continúan el dictado y la transcripción. Se prepara el texto en castellano de España o en inglés antes de trocearlo y guardarlo en caché. El motor de prueba genera tonos o silencio. Qwen también admite [perfiles de voz](docs/VOICE-PROFILES.md) locales creados con muestras sintéticas y consentimiento. Probar guía la lectura y comprueba los niveles, el ruido y la transcripción.
- Acumula campos a lo largo de varias intervenciones. Las sesiones admiten correcciones a mano, cancelación y deshacer.
- Ofrece cliente Python, módulo JavaScript, API HTTP local y herramientas MCP. La aplicación decide qué preguntar y cuándo confirmar.

## Arranque y conexión

Instala el paquete en el entorno de Python de la aplicación e iníciala bajo demanda desde el Hub. El extra opcional `speech` fija las versiones del motor residente y PyAV. Coloca los dos modelos locales bajo `<datos>/models/whisper` antes de abrir Cyrano. El manifiesto declara el puerto `5253` y el puente MCP. El nombre se puede editar en `name`, dentro de `faustus-plugin.json`.

La transcripción residente usa un umbral de 500 ms para detectar los silencios cuando `vad` está activo. La duración de la respuesta corresponde al audio original. Cuando el contexto inicial coincide con las pistas de vocabulario, el reconocedor recibe ese contexto una sola vez.

Desde Python, usa `cyrano_hoard.client.DictationClient`. Una página local puede importar `/cyrano-client.js` o servir ese módulo con la aplicación y configurar una dirección local. Para otro puerto del mismo equipo, usa un proxy local o indica el origen exacto en `CYRANO_WEB_ORIGINS`.

En el dictado estructurado, una negación sin sustituto puede retirar un campo del borrador. Si el servicio devuelve `confirmation_required`, la aplicación pide los datos pendientes y muestra el destinatario de forma destacada antes de pedir una nueva confirmación.

El [contrato](docs/CONTRACT.md) documenta los dos modos, las rutas de sesión y los esquemas. El [contrato de voz](docs/VOICE.md) explica la configuración de texto a voz y el reproductor web. Los clientes HTTP externos pueden usar el [contrato de compatibilidad de audio](docs/AUDIO-COMPATIBILITY.md), que incluye una ruta para consultar las capacidades. [FAUSTUS.md](FAUSTUS.md) recoge la configuración y las herramientas para agentes.

`cyrano_hoard/` contiene el servicio y los clientes. `docs/` recoge el contrato y `tests/` contiene las comprobaciones ejecutables. [Licencia MIT](LICENSE).
