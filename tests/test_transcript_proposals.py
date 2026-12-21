"""An agent corrects a transcript as a proposal: the person keeps some changes, discards others and undoes one."""

import pytest

from boltagon_hoard.transcripts import realigned

SEGMENTS = [
    {"key": "a", "start_ms": 0, "end_ms": 2000, "text": "Hay que avisar a portones ribas", "speaker": "Voz 1"},
    {"key": "b", "start_ms": 2100, "end_ms": 4000, "text": "Tienen la garantía hasta marzo.", "speaker": "Voz 1"},
    {"key": "c", "start_ms": 4100, "end_ms": 5000, "text": "eh vale", "speaker": "Voz 2"},
]


@pytest.fixture
def agent(client, tmp_path):
    token = (tmp_path / "mcp-token").read_text().strip()

    def call(name, arguments, **headers):
        response = client.post("/api/agent/call", json={"name": name, "arguments": arguments},
                               headers={"Authorization": f"Bearer {token}", "X-Agent-Id": "ayudante", "X-Agent-Session": "s1", **headers})
        assert response.status_code == 200, response.text
        body = response.json()
        return body.get("result", body)

    return call


def test_corrections_wait_for_the_person_and_each_one_is_decided_apart(client, agent):
    made = client.post("/api/transcripts", json={"title": "Junta", "segments": SEGMENTS}).json()
    ref, address = {"transcript_id": made["id"]}, f"hoard://boltagon/transcript/{made['id']}"
    opened = agent("proposal_open", {"uri": address, "request": "Corrige los nombres y pon quién habla"})
    pid = opened.get("id") or opened["proposal"]["id"]
    agent("transcript_edit", {**ref, "action": "edit", "key": "a", "text": "Hay que avisar a Portones Rivas."})
    agent("transcript_edit", {**ref, "action": "edit", "key": "b", "speaker": "Carmen"})
    agent("transcript_edit", {**ref, "action": "remove", "key": "c"})
    branch = agent("transcript_get", ref)
    assert [item["key"] for item in branch["segments"]] == ["a", "b"] and branch["segments"][0]["text"].endswith("Rivas.")
    agent("proposal_ready", {"proposal": pid, "summary": "Un nombre, un hablante y una muletilla"})

    untouched = client.get(f"/api/transcripts/{made['id']}").json()
    assert untouched["segments"] == made["segments"] and untouched["revision"] == made["revision"] and not untouched["can_undo"]

    proposal = client.get(f"/api/family/proposals/{pid}").json()
    proposal = proposal.get("proposal", proposal)
    by_path = {change["path"]: change for change in proposal["changes"]}
    assert set(by_path) == {"segments/a/text", "segments/b/speaker", "segments/c"}
    assert by_path["segments/a/text"]["label"] == "Frase 0:00 · texto"
    done = client.post(f"/api/family/proposals/{pid}/decide", json={
        "keep": [by_path["segments/a/text"]["id"], by_path["segments/c"]["id"]], "discard": [by_path["segments/b/speaker"]["id"]]})
    assert done.status_code == 200, done.text
    view = client.get(f"/api/transcripts/{made['id']}").json()
    assert [item["text"] for item in view["segments"]] == ["Hay que avisar a Portones Rivas.", "Tienen la garantía hasta marzo."]
    assert view["segments"][1]["speaker"] == "Voz 1"
    client.post(f"/api/family/proposals/{pid}/undo", json={"changes": [by_path["segments/c"]["id"]]}).raise_for_status()
    back = client.get(f"/api/transcripts/{made['id']}").json()["segments"]
    assert [item["key"] for item in back] == ["a", "b", "c"] and back[2]["text"] == "eh vale" and back[2]["speaker"] == "Voz 2"


def test_a_corrected_word_keeps_the_times_around_it():
    words = [{"word": word, "start_ms": index * 500, "end_ms": index * 500 + 450, "p": 0.9}
             for index, word in enumerate(["avisar", "a", "portones", "ribas"])]
    fixed = realigned(words, "avisar a Portones Rivas S. L.", 0, 2000)
    assert [word["word"] for word in fixed] == ["avisar", "a", "Portones", "Rivas", "S.", "L."]
    assert fixed[:2] == words[:2] and fixed[2]["start_ms"] == 1000 and fixed[-1]["end_ms"] == 1950
    assert all(left["end_ms"] <= right["start_ms"] + 1 for left, right in zip(fixed, fixed[1:], strict=False))
    added = realigned(words, "hoy avisar a portones ribas mañana", 0, 2000)
    assert [word["word"] for word in added][-1] == "mañana" and added[-1]["end_ms"] <= 2000 and added[1]["start_ms"] >= added[0]["start_ms"]
