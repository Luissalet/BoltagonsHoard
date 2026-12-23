"""The Listen page with a real browser: the list and its order, what fits, a mark, the next thing on its own, another device and no connection."""

import socket
import time
from threading import Thread

import httpx
import pytest
import uvicorn

from boltagon_hoard import listening_list, main
from boltagon_hoard.hub_client import HubClient
from tests.test_listening_list import PAGE, Hub
from tests.test_transcripts import BurstSpeech

pytest.importorskip("playwright")


@pytest.fixture
def site(tmp_path, monkeypatch):
    hub = Hub(tmp_path)
    hub.things["hoard://writer/chapter/3"] = {"title": "La carta", "type": "text", "revision": "r1", "formats": ["text/markdown"], "text": "# La carta\n\n" + "Inés dobló la carta en cuatro. " * 12}
    monkeypatch.setenv("BOLTAGON_READING_ENGINE", "tone-double")
    monkeypatch.setenv("HOARD_HUB_URL", hub.url)
    monkeypatch.setenv("HOARD_COPILOT", "0")
    monkeypatch.setattr(listening_list, "host_stats", lambda: {"cpu_pct": 5})
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main.create_app(port, data_dir=tmp_path / "data", resident_stt=BurstSpeech(), hub_client=HubClient(hub.url)), host="127.0.0.1", port=port, log_level="error"))
    Thread(target=server.run, daemon=True).start()
    with httpx.Client(base_url=f"http://localhost:{port}", timeout=30) as api:
        for _ in range(200):
            try:
                api.get("/api/health")
                break
            except httpx.HTTPError:
                time.sleep(0.05)
        for uri in ("hoard://links/link/1", "hoard://writer/chapter/3", "hoard://baird/recording/3"):
            assert api.post("/api/listening/queue", json={"uri": uri}).status_code == 201
        for _ in range(400):
            if all(item["state"] == "done" for item in api.get("/api/listening/queue").json()["items"]):
                break
            time.sleep(0.05)
        yield api
    server.should_exit = True
    hub.server.shutdown()


@pytest.fixture
def browser():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            made = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        except Error as exc:
            pytest.skip(f"no browser: {exc}")
        yield made
        made.close()


PLAYING = "document.getElementById('player-play').textContent === 'Pausa'"
TITLE = "document.getElementById('player-title').textContent"
AT = "parseInt(document.getElementById('player-time').textContent.split(':')[1], 10)"      # whole seconds of «0:05 / 0:12»


def visit(browser, site, *, phone=False, items=3, offline=False):
    context = browser.new_context(viewport={"width": 390, "height": 844} if phone else {"width": 1440, "height": 900}, locale="es-ES", has_touch=phone, is_mobile=phone)
    if offline:
        context.add_init_script("localStorage.setItem('boltagon.offline', '1')")
    page = context.new_page()
    page.goto(f"{site.base_url}/#/escuchar")
    page.wait_for_function(f"document.querySelectorAll('#queue-list li > a').length >= {items}")
    return page


def titles(page):
    return page.locator("#queue-list li > a").all_inner_texts()


def test_the_list_is_put_in_order_and_plays_on_its_own(site, browser):
    page = visit(browser, site)
    assert titles(page) == ["El faro", "La carta", "Reunión"]
    page.get_by_role("button", name="Subir: Reunión").click()
    page.wait_for_function("document.querySelectorAll('#queue-list li > a')[1].textContent === 'Reunión'")
    page.get_by_role("button", name="Subir: Reunión").click()
    page.wait_for_function("document.querySelector('#queue-list li > a').textContent === 'Reunión'")
    assert site.get("/api/listening/queue").json()["items"][0]["title"] == "Reunión"
    page.locator("#queue-play").click()
    page.wait_for_function(f"{PLAYING} && {TITLE} === 'Reunión'")
    page.wait_for_function(f"{TITLE} === 'El faro'", timeout=20000)                             # the next one starts on its own
    page.wait_for_function("document.getElementById('listen-title').value === 'El faro'")
    page.goto(f"{site.base_url}/#/escuchar")
    page.wait_for_function("document.querySelectorAll('#queue-list li > a').length === 2")      # what was heard leaves the list
    assert site.get("/api/listening/queue").json()["heard"][0]["title"] == "Reunión"


def test_what_is_being_written_survives_a_reload(site, browser):
    page = visit(browser, site)
    page.goto(f"{site.base_url}/#/dictar")
    page.locator("#note-text").fill("Llamar al fontanero")
    page.goto(f"{site.base_url}/#/escuchar/nueva")
    page.locator("#listen-paste").fill("Un texto pegado")
    page.reload()
    assert page.locator("#listen-paste").input_value() == "Un texto pegado"
    page.goto(f"{site.base_url}/#/dictar")
    assert page.locator("#note-text").input_value() == "Llamar al fontanero"
    page.locator("#note-new").click()
    page.reload()
    assert page.locator("#note-text").input_value() == ""


def test_two_windows_correct_the_same_transcript(site, browser):
    made = site.post("/api/transcripts", json={"title": "Junta", "segments": [
        {"start_ms": 0, "end_ms": 900, "text": "uno"}, {"start_ms": 1000, "end_ms": 1900, "text": "dos"}]}).json()
    first, second = visit(browser, site), visit(browser, site)
    texts = []
    for page in (first, second):
        page.goto(f"{site.base_url}/#/t/{made['id']}")
        texts.append(page.locator("#phrases .text"))
        texts[-1].nth(1).wait_for()
    said = lambda: [item["text"] for item in site.get(f"/api/transcripts/{made['id']}").json()["segments"]]

    def write(at, index, text, wanted):
        texts[at].nth(index).fill(text)
        texts[at].nth(index).press("Enter")
        for _ in range(60):
            if said() == wanted:
                return
            time.sleep(0.05)
        raise AssertionError(said())
    write(0, 0, "uno bien", ["uno bien", "dos"])
    write(1, 1, "dos bien", ["uno bien", "dos bien"])        # another phrase: both corrections stay
    texts[0].nth(1).fill("dos mejor")                          # the same one: the person says which
    texts[0].nth(1).press("Enter")
    first.locator("#review-status button").wait_for()
    assert said() == ["uno bien", "dos bien"]
    first.locator("#review-status button").click()
    first.wait_for_function("document.querySelectorAll('#phrases .text')[1].textContent === 'dos mejor'")
    assert said() == ["uno bien", "dos mejor"]


def test_a_mark_and_the_place_reach_the_other_device(site, browser):
    page = visit(browser, site)
    page.locator("#queue-list li > a").first.click()
    page.locator("#listen-lines li .time").nth(1).click()
    page.wait_for_function(PLAYING)
    page.wait_for_timeout(2500)
    page.locator("#player-mark").click()
    page.locator("#listen-marks a").first.wait_for()
    assert "El faro se encendió en 1890" in page.locator("#listen-marks li").first.inner_text()
    page.locator("#player-play").click()
    for _ in range(60):
        if site.get("/api/listening/queue").json()["items"][0]["position_ms"] > 1500:
            break
        time.sleep(0.05)
    phone = visit(browser, site, phone=True)
    phone.locator("#queue-list li > a").first.click()
    phone.wait_for_function(f"{AT} >= 1")
    assert phone.locator("#listen-marks li").count() == 1
    assert phone.evaluate("document.documentElement.scrollWidth") <= 390


def test_what_fits_and_what_is_not_read_can_be_seen(site, browser):
    text = PAGE + "\n\n![La torre de noche](torre.jpg)\n"
    made = site.post("/api/listening/queue", json={"text": text, "title": "Con foto", "when": "now"}).json()["reading"]
    page = visit(browser, site, items=4)
    page.evaluate("document.getElementById('queue-fit').append(new Option('x', '0.4'))")
    page.locator("#queue-fit").select_option("0.4")
    page.wait_for_function("document.querySelectorAll('#queue-list .left-out').length > 0")
    assert " de " in page.locator("#queue-note").inner_text()
    page.goto(f"{site.base_url}/#/escuchar/{made['id']}")
    page.locator("#listen-skipped summary").click()
    assert "La torre de noche" in page.locator("#listen-skipped").inner_text()


def test_the_other_apps_are_searched_from_the_page(site, browser):
    page = visit(browser, site, phone=True)
    page.locator("#from-apps summary").click()
    page.locator("#from-list button").first.wait_for()
    page.locator("#from-list").get_by_role("button", name="Quitar de la lista: La carta").click()
    page.locator("#from-list").get_by_role("button", name="Añadir: La carta").wait_for()
    page.locator("#from-search").fill("carta")
    page.wait_for_function("document.querySelectorAll('#from-list button').length === 1")
    page.locator("#from-list").get_by_role("button", name="Añadir: La carta").click()
    page.locator("#from-list").get_by_role("button", name="Quitar de la lista: La carta").wait_for()
    assert [item["title"] for item in site.get("/api/listening/queue").json()["items"]] == ["El faro", "Reunión", "La carta"]
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_without_a_connection_the_list_still_plays_and_what_was_done_is_sent_later(site, browser):
    page = visit(browser, site, phone=True, offline=True)
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    page.locator("#queue-keep").click()
    page.wait_for_function("document.getElementById('queue-kept').textContent.startsWith('3 de 3')", timeout=20000)
    page.context.set_offline(True)
    page.reload()
    page.wait_for_function("document.querySelectorAll('#queue-list li > a').length === 3")
    page.locator("#queue-list li > a").nth(1).click()
    page.locator("#listen-lines li").first.wait_for()
    page.locator("#player-play").click()
    page.wait_for_function(f"{AT} >= 3")
    page.locator("#player-mark").click()
    page.locator("#player-play").click()
    second = site.get("/api/listening/queue").json()["items"][1]
    assert second["position_ms"] == 0 and not site.get(f"/api/listening/{second['id']}").json()["marks"]
    page.context.set_offline(False)
    page.evaluate("window.dispatchEvent(new Event('online')); window.hoardOffline.flush()")
    for _ in range(200):
        view = site.get(f"/api/listening/{second['id']}").json()
        if view["marks"] and view["position_ms"] > 2000:
            break
        time.sleep(0.05)
    assert view["marks"] and view["position_ms"] > 2000 and view["place_by"] in ("pc", "phone")
