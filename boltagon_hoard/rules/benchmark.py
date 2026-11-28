"""Evaluate the actual dictation route against synthetic Spanish text."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import re
import runpy
import statistics
import sys
import tempfile


def _edits(expected, actual) -> tuple[int, int, int]:
    """Minimum edit distance as deletions, insertions and substitutions."""
    previous = [(0, index, 0) for index in range(len(actual) + 1)]
    for row, left in enumerate(expected, 1):
        current = [(row, 0, 0)]
        for column, right in enumerate(actual, 1):
            if left == right:
                current.append(previous[column - 1])
                continue
            deleted, inserted, replaced = previous[column]
            insert_from = current[-1]
            replace_from = previous[column - 1]
            current.append(min(
                (deleted + 1, inserted, replaced),
                (insert_from[0], insert_from[1] + 1, insert_from[2]),
                (replace_from[0], replace_from[1], replace_from[2] + 1),
                key=sum,
            ))
        previous = current
    return previous[-1]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+(?:[.,]\d+)*", text.casefold())


def semantic_result(result: dict) -> dict:
    """Project the wire result onto fields the phrase corpus can compare."""
    values, evidence = {}, {}
    for name, value in result.get("fields", {}).items():
        if isinstance(value, dict) and "value" in value:
            values[name] = value["value"]
            evidence[name] = value.get("quote")
        else:
            values[name] = value
    return {
        "text_clean": result.get("text_clean", result.get("text", "")),
        "fields": values,
        "evidence": evidence,
        "missing": result.get("missing", []),
        "ambiguous": result.get("ambiguous", []),
        "changed": result.get("changed", []),
        "edits": result.get("edits", result.get("operations", [])),
        **({"warnings": result["warnings"]} if "warnings" in result else {}),
    }


def compare(case: dict, output: dict) -> dict:
    expected = case["expected"]
    actual = semantic_result(output)
    scores = {
        key: actual[key] == expected[key]
        for key in ("text_clean", "fields", "missing", "ambiguous", "edits")
    }
    if "warning" in expected and "warnings" in actual:
        scores["warning"] = expected["warning"] in actual["warnings"]
    if "changed" in expected:
        scores["changed"] = sorted(actual["changed"]) == sorted(expected["changed"])
    if "confirmation_required" in expected:
        scores["confirmation_required"] = (
            ("confirmation_required" in actual.get("warnings", [])) == expected["confirmation_required"]
        )
    if "evidence" in expected:
        scores["evidence"] = all(actual["evidence"].get(key) == quote for key, quote in expected["evidence"].items())
    # Every citation returned by the service has to occur literally in its raw transcript.
    if actual["evidence"]:
        scores["literal_quotes"] = all(quote and quote in case["request"]["text"] for quote in actual["evidence"].values())
    wanted_words = _words(expected["text_clean"])
    output_words = _words(actual["text_clean"])
    deletions, insertions, substitutions = _edits(wanted_words, output_words)
    invented = Counter(output_words) - Counter(_words(case["request"]["text"]))
    character_errors = sum(_edits(expected["text_clean"], actual["text_clean"]))
    keys = set(expected["fields"]) | set(actual["fields"])
    return {
        "case": case["case"], "category": case["category"], "transcript": case["request"]["text"],
        "expected": expected, "actual": actual, "matches": scores, "exact": all(scores.values()),
        "word_edits": deletions + insertions + substitutions, "reference_words": len(wanted_words),
        "extra_word_deletions": deletions + substitutions,
        "unwanted_words": insertions + substitutions, "invented_words": sum(invented.values()),
        "character_edits": character_errors, "reference_characters": len(expected["text_clean"]),
        "entities": {key: key in expected["fields"] and key in actual["fields"]
                     and actual["fields"][key] == expected["fields"][key] for key in sorted(keys)},
        "rules_ms": output.get("timings_ms", {}).get("rules"),
    }


def open_session(client, corpus: dict):
    response = client.post("/api/dictation/sessions", json={
        "version": corpus["VERSION"], "schema": corpus["BANK"], "language": "es-ES",
        "context": {"contacts": corpus["CONTACTS"], "accounts": corpus["ACCOUNTS"]},
    })
    if response.status_code == 404:
        return None
    response.raise_for_status()
    session = response.json()
    revision = session["revision"]
    url = f"/api/dictation/sessions/{session['session_id']}/turn"

    def turn(text, field):
        nonlocal revision
        response = client.post(url, json={
            "version": corpus["VERSION"], "text": text, "context": {"field": field}, "revision": revision,
        })
        response.raise_for_status()
        view = response.json()
        revision = view["revision"]
        return view["result"]

    return turn


def evaluate(post, corpus: dict, *, session_turn=None) -> dict:
    results = [compare(case, post(case["request"])) for case in corpus["CASES"]]
    categories = defaultdict(lambda: {"exact": 0, "total": 0})
    entities = defaultdict(lambda: {"exact": 0, "total": 0})
    for result in results:
        categories[result["category"]]["exact"] += result["exact"]
        categories[result["category"]]["total"] += 1
        for name, match in result["entities"].items():
            entities[name]["exact"] += match
            entities[name]["total"] += 1

    tally = {key: sum(result[key] for result in results) for key in (
        "word_edits", "reference_words", "extra_word_deletions", "unwanted_words", "invented_words",
        "character_edits", "reference_characters",
    )}
    series = sorted(result["rules_ms"] for result in results if result["rules_ms"] is not None)
    state = {}
    previous_expected = {}
    steps = []
    for text, field, expected in corpus["TRANSFER_STEPS"]:
        request = {
            "version": corpus["VERSION"], "text": text, "language": "es-ES", "schema": corpus["BANK"],
            "context": {"field": field, "contacts": corpus["CONTACTS"], "accounts": corpus["ACCOUNTS"]},
        }
        changed = [
            name for name in dict.fromkeys([*previous_expected, *expected])
            if previous_expected.get(name) != expected.get(name)
        ]
        if session_turn:
            turn = session_turn(text, field)
            state = semantic_result(turn)["fields"]
            changed_correctly = set(turn["changed"]) == set(changed)
        else:
            patch = semantic_result(post(request))
            for ambiguity in patch["ambiguous"]:
                state.pop(ambiguity["field"], None)
            state.update(patch["fields"])
            changed_correctly = True
        steps.append({
            "text": text, "expected": expected, "actual": dict(state),
            "expected_changed": changed, "exact": state == expected and changed_correctly,
        })
        previous_expected = expected
    return {
        "stage": "text_only_rules", "exact": sum(result["exact"] for result in results), "total": len(results),
        "categories": dict(categories), "entities": dict(entities), **tally,
        "wer": tally["word_edits"] / max(1, tally["reference_words"]),
        "cer": tally["character_edits"] / max(1, tally["reference_characters"]),
        "rules_ms_p50": statistics.median(series) if series else None,
        "rules_ms_p95": series[math.ceil(len(series) * 0.95) - 1] if series else None,
        "state": {"source": "session_api" if session_turn else "caller_accumulation",
                  "exact": sum(step["exact"] for step in steps), "total": len(steps),
                  "final_exact": steps[-1]["exact"], "steps": steps},
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the full JSON result outside the repository.")
    parser.add_argument("--target", type=Path, help="Evaluate another checkout. Invoke this file by path.")
    args = parser.parse_args()
    if args.target and __package__:
        parser.error("Invoke this file by path when using --target")
    if args.target:
        sys.path.insert(0, str(args.target.resolve()))
    corpus = runpy.run_path(str(Path(__file__).with_name("phrases.py")))
    from fastapi.testclient import TestClient
    import boltagon_hoard
    from boltagon_hoard.main import create_app

    with tempfile.TemporaryDirectory(prefix="boltagon-phrases-") as directory:
        os.environ.update({
            "BOLTAGON_DATA_DIR": directory, "HOARD_EVENTS": "0", "HOARD_SKILLS": "0",
            "HOARD_HUB_URL": "http://127.0.0.1:1",
        })
        port = getattr(boltagon_hoard, "DEFAULT_PORT", 5253)
        with TestClient(create_app(), base_url=f"http://127.0.0.1:{port}") as client:
            def post(request):
                response = client.post("/api/dictation/understand", json=request)
                response.raise_for_status()
                return response.json()

            report = evaluate(post, corpus, session_turn=open_session(client, corpus))
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in {"results", "state"}}, indent=2))
    state = report["state"]
    print(f"Accumulated transfer: {state['exact']}/{state['total']}; final exact: {state['final_exact']}")
    failed = [result["case"] for result in report["results"] if not result["exact"]]
    if failed:
        print("Failed cases:", ", ".join(failed))
    return int(bool(failed or state["exact"] != state["total"]))


if __name__ == "__main__":
    raise SystemExit(main())
