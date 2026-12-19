"""Optional browser test. Uses a disposable sim array and loopback only."""
from contextlib import closing
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from dorado.__main__ import EXAMPLE, initialize
from dorado import network
from dorado.model import Array
from dorado.monitor import Console
from dorado.server import Server
from dorado.storage import save


def network_form(root, ui, page):
    # Mock only the OS boundary. Exercise the actual TLS, admin socket and form.
    ports = [dict(name="ens" + str(i), kind="ether", addresses=[f"192.0.{i}.10/24"],
                  mac="52:54:00:11:00:0" + str(i), admin=True, carrier=i != 3, roles=[],
                  mtu=1500, driver="virtio_net", speed=10000, uuid=f"12345678-abcd-1234-1234-1234567890a{i}")
             for i in range(1, 4)]
    def inventory(config, directory):
        return dict(links=ports, editable=True, pending=network.pending(directory), container=False,
                    listen="127.0.0.1", port=8088, routes=[], limited=False)

    with patch.object(network, "enabled", return_value=True), \
            patch.object(network, "inventory", side_effect=inventory), \
            patch.object(network, "run", return_value="") as run, \
            patch.object(network, "bus", return_value='o "/org/freedesktop/NetworkManager/Checkpoint/14"'):
        ui.sampler.sample()
        page.click("#refresh")
        page.click('[data-net-tab="ether"]')
        expect(page.locator("#netPanel")).to_contain_text("ens1")
        page.click('[data-net-action="edit"][data-name="ens2"]')
        page.fill("#netIP", "198.51.100.44/24")
        page.fill("#netKey", "wrong")
        page.click("#netApply")
        expect(page.locator("#netError")).to_contain_text("пароль")
        expect(page.locator("#netKey")).to_have_value("")
        assert not run.called
        admin = (root / "network.password").read_text().strip()
        page.fill("#netKey", admin)
        page.click("#netApply")
        expect(page.locator(".netPending")).to_contain_text("подтверждения")
        assert "198.51.100.44/24" in run.call_args_list[0].args
        page.reload()
        page.click('[data-net-action="rollback"]')
        page.fill("#netKey", admin)
        page.click("#netApply")
        expect(page.locator(".netPending")).to_have_count(0)
        page.set_viewport_size(dict(width=390, height=844))
        for kind in ("bond", "vlan"):
            page.click(f'[data-net-action="{kind}"]')
            expect(page.locator("#netDialog")).to_be_visible()
            assert page.evaluate("document.body.scrollWidth") == 390
            page.click("#netCancel")
        for tab in ("ether", "virtual", "routes", "fc", "iscsi", "cinder"):
            page.click(f'[data-net-tab="{tab}"]')
            assert page.evaluate("document.body.scrollWidth") == 390
        page.set_viewport_size(dict(width=1280, height=800))
    ui.sampler.sample()


def performance(root, array, ui, page):
    from dorado.monitor import snapshot
    from dorado.performance import Performance
    from test_performance import A, B, counters
    from dorado.target import wwpn

    page.click("#link-performance", timeout=2400)
    expect(page.locator("#performance")).to_contain_text("Симуляция")
    expect(page.locator("#performance")).to_contain_text("IOPS")
    lun = array.execute("POST", "lun", body=dict(NAME="fc <test>", PARENTID="0", CAPACITY=128))
    sys = root / "sys"
    data = snapshot(root)
    data.update(mode="lio")
    data["volumes"][0]["paths"] = [dict(protocol="FC", target_wwn=p) for p in (A, B)]
    for i, port in enumerate((A, B)):
        data["ports"][i].update(status="Online", speed="8 Gbit")
        data["network"]["fc"][port] = dict(host="host" + str(i))
    sample = Performance(sys=sys)
    device = root.stat().st_dev
    disk = sys / "dev/block" / f"{os.major(device)}:{os.minor(device)}"
    base = sys / "kernel/config/target"
    core = base / "core" / f"fileio_{10000 + int(data['device'][:6], 16)}"
    start = data["at"] - 360
    with patch("dorado.monitor.snapshot", return_value=data):
        for i in range(121):
            data["at"] = start + i * 3
            swing = 3 * (i % 6)
            counts = dict(read_mbytes=24 * i + swing, write_mbytes=9 * i)
            counters(core / ("dl_" + lun["WWN"]) / "statistics/scsi_lu", num_cmds=300 * i, **counts)
            for j, port in enumerate((A, B)):
                path = base / "qla2xxx" / wwpn(port) / "tpgt_1/lun/lun_1/statistics/scsi_tgt_port"
                counters(path, in_cmds=(240 if j == 0 else 60) * i,
                         read_mbytes=18 * i + swing if j == 0 else 6 * i, write_mbytes=(6 if j == 0 else 3) * i)
                counters(sys / f"class/fc_host/host{j}/statistics", tx_frames=3000 * i, rx_frames=900 * i,
                         invalid_crc_count=2 if i == 120 and j == 0 else 0, link_failure_count=0)
            counters(disk, stat=f"{i*90} 0 {i*49152} {i*90} {i*60} 0 {i*18432} {i*120} 1 {i*123} {i*500}")
            data["performance"] = sample.sample(data, root, i * 3)
            ui.sampler.sample()
    assert len(ui.sampler.report("array")["trend"]["points"]) == 120
    page.click("#refresh")
    expect(page.locator("#perfPorts")).to_contain_text(A)
    expect(page.locator("#perfPorts")).to_contain_text("+2")
    page.select_option("#perfScope", "fc", timeout=2500)
    expect(page.locator("#perfCharts")).to_contain_text(A)
    expect(page.locator("#perfCharts")).to_contain_text(B)
    expect(page.locator("#perfCharts svg.plot")).to_have_count(4)
    page.click("#link-events")
    expect(page.locator("#results")).to_contain_text("CRC +2")
    page.click("#link-performance")
    page.click(f'#perfPorts [data-scope="fc:{A}"]')
    expect(page.locator("#perfScope")).to_have_value("fc:" + A)
    expect(page.locator("#perfCharts")).to_contain_text("80")
    expect(page.locator("#perfCharts")).to_contain_text("кадр")
    expect(page.locator("#perfCharts svg.plot path.trace").first).to_be_visible()
    page.select_option("#perfScope", "lun:" + lun["WWN"])
    expect(page.locator("#perfPorts")).to_contain_text("LUN")
    expect(page.locator("#perfCharts")).to_contain_text("100")
    page.select_option("#perfScope", "disk")
    expect(page.locator("#perfCharts")).to_contain_text("Задержка")
    page.set_viewport_size(dict(width=390, height=844))
    assert page.evaluate("document.body.scrollWidth") == 390
    page.select_option("#perfScope", "fc:" + B)
    expect(page.locator("#perfCharts")).to_contain_text("20")
    assert page.evaluate("document.body.scrollWidth") == 390
    assert not any(x in page.inner_text("#performance") for x in ("NaN", "undefined", "Infinity"))
    page.set_viewport_size(dict(width=1280, height=800))
    array.execute("DELETE", "lun/" + lun["ID"])
    ui.sampler.sample()
    page.click("#refresh")
    expect(page.locator("#performance")).to_contain_text("Симуляция")


def exercise(root, array, ui, page):
    errors = []
    page.on("pageerror", lambda error: errors.append(error.message))
    page.goto(f"https://127.0.0.1:{ui.server_port}/")
    page.fill("#password", (root / "monitor.password").read_text().strip())
    page.click("#login button")
    expect(page.locator(".profileBar")).to_contain_text("V600R005C11")
    performance(root, array, ui, page)
    page.click("#link-network", timeout=1800)
    expect(page.locator("#network")).to_contain_text("Интерфейсы")
    expect(page.locator("#network")).to_contain_text("127.0.0.1")
    for tab, label in [("routes", "Маршруты"), ("fc", "WWPN"), ("iscsi", "Симуляция"),
                       ("virtual", "VLAN"), ("cinder", "os-brick")]:
        page.click(f'[data-net-tab="{tab}"]')
        expect(page.locator("#network")).to_contain_text(label)
    network_form(root, ui, page)
    page.click("#link-dashboard")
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
    print("FC performance, profiles, network tabs, admin auth, pending change, rollback, journal and mobile layout OK")
