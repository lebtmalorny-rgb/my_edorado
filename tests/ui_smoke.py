"""Optional browser test. Uses a disposable sim array and loopback only."""
from contextlib import closing
import os
from pathlib import Path
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

from dorado.__main__ import EXAMPLE, initialize
from dorado.model import Array
from dorado.monitor import Console
from dorado.server import Server
from dorado.storage import save


def exercise(root, array, ui, page):
    errors = []
    page.on("pageerror", lambda error: errors.append(error.message))
    page.goto(f"https://127.0.0.1:{ui.server_port}/")
    page.fill("#password", (root / "monitor.password").read_text().strip())
    page.click("#login button")
    expect(page.locator(".profileBar")).to_contain_text("V600R005C11")
    page.click(".profileBar")
    expect(page.locator("#matrix tbody tr")).to_have_count(7)
    page.click('[data-select="v3"]')
    page.fill("#adminKey", "incorrect")
    page.click("#apply")
    expect(page.locator("#switchError")).to_contain_text("Проверьте")
    admin = (root / "profile.password").read_text().strip()
    page.fill("#adminKey", admin)
    # Simulate a Cinder volume arriving while the operator reads the dialog.
    lun = array.execute("POST", "lun", body=dict(NAME="busy", PARENTID="0", CAPACITY=128))
    page.click("#apply")
    expect(page.locator("#profileMessage")).to_contain_text("занят")
    expect(page.locator("[data-select]")).to_be_disabled()
    assert array.db["dorado_profile"] == "v6"
    array.execute("DELETE", "lun/" + lun["ID"])
    ui.sampler.sample()
    page.click("#refresh")
    for profile in ("v3", "v6"):
        page.click(f'[data-select="{profile}"]')
        page.fill("#adminKey", admin)
        with page.expect_response("**/api/state", timeout=8000):
            ui.sampler.sample()
        page.click("#apply")
        expect(page.locator("#switch")).to_be_hidden()
        expect(page.locator("#adminKey")).to_have_value("")
        expect(page.locator(".choice.active h2")).to_contain_text(profile.upper())
        page.reload()
        expect(page.locator(".choice.active h2")).to_contain_text(profile.upper())
        assert array.db["dorado_profile"] == profile
    page.set_viewport_size(dict(width=390, height=840))
    assert page.evaluate("document.body.scrollWidth") == 390
    page.click("#link-events")
    expect(page.locator("#results")).to_contain_text("V3 → V6")
    page.click("#logout")
    expect(page.locator("#auth")).to_be_visible()
    assert not errors, errors


def run(root, browser):
    initialize(root)
    config = dict(EXAMPLE, port=0)
    array = Array(root / "data", config)
    with closing(array.storage.lock), Server(array, root) as rest, Console(("127.0.0.1", 0), root) as ui:
        save(root / "config.json", dict(config, port=rest.server_port))
        workers = [threading.Thread(target=s.serve_forever, daemon=True) for s in (rest, ui)]
        for worker in workers:
            worker.start()
        try:
            ui.sampler.sample()
            page = browser.new_page(ignore_https_errors=True)
            exercise(root, array, ui, page)
        finally:
            ui.shutdown()
            rest.shutdown()
            for worker in workers:
                worker.join()


if __name__ == "__main__":
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
        with closing(playwright.chromium.launch()) as chromium:
            run(Path(folder), chromium)
    print("Profile selection, conflict, journal and mobile layout OK")
