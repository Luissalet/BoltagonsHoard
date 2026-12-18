import json
from types import SimpleNamespace

import pytest

from boltagon_hoard import personalization as personal, resident_stt, training_worker as training


def test_error_rate_counts_word_edits_and_accents():
    assert training.edits(training.words("¡CAFÉ, uno!"), training.words("café uno")) == 0
    assert training.edits(training.words("café con leche"), training.words("cafe leche")) == 2
    assert training.edits(["one"], []) == 1
    for contraction in ("can't", "can’t"):
        assert training.edits(training.words(contraction), training.words("can t")) == 2


def publish(root, **records):
    (root / "active.json").write_text(json.dumps(records))


def test_model_path_is_pinned_and_must_be_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_LEARNING_DIR", str(tmp_path))
    for value in ("..", "../outside", "b"*32, None):
        publish(tmp_path, asr={"id": value})
        assert personal.artifact("asr") is None


@pytest.mark.parametrize("reject", ["load", "decode", None])
def test_model_switch_and_recovery_use_same_card(tmp_path, monkeypatch, reject):
    monkeypatch.setenv("BOLTAGON_LEARNING_DIR", str(tmp_path))
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    directory = tmp_path / ("a"*32)
    directory.mkdir()
    for name in ("model.bin", "config.json", "tokenizer.json", "preprocessor_config.json"):
        (directory / name).touch()
    loads, released = [], []

    def reserve(**params):
        assert params["gpu"] == 1
        return SimpleNamespace(acquire=lambda: SimpleNamespace(
            via="hub", gpu=1, state="granted", release=lambda: released.append(1)))

    def loader(name, folder, index):
        assert index == 1
        loads.append(name)
        if name == str(directory) and reject == "load":
            raise ValueError
        return name

    resident = resident_stt.ResidentSpeech(resident_stt.DEFAULT_MODEL, tmp_path, loader=loader,
                                          hub_client=SimpleNamespace(reserve=reserve, available=True))

    def decode(*args, **kwargs):
        if resident._model == str(directory) and reject == "decode":
            raise RuntimeError
        return resident._model

    resident._decode = decode

    def infer():
        return resident._infer(b"", "es", "", "", False, None)

    assert infer() == resident_stt.DEFAULT_MODEL
    publish(tmp_path, asr={"id": directory.name})
    assert infer() == (resident_stt.DEFAULT_MODEL if reject else str(directory))
    assert bool(resident.health().get("personalized")) == (not reject)
    infer()
    assert loads.count(str(directory)) == 1
    publish(tmp_path)
    assert infer() == resident_stt.DEFAULT_MODEL
    resident.close()
    assert len(released) >= 2


def test_personal_prompt_only_for_granted_profile_and_fresh_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BOLTAGON_LEARNING_DIR", str(tmp_path))
    ref = SimpleNamespace(profile_id="a"*32)
    directory = tmp_path / ("c"*32)
    directory.mkdir()
    publish(tmp_path, voice=dict(id=directory.name, profile=ref.profile_id))
    file = directory / "speaker.json"
    file.write_text(json.dumps(dict(profile=ref.profile_id, vector=[1., 2.])))
    source = SimpleNamespace(numel=lambda: 2, new_tensor=lambda x: SimpleNamespace(reshape_as=lambda _: x))
    cached = dict(ref_spk_embedding=[source], ref_code=["audio"], icl_mode=[True])
    model = SimpleNamespace(_resolve_voice_clone_prompt_from_reference=lambda *a: (cached, [], True))
    assert personal.prompt_options(model, None, "", "") == {}
    assert personal.prompt_options(model, SimpleNamespace(profile_id="b"*32), "", "") == {}
    assert personal.voice_revision(ref).endswith(directory.name)
    options = personal.prompt_options(model, ref, "", "")
    assert options["voice_clone_prompt"]["ref_spk_embedding"] == [[1., 2.]]
    assert cached["ref_spk_embedding"][0] is source
    file.write_text("invalid")
    assert personal.prompt_options(model, ref, "", "") == {}
    publish(tmp_path)
    assert personal.voice_revision(ref) == ""


def test_worker_rejects_non_uuid_device_before_import(tmp_path, monkeypatch):
    monkeypatch.setattr(training, "restrict", lambda: None)
    monkeypatch.setattr(training, "watchdog", lambda path: None)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    (tmp_path / "job.json").write_text('{"uuid":"0"}')
    with pytest.raises(RuntimeError, match="mask"):
        training.main(tmp_path)
