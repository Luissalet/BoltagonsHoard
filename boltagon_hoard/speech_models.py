"""The models that need no graphics card: recognise speech, speak and tell voices apart. Fetched once, checked, and used offline.

``python -m boltagon_hoard.speech_models`` fetches what is missing; ``--check`` only says it.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import shutil
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from typing import Literal
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict

from .config import setting
from .processor_stt import MODEL, model_dir
from .speakers.service import ACTIVITY_FILE, PRINT_FILE, model_folder

log = logging.getLogger(__name__)
_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
_SHERPA = _RELEASES + "asr-models/"
_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


@dataclass(frozen=True)
class Download:
    url: str
    bytes: int
    sha256: str
    #: Files taken from an archive; empty when the download is the file itself.
    members: tuple[str, ...] = ()


@dataclass(frozen=True)
class SpeechModel:
    id: str
    name: dict
    licence: str
    downloads: tuple[Download, ...]

    @property
    def bytes(self) -> int:
        return sum(item.bytes for item in self.downloads)

    @property
    def files(self) -> tuple[str, ...]:
        return tuple(name for item in self.downloads for name in (item.members or (item.url.rsplit("/", 1)[1],)))


MODELS = (
    SpeechModel("recognise", {"es": "Reconocer la voz sin tarjeta gráfica", "en": "Recognise speech without a graphics card"},
                "CC BY 4.0", (Download(
                    _SHERPA + f"sherpa-onnx-nemo-{MODEL}-int8.tar.bz2", 487_134_290,
                    "d216b71d7f628b3f2f2a20ee7ead39ff0b075984959eb4bf6ddf8dc8da737c09",
                    ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")),)),
    SpeechModel("speak", {"es": "Voces sin tarjeta gráfica", "en": "Voices without a graphics card"}, "Apache 2.0", (
        Download(_KOKORO + "kokoro-v1.0.int8.onnx", 92_361_271,
                 "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
        Download(_KOKORO + "voices-v1.0.bin", 28_214_398,
                 "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"))),
    SpeechModel("speakers", {"es": "Separar las voces de una conversación", "en": "Tell the voices of a conversation apart"},
                "OpenMDW 1.1, Apache 2.0", (
        Download(_RELEASES + "speaker-segmentation-models/sherpa-onnx-nemotron-3-diarization-int8-2026-12-21.tar.bz2", 67_813_246,
                 "cbc655c4bead88b20d4b229b84db6084631a1699170d3c8c5ea38bfa3e5ccf53", (ACTIVITY_FILE,)),
        Download(_RELEASES + "speaker-recongition-models/" + PRINT_FILE, 28_281_165,
                 "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"))),
)


def folder_of(model: SpeechModel, data_dir: Path) -> Path:
    if model.id == "recognise":
        return model_dir(data_dir)
    if model.id == "speakers":
        return model_folder(data_dir)
    return Path(setting("KOKORO_DIR") or Path(data_dir) / "models" / "kokoro").expanduser()


def installed(model: SpeechModel, data_dir: Path) -> bool:
    folder = folder_of(model, data_dir)
    return all((folder / name).is_file() for name in model.files)


def fetch(model: SpeechModel, data_dir: Path, *, on_progress=lambda done, total: None, open_url=urlopen) -> Path:
    """Download into a folder next to the final one and move the files when their digest is right."""
    folder = folder_of(model, data_dir)
    if installed(model, data_dir):
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < model.bytes * 3:
        raise OSError("There is not enough free space for the speech model.")
    done = 0
    for item in model.downloads:
        part = folder / (item.url.rsplit("/", 1)[1] + ".part")
        digest = hashlib.sha256()
        have = part.stat().st_size if part.is_file() else 0
        if have > item.bytes:
            part.unlink()
            have = 0
        if have:
            with part.open("rb") as kept:
                while block := kept.read(1 << 20):
                    digest.update(block)
        if have < item.bytes:
            headers = {"User-Agent": "boltagon-hoard"}
            if have:
                headers["Range"] = f"bytes={have}-"
            with open_url(Request(item.url, headers=headers), timeout=60) as answer:
                if have and getattr(answer, "status", 200) != 206:
                    have, digest = 0, hashlib.sha256()      # the server starts again
                with part.open("ab" if have else "wb") as out:
                    while block := answer.read(1 << 20):
                        out.write(block)
                        digest.update(block)
                        have += len(block)
                        on_progress(done + have, model.bytes)
        if digest.hexdigest() != item.sha256:
            part.unlink(missing_ok=True)
            raise ValueError("The download is damaged. Try again.")
        if item.members:
            with tarfile.open(part) as archive:
                for entry in archive:
                    name = entry.name.rsplit("/", 1)[-1]
                    if entry.isfile() and name in item.members:
                        source = archive.extractfile(entry)
                        assert source is not None
                        with source, (folder / (name + ".new")).open("wb") as out:
                            shutil.copyfileobj(source, out, 1 << 20)
                        os.replace(folder / (name + ".new"), folder / name)
            part.unlink()
        else:
            os.replace(part, folder / part.name.removesuffix(".part"))
        done += item.bytes
        on_progress(done, model.bytes)
    if not installed(model, data_dir):
        raise ValueError("The download does not hold the expected files.")
    return folder


class SpeechModelsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    install: Literal["recognise", "speak", "speakers"] | None = None


class SpeechModels:
    """What the page and the agents see: what there is, and fetching what is missing in the background."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self._lock = Lock()
        self._jobs: dict[str, dict] = {}

    def view(self) -> dict:
        rows = []
        for model in MODELS:
            job = self._jobs.get(model.id, {})
            state = "installed" if installed(model, self.data_dir) else job.get("state", "missing")
            rows.append({"id": model.id, "name": model.name, "bytes": model.bytes, "licence": model.licence, "state": state,
                         "progress": job.get("progress", 0.0) if state == "fetching" else float(state == "installed"),
                         **({"error": job["error"]} if state == "error" else {})})
        return {"models": rows}

    def install(self, model_id: str) -> dict:
        model = next((item for item in MODELS if item.id == model_id), None)
        if model is None:
            raise KeyError(model_id)
        with self._lock:
            if not installed(model, self.data_dir) and self._jobs.get(model.id, {}).get("state") != "fetching":
                job = self._jobs[model.id] = {"state": "fetching", "progress": 0.0}
                Thread(target=self._fetch, args=(model, job), name=f"boltagon-model-{model.id}", daemon=True).start()
        return self.view()

    def _fetch(self, model: SpeechModel, job: dict) -> None:
        try:
            fetch(model, self.data_dir, on_progress=lambda done, total: job.update(progress=round(done / total, 3)))
            job.update(state="installed", progress=1.0)
        except Exception as exc:  # noqa: BLE001 - shown to the person
            log.warning("The speech model %s could not be fetched (%s)", model.id, exc)
            job.update(state="error", error=str(exc)[:300])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=setting("DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    missing = 0
    for model in MODELS:
        if installed(model, args.data_dir):
            print(model.id, "ok", folder_of(model, args.data_dir))
            continue
        if args.check:
            missing += 1
            print(model.id, "missing", f"{model.bytes / 1e6:.0f} MB")
            continue
        shown = -1

        def progress(done: int, total: int) -> None:
            nonlocal shown
            if (step := done * 10 // total) > shown:
                shown = step
                print(f"{model.id} {step * 10} %", flush=True)

        print(model.id, fetch(model, args.data_dir, on_progress=progress))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
