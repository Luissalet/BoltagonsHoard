from boltagon_hoard.rules.phrases import CASES


def test_probar_routes_and_shared_theme(client):
    assert 'href="/probar"' in client.get("/").text
    for path in ("/probar", "/probar/"):
        page = client.get(path)
        assert page.status_code == 200
        assert client.head(path).status_code == 200
        for asset in ("/hoard-theme.css", "/probar.css", "/probar.js"):
            assert f'"{asset}"' in page.text
            assert client.get(asset).status_code == 200
    theme = client.get("/hoard-theme.css")
    assert theme.headers["content-type"].startswith("text/css")
    assert client.head("/hoard-theme.css").headers["content-type"].startswith("text/css")
    assert "--hoard-font-sans" in theme.text


def test_browser_and_agents_get_the_canonical_phrase_bank(client, tmp_path):
    expected = {"cases": CASES}
    assert len({case["case"] for case in CASES}) == len(CASES)
    assert client.get("/api/probar/cases").json() == expected

    tools = client.get("/api/agent/tools").json()
    tool = next(tool for tool in tools["tools"] if tool["name"] == "dictation_phrase_bank")
    assert tool["annotations"]["readOnlyHint"]

    token = (tmp_path / "mcp-token").read_text().strip()
    call = client.post(
        "/api/agent/call",
        json={"name": tool["name"], "arguments": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert call.status_code == 200, call.text
    assert call.json() == expected
