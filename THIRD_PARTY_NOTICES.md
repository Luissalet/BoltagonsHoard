# Third-party notices

Hoard Link is vendored in `boltagon_hoard/hoard_link/`. Its [license](boltagon_hoard/hoard_link/LICENSE) and version note ship with the package. Boltagon delegates recognition to the existing family service and ships no model weights.

`python -m boltagon_hoard.speech_models` fetches the models from their publishers; they are not part of this repository. `parakeet-tdt-0.6b-ultra` was trained by Moondream from NVIDIA's `parakeet-tdt-0.6b-v3` and is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); its ONNX export and the `sherpa-onnx` runtime come from the k2-fsa project under Apache 2.0. The Kokoro voices are licensed under Apache 2.0.

Telling voices apart uses NVIDIA's Nemotron 3 Diarization, licensed under the [OpenMDW License Agreement 1.1](https://openmdw.ai/license/1-1/), and CAM++ from the 3D-Speaker project, under Apache 2.0, both in the ONNX form published by k2-fsa. The policy of the voice memory in `boltagon_hoard/speakers/activity.py` follows the reference implementation in Hugging Face Transformers (Apache 2.0).
