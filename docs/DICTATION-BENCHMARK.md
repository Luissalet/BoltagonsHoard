# Banco de dictado en directo

El banco reproduce WAV sintéticos con el ritmo de captura y compara modelos locales de transcripción. El proceso consume un manifiesto y una carpeta de audio explícitos. No descarga pesos ni inicia servicios. Ejecuta un motor por proceso, con el mismo manifiesto, tamaño de entrega y número de repeticiones para cada motor.

## Motores

| Motor | Modo y configuración | Procedencia |
| --- | --- | --- |
| Whisper large-v3-turbo | Texto al cerrar la captura. Faster Whisper con `beam_size=5`, VAD activado y castellano. FP16 en GPU2 o int8 en CPU. | [Modelo convertido, MIT](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo/tree/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf), [Whisper, MIT](https://github.com/openai/whisper/blob/main/LICENSE), [Faster Whisper, MIT](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE). |
| Parakeet TDT 0.6B v3 | Transcripción incremental por prefijos acumulados, con revisión del parcial. ONNX int8, CPU, idioma detectado por el modelo. | [Modelo original, CC BY 4.0](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), [conversión fijada](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/tree/ed5d745623472f97cfc2e6c2916ee248798fc5a8). Los pesos identifican a NVIDIA y la conversión int8 es una modificación. |
| Nemotron 3.5 ASR Streaming 0.6B | Transmisión ONNX con estado. Exportación int8 con ventana de 560 ms, CPU, idioma `es-ES`. | [Modelo original, OpenMDW-1.1](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b), [instrucciones de la exportación](https://k2-fsa.github.io/sherpa/onnx/nemo/nemotron-streaming.html), [conversión fijada](https://huggingface.co/Masterx/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-2026-06-11/tree/3f1f6020667b151d0b6820cc4b8ae4f42b6d35fc). |

Los candidatos utilizan [sherpa-onnx, Apache-2.0](https://github.com/k2-fsa/sherpa-onnx/blob/master/LICENSE) y ONNX Runtime, cuya distribución declara licencia MIT. El turbo utiliza [CTranslate2, MIT](https://github.com/OpenNMT/CTranslate2/blob/master/LICENSE). El repositorio no distribuye librerías ni pesos. Si se redistribuyen los pesos, conserva la atribución y los avisos de la versión correspondiente. Consulta [los términos de OpenMDW 1.1](https://openmdw.ai/license/1-1/), incluidos los requisitos de redistribución, para la exportación de Nemotron.

## Ejecución aislada

El manifiesto JSON contiene `cases`. Cada entrada tiene un identificador único `case`, un `wav` relativo a la carpeta de audio, el fin audible `voice_end_ms` desde el inicio del WAV, y una referencia humana en `texts.full`. Usar un banco sintético en temporal con sus referencias independientes de los motores. El ejecutor remuestrea a 16 kHz y corta en el fin audible anotado. Alimenta el mismo PCM a todos los motores y no entrega una muestra antes de su instante de reproducción. Nemotron añade 560 ms de silencio de vaciado. Para ensayos de sensibilidad, `--nemotron-padding LEAD_MS TAIL_MS` configura silencio sintético al inicio y al final. Ese silencio se genera en el proceso, fuera del reloj de captura. La latencia final sí incluye el cómputo de vaciado.

En un entorno que ya tenga los runtimes, desde la raíz del repositorio, ejecutar en la shell de pruebas aislada:

~~~text
python -m scripts.benchmark_dictation <turbo|parakeet|nemotron> --model-dir <pesos-locales> --manifest <bank.json> --audio-dir <wav> --out <resultado-nuevo.json>
~~~

Los directorios ONNX contienen `encoder.int8.onnx`, `decoder.int8.onnx`, `joiner.int8.onnx` y `tokens.txt`. La base turbo puede ejecutar en CPU para una comparación en el mismo equipo, o en GPU2 con permiso, lease y cerrojo coordinados antes de medir. En ese caso máscara CUDA por UUID verificado de GPU2, y opciones `--gpu2-lock`, `--gpu2-uuid` y `--lock-owner` con el marcador exacto del cerrojo. El banco solo valida el marcador y la máscara. La shell que custodia el cerrojo verifica la GPU física y su liberación.

En Windows, si el sistema encuentra una DLL antigua antes que la del runtime elegido, pasa su carpeta explícita con `--onnx-runtime-dir`. Debe contener `onnxruntime.dll` compatible con el binding. Se carga solo en el proceso del banco.

El JSON incluye tiempos por caso, primera hipótesis no vacía, latencia desde el fin de voz hasta el final, tiempo de cómputo, WER y CER. Los percentiles son p50 y p95 de rango más cercano. WER y CER son cocientes agregados de errores y unidades de referencia. Se ignoran puntuación y mayúsculas en ambas tasas, los espacios en CER y se conservan tildes y números. El resultado por caso conserva la hipótesis literal para examinar rectificaciones, confirmaciones breves, nombres, importes y conceptos. El turbo solo produce texto tras el cierre. El primer texto de un candidato puede revisarse y su tiempo se mide desde el comienzo del audio. El coste de cargar el modelo se registra por separado. El ensayo excluye el detector de fin de turno, el navegador y el tiempo de transporte.
