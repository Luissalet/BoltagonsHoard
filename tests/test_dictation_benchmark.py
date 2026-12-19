from scripts import benchmark_dictation as bank


def test_metrics_keep_accents_and_count_aggregate_edits():
    reference = "Sí, VEINTE euros."
    assert bank.errors(reference, "Sí veinte euros") == {
        "word_errors": 0, "words": 3, "char_errors": 0, "chars": 13,
    }
    assert bank.errors(reference, "Si veinte euros")["char_errors"] == 1
    assert bank.errors("no", "no mejor")["word_errors"] == 1


def test_replay_paces_audio_and_counts_first_partial_and_final():
    class Timer:
        time = 0.0

        def now(self):
            return self.time

        def sleep(self, delay):
            self.time += delay

    class Engine:
        def start(self):
            self.ends = []

        def partial(self, samples, end):
            assert timer.now() >= end / bank.RATE - 1e-9
            self.ends.append(end)
            timer.sleep(0.02)
            return "sí" if len(self.ends) == 1 else ""

        def finish(self, samples):
            assert self.ends[-1] == len(samples)
            timer.sleep(0.03)
            return "sí confirmo"

    timer, engine = Timer(), Engine()
    result = bank.replay(engine, range(16000), 560, clock=timer.now, sleep=timer.sleep)
    assert engine.ends == [8960, 16000]
    assert result == {"text": "sí confirmo", "duration_ms": 1000.0, "first_text_ms": 580.0,
                      "final_after_voice_ms": 50.0, "final_decode_ms": 30.0, "decode_ms": 70.0}


def test_buffered_model_decodes_full_audio_only_as_final(monkeypatch):
    engine = bank.Parakeet.__new__(bank.Parakeet)
    inputs = []

    def decode(samples):
        inputs.append(samples)
        return "sí"

    monkeypatch.setattr(engine, "finish", decode)
    samples = [1, 2, 3]
    assert engine.partial(samples, 2) == "sí"
    assert engine.partial(samples, 3) == ""
    assert engine.finish(samples) == "sí"
    assert inputs == [[1, 2], [1, 2, 3]]
