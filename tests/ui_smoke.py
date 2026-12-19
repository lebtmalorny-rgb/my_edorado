"""Optional browser test. Uses a disposable sim array and loopback only."""
from contextlib import closing
from copy import deepcopy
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
    ports[0].update(dynamic=True, addresses=["192.0.1.10/24", "2001:db8:1:2:3:4:5:6/64"])
    def inventory(config, directory):
        return dict(links=deepcopy(ports), editable=True, pending=network.pending(directory), container=False,
                    listen="127.0.0.1", port=8088, routes=[], limited=False)

    with patch.object(network, "enabled", return_value=True), \
            patch.object(network, "inventory", side_effect=inventory), \
            patch.object(network, "run", return_value="") as run, \
            patch.object(network, "bus", return_value='o "/org/freedesktop/NetworkManager/Checkpoint/14"'):
        ui.sampler.sample()
        page.click("#refresh")
        page.click('[data-net-tab="ether"]')
        expect(page.locator("#netPanel")).to_contain_text("ens1")
        expect(page.get_by_role("button", name="Настроить ens2")).to_be_enabled()
        page.click('[data-net-action="edit"][data-name="ens2"]')
        expect(page.locator("#netApply")).to_be_disabled()
        expect(page.locator("#netPlan")).to_contain_text("Изменений нет")
        expect(page.locator("#netRole")).to_have_value("")
        page.fill("#netMtu", "9000")
        expect(page.locator("#netPlan")).to_contain_text("1500 → 9000")
        page.fill("#netMtu", "1500")
        expect(page.locator("#netApply")).to_be_disabled()
        page.fill("#netKey", "unused")
        page.locator("#netKey").press("Enter")
        expect(page.locator("#netKey")).to_have_value("unused")
        page.select_option("#netRole", "management")
        for wrong, label in (("192.0.2.0/24", "адрес сети"), ("192.0.2.255/24", "широковещательный"),
                             ("192.168.100.101/249", "1–32"), ("192.168.100.101/24 192.0.2.5", "1–32")):
            page.fill("#netIP", "")
            page.keyboard.insert_text(wrong)
            expect(page.locator("#netIP")).to_have_value(wrong)
            page.click("#netApply")
            expect(page.locator("#netIP")).to_be_focused()
            expect(page.locator("#netError")).to_contain_text(label)
        page.fill("#netIP", "198.51.100.999/24")
        page.click("#netApply")
        expect(page.locator("#netIP")).to_have_attribute("aria-invalid", "true")
        expect(page.locator("#netIP")).to_have_accessible_name("Адрес IPv4 с префиксом")
        expect(page.locator("#netIP")).to_have_attribute("aria-describedby", "netError")
        expect(page.locator("#netIP")).to_be_focused()
        expect(page.locator("#netDialog")).to_contain_text("255")
        for invalid in ("198.51.100.44/33", "192.0.1.10/24"):
            page.fill("#netIP", invalid)
            page.click("#netApply")
            expect(page.locator("#netIP")).to_have_attribute("aria-invalid", "true")
        for prefix in ("2", "24", "31", "32"):
            page.fill("#netIP", "192.168.100.101/" + prefix)
            page.click("#netApply")
            expect(page.locator("#netKey")).to_be_focused()
        page.fill("#netIP", "")
        page.keyboard.insert_text(" 192.168.100.101/24 ")
        expect(page.locator("#netPlan")).to_contain_text("192.0.2.10/24 → 192.168.100.101/24")
        for gateway in ("192.168.100.101", "192.168.101.1", "192.168.100.1a", "192.168.100.1000"):
            page.fill("#netGateway", gateway)
            page.click("#netApply")
            expect(page.locator("#netGateway")).to_be_focused()
            expect(page.locator("#netGateway")).to_have_attribute("aria-invalid", "true")
        page.fill("#netGateway", " 192.168.100.100 ")
        page.fill("#netRoute", "203.0.113.1/24 192.168.100.2")
        page.click("#netApply")
        expect(page.locator("#netRoute")).to_be_focused()
        page.fill("#netRoute", "203.0.113.0/24 192.168.100.2")
        for mtu in ("1279", "9217", "9e3"):
            page.fill("#netMtu", mtu)
            page.click("#netApply")
            expect(page.locator("#netError")).to_contain_text("1280–9216")
        page.fill("#netMtu", "1500")
        page.fill("#netKey", "wrong")
        page.click("#netApply")
        expect(page.locator("#netError")).to_contain_text("пароль")
        expect(page.locator("#netKey")).to_have_value("")
        assert not run.called
        admin = (root / "network.password").read_text().strip()
        page.fill("#netKey", admin)
        page.click("#netApply")
        expect(page.locator(".netPending")).to_contain_text("подтверждения")
        assert "192.168.100.101/24" in run.call_args_list[0].args
        assert "192.168.100.100" in run.call_args_list[0].args
        expect(page.locator(".netPending")).to_contain_text("203.0.113.0/24")
        expect(page.locator(".netPending")).to_contain_text("192.168.100.100")
        expect(page.locator(".netPending")).to_contain_text("Расхождение")
        page.click("#link-profiles")
        expect(page.locator("[data-select]")).to_be_disabled()
        expect(page.locator("#choices")).to_contain_text("ens2")
        page.click('#choices [data-page="network"]')
        page.reload()
        page.click('[data-net-action="confirm"]')
        for text in ("Запрошено", "Управление", "Сейчас на узле", "192.0.2.10/24", "192.168.100.100",
                     "203.0.113.0/24", "192.168.100.2", "Автооткат"):
            expect(page.locator("#netDialog")).to_contain_text(text)
        page.click("#netCancel")
        page.click('[data-net-action="rollback"]')
        page.fill("#netKey", admin)
        page.click("#netApply")
        expect(page.locator(".netPending")).to_have_count(0)
        # A second session changes the IPv4 on the same UUID while this one is paused.
        page.click("#pause")
        page.click('[data-net-action="edit"][data-name="ens2"]')
        page.fill("#netMtu", "9000")
        page.fill("#netKey", admin)
        other = page.context.browser.new_page(ignore_https_errors=True)
        other.goto(page.url)
        other.fill("#password", (root / "monitor.password").read_text().strip())
        other.click("#login button")
        other.click('[data-net-action="edit"][data-name="ens2"]')
        other.select_option("#netRole", "iscsi")
        other.fill("#netIP", "198.51.100.44/24")
        other.fill("#netKey", admin)

        def change_ip(*args):
            if "modify" in args and "ipv4.addresses" in args:
                ports[1]["addresses"] = [args[args.index("ipv4.addresses") + 1]]
            return ""

        run.side_effect = change_ip
        other.click("#netApply")
        other.click('[data-net-action="confirm"]')
        other.fill("#netKey", admin)
        other.click("#netApply")
        expect(other.locator(".netPending")).to_have_count(0)
        other.close()
        before = run.call_count
        with page.expect_response("**/api/network") as conflict:
            page.click("#netApply")
        assert conflict.value.status == 409 and run.call_count == before
        expect(page.locator("#netConflict")).to_contain_text("198.51.100.44")
        expect(page.locator("#netConflict")).to_contain_text("9000")
        expect(page.locator("#netApply")).to_be_disabled()
        expect(page.locator("#netKey")).to_have_value("")
        page.click("#netRebase")
        expect(page.locator("#netMtu")).to_have_value("9000")
        expect(page.locator("#netIP")).to_have_value("198.51.100.44/24")
        page.fill("#netKey", admin)
        page.click("#netApply")
        expect(page.locator(".netPending")).to_contain_text("9000")
        assert "ipv4.addresses" not in run.call_args_list[-2].args
        assert ports[1]["addresses"] == ["198.51.100.44/24"]
        page.click('[data-net-action="rollback"]')
        page.fill("#netKey", admin)
        page.click("#netApply")
        expect(page.locator(".netPending")).to_have_count(0)
        page.click("#pause")
        for kind, target in (("vlan", "vlan120"), ("bond", "bond0")):
            page.click(f'[data-net-action="{kind}"]')
            if kind == "vlan":
                for vlan in ("0", "4095"):
                    page.fill("#netVlan", vlan)
                    page.click("#netApply")
                    expect(page.locator("#netError")).to_contain_text("1–4094")
                page.fill("#netVlan", "120")
            page.fill("#netIP", "203.0.113.15/24")
            page.fill("#netKey", admin)
            page.click("#netApply")
            expect(page.locator(".netPending")).to_contain_text(target)
            page.reload()
            expect(page.locator(".netPending")).to_contain_text("203.0.113.15/24")
            expect(page.locator(".netPending")).to_contain_text("ens1")
            if kind == "bond":
                expect(page.locator(".netPending")).to_contain_text("ens2")
            expect(page.locator("#netCountdown")).to_contain_text("Осталось")
            expect(page.get_by_role("button", name="Сохранить " + target)).to_be_visible()
            page.click('[data-net-action="rollback"]')
            page.fill("#netKey", admin)
            page.click("#netApply")
            expect(page.locator(".netPending")).to_have_count(0)
        ports[2]["addresses"].append("192.0.3.11/24")
        ui.sampler.sample()
        page.click("#refresh")
        expect(page.locator("#netPanel")).to_contain_text("192.0.3.11/24")
        expect(page.locator('[data-net-action="edit"][data-name="ens3"]')).to_have_count(0)
        expect(page.locator("#netPanel")).to_contain_text("несколько IPv4")
        for width in (320, 390, 1280):
            page.set_viewport_size(dict(width=width, height=844))
            row = page.locator(".netLinks tbody tr").first
            expect(row.locator(".mac")).to_have_text(ports[0]["mac"])
            expect(row.locator(".ipv4")).to_contain_text("192.0.1.10/24")
            expect(row.locator(".ipv4")).to_contain_text("Динамический")
            expect(row.locator(".ipv6")).to_have_text("2001:db8:1:2:3:4:5:6/64")
            assert row.evaluate("el => el.closest('.table').scrollWidth <= el.closest('.table').clientWidth")
        page.set_viewport_size(dict(width=390, height=844))
        for kind in ("bond", "vlan"):
            page.click(f'[data-net-action="{kind}"]')
            expect(page.locator("#netDialog")).to_be_visible()
            if kind == "bond":
                page.select_option("#netSecond", "ens1")
                page.click("#netApply")
                expect(page.locator("#netSecond")).to_have_attribute("aria-invalid", "true")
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

    expect(page.locator("#title")).to_have_text("Обзор системы")
    expect(page.locator("#workload")).to_contain_text("Симуляция")
    expect(page.locator("#link-dashboard")).to_have_attribute("aria-current", "page")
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
    # The sampler appends its in-memory alerts to the returned snapshot.
    # Return a new dictionary per poll, as the real monitor does.
    with patch("dorado.monitor.snapshot", side_effect=lambda *_: deepcopy(data)):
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
    dashboard(ui, page, A, B)
    page.click("#refresh")
    expect(page.locator("#perfPorts")).to_contain_text(A)
    expect(page.locator("#perfPorts")).to_contain_text("+2")
    page.select_option("#perfScope", "fc", timeout=2500)
    expect(page.locator("#perfCharts")).to_contain_text(A)
    expect(page.locator("#perfCharts")).to_contain_text(B)
    expect(page.locator("#perfCharts svg.plot")).to_have_count(4)
    page.select_option("#perfScope", "pool:0")
    expect(page.locator("#perfPorts")).to_contain_text("выбранного пула")
    expect(page.locator("#perfCharts")).to_contain_text(A)
    expect(page.locator("#perfCharts svg.plot")).to_have_count(4)
    expect(page.locator("#perfCharts svg.plot").last.locator("path.trace")).to_have_count(2)
    page.click("#link-events")
    expect(page.locator("#results")).to_contain_text("CRC +2")
    page.click("#link-performance")
    page.click(f'#perfPorts [data-scope="fc:{A}"]')
    expect(page.locator("#perfScope")).to_have_value("fc:" + A)
    expect(page.locator("#perfCharts")).to_contain_text("80")
    expect(page.locator("#perfCharts")).to_contain_text("кадр")
    expect(page.locator("#perfCharts svg.plot path.trace").first).to_be_visible()
    expect(page.locator("#perfPoint")).to_be_visible()
    page.locator("#perfPoint").press("ArrowLeft")
    expect(page.locator("#pointValues")).to_contain_text("МиБ/с")
    expect(page.locator("#pointTime")).to_contain_text("Выбран замер")
    expect(page.locator("#perfPorts")).to_contain_text("Последний опрос")
    expect(page.locator(".perfErrors")).to_contain_text("Последний опрос")
    expect(page.locator("#perfCharts .perfLegend .line1").first).to_contain_text("Чтение")
    expect(page.locator("#pointDetails")).not_to_have_attribute("open", "")
    page.click("#pointDetails summary")
    expect(page.locator("#pointValues")).to_be_visible()
    page.locator("#perfPoint").focus()
    # The previous measurement differs from the latest. The legend must follow the cursor.
    expect(page.locator("#perfCharts .perfLegend b").first).to_have_text("9")
    selected = page.input_value("#perfPoint")
    with page.expect_response("**/api/state?performance=fc:" + A):
        page.evaluate("document.getElementById('refresh').click()")
    expect(page.locator("#perfPoint")).to_be_focused()
    expect(page.locator("#pointValues")).to_be_visible()
    expect(page.locator("#perfPoint")).to_have_value(selected)
    page.click("#portEvents")
    expect(page.locator("#listContext")).to_contain_text(A)
    expect(page.locator("#results")).to_contain_text("CRC +2")
    expect(page.locator("#results")).not_to_contain_text(B)
    expect(page.locator("#results .event")).to_have_count(2)
    page.go_back()
    expect(page.locator("#perfPoint")).to_be_visible()
    expect(page.locator("#perfPoint")).to_have_value(selected)
    expect(page.locator("#perfScope")).to_have_value("fc:" + A)
    page.click("#latestPoint")
    expect(page.locator("#pointTime")).to_contain_text("Последний замер")
    expect(page.locator("#perfPoint")).to_be_focused()
    page.select_option("#perfScope", "lun:" + lun["WWN"])
    expect(page.locator("#perfPorts")).to_contain_text("LUN")
    expect(page.locator("#perfCharts")).to_contain_text("100")
    page.select_option("#perfScope", "disk")
    expect(page.locator("#perfCharts")).to_contain_text("Средняя задержка")
    expect(page.locator("#utilScale")).to_be_enabled()
    axis = page.locator("#perfCharts section").last.locator(".graph span").first
    expect(axis).to_have_text("100")
    page.locator("#perfPoint").press("ArrowLeft")
    when = page.inner_text("#pointTime")
    page.click("#utilScale")
    expect(axis).to_have_text("4,1")
    assert page.inner_text("#pointTime") == when
    page.click("#utilScale")
    expect(axis).to_have_text("100")
    assert page.inner_text("#pointTime") == when
    page.set_viewport_size(dict(width=390, height=844))
    assert page.evaluate("document.body.scrollWidth") == 390
    page.select_option("#perfScope", "fc:" + B)
    expect(page.locator("#perfCharts")).to_contain_text("20")
    assert page.evaluate("document.body.scrollWidth") == 390
    page.set_viewport_size(dict(width=320, height=844))
    assert page.locator(".perfErrors .table").evaluate("el => el.scrollWidth <= el.clientWidth")
    expect(page.locator(".perfErrors th").nth(1)).to_have_css("white-space", "nowrap")
    assert not any(x in page.inner_text("#performance") for x in ("NaN", "undefined", "Infinity"))
    page.set_viewport_size(dict(width=1280, height=800))
    array.execute("DELETE", "lun/" + lun["ID"])
    ui.sampler.sample()
    page.click("#refresh")
    expect(page.locator("#perfInfo")).to_contain_text("недоступен")
    expect(page.locator("#perfCharts svg")).to_have_count(0)
    page.select_option("#perfScope", "array")
    expect(page.locator("#performance")).to_contain_text("Симуляция")


def dashboard(ui, page, a, b):
    page.click("#link-dashboard")
    expect(page.locator("#workload")).to_contain_text("100")
    expect(page.locator("#workload svg.plot")).to_have_count(1)
    expect(page.locator("#issues")).to_contain_text("CRC +2")
    expect(page.locator("#storagePorts")).to_contain_text(b)
    expect(page.locator("#overview")).to_contain_text("fc <test>")
    page.locator("#storagePorts .portlink[data-scope]").first.focus()
    with page.expect_response("**/api/state?performance=array"):
        page.evaluate("document.getElementById('refresh').click()")
    expect(page.locator("#storagePorts .portlink[data-scope]").first).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#perfScope")).to_have_value("fc:" + a)
    page.go_back()
    expect(page.locator("#overview")).to_be_visible()
    page.locator("#overview [data-page=pool]").press("Enter")
    expect(page.get_by_role("dialog")).to_contain_text("Серийный номер")
    page.keyboard.press("Escape")
    expect(page.locator("#overview [data-page=pool]")).to_be_focused()

    # Check an independent link failure, a missing interval and a measured zero.
    interrupted = deepcopy(ui.sampler.report("array"))
    interrupted["ports"][1]["status"] = "Linkdown"
    interrupted["network"].update(limited=True, links=[])
    interrupted["performance"]["array"].update(read_mib_s=None, write_mib_s=0, status="unavailable")
    interrupted["trend"]["points"][60]["read_mib_s"] = None
    page.route("**/api/state*", lambda route: route.fulfill(json=interrupted))
    page.click("#refresh")
    expect(page.locator("#issues")).to_contain_text("Нет сигнала")
    expect(page.locator("#issues")).to_contain_text("CRC +2")
    expect(page.locator("#workload .rates b").nth(0)).to_have_text("—")
    expect(page.locator("#workload .rates b").nth(1)).to_have_text("0")
    assert page.locator("#workload .trace.line1").get_attribute("d").count("M") == 2
    expect(page.locator("#workload .legend.line1")).to_contain_text("Чтение")
    expect(page.locator("#workload .legend.line2")).to_contain_text("Запись")
    expect(page.locator(".ring .ringDivider")).to_have_count(2)
    expect(page.locator('#inventory [data-page="network"]')).to_contain_text("Нет данных")
    page.click("#link-ports")
    expect(page.locator("#title")).to_have_text("Порты")
    page.fill("#filter", a)
    expect(page.locator("#results")).not_to_contain_text(b)
    page.click("#link-dashboard")
    page.locator("#issues button", has_text="Нет сигнала").click()
    expect(page.locator("#contextText")).to_contain_text("Нет сигнала")
    expect(page.locator("#contextText")).to_contain_text(b)
    expect(page.locator("#results")).to_contain_text(b)
    expect(page.locator("#results")).not_to_contain_text(a)
    page.go_back()
    expect(page.locator("#issues button", has_text="Нет сигнала")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#contextText")).to_contain_text(b)
    interrupted["ports"][1]["status"] = "Online"
    page.click("#refresh")
    expect(page.locator("#contextText")).to_contain_text("В сети")
    page.click("#restoreFilter")
    expect(page.locator("#filter")).to_have_value(a)
    page.click("#link-dashboard")
    page.unroute("**/api/state*")

    # Simulate an empty LIO guest with a measurable pool disk, then lose the sampler.
    current = deepcopy(ui.sampler.report("disk"))
    current.update(ports=[], volumes=[], used=0, provisioned=0, events=[])
    current["performance"]["array"] = dict(status="unmapped")
    current["performance"]["disk"]["name"] = "sda"
    current["pool"] = "Длинное-имя-пула-" * 6
    page.route("**/api/state*", lambda route: route.fulfill(json=current))
    page.click("#refresh")
    expect(page.locator("#workload")).to_contain_text("sda")
    expect(page.locator("#workload")).to_contain_text("Нет экспортированных LUN")
    expect(page.locator("#workload")).to_contain_text("50")
    expect(page.locator("#issues")).to_be_hidden()
    expect(page.locator(".ring .ringDivider")).to_have_count(0)
    page.click("#link-performance")
    expect(page.locator("#perfEmpty")).to_be_visible()
    assert page.inner_text("#performance").count("Нет экспортированных LUN") == 1
    expect(page.locator("#perfCharts section")).to_have_count(0)
    page.click("#perfEmpty button")
    expect(page.locator("#perfScope")).to_have_value("disk")
    disk = current["performance"]["disk"]
    points = current["trend"]["points"]
    original = deepcopy(points)
    for point in points:
        point.update(status="ok", read_iops=0, write_iops=0, iops=0, util_pct=0,
                     await_ms=None, read_await_ms=None, write_await_ms=None, io_kib=None)
    disk.update(points[-1])
    page.click("#refresh")
    expect(page.locator("#perfCharts")).to_contain_text("Нет завершённых операций")
    assert "нет операций" in page.get_attribute("#perfPoint", "aria-valuetext")
    latency = page.locator("#perfCharts section").nth(2)
    expect(latency.locator(".perfLegend")).to_be_hidden()
    points[-1].update(status="ok", iops=8, read_iops=8, await_ms=3, read_await_ms=3)
    disk.update(points[-1])
    page.click("#refresh")
    expect(latency.locator(".perfLegend")).to_contain_text("нет записи")
    expect(latency.locator(".line1 b")).to_have_text("3")
    points[-1].update(status="reset", iops=None, read_iops=None, write_iops=None,
                      await_ms=None, read_await_ms=None)
    disk.update(points[-1])
    page.click("#refresh")
    expect(latency).to_contain_text("Счётчики сброшены")
    points[-1].update(status="unavailable", iops=None, read_iops=None, write_iops=None)
    disk.update(points[-1])
    page.click("#refresh")
    expect(page.locator("#perfCharts")).to_contain_text("Нет данных счётчика")
    points[:] = original
    disk.update(original[-1], name="sda")
    page.click("#link-dashboard")
    expect(page.locator("#overview")).to_be_visible()
    for width in (320, 390, 768, 1024):
        page.set_viewport_size(dict(width=width, height=850))
        expect(page.locator("#clock")).to_be_visible()
        assert page.evaluate("document.body.scrollWidth") == width, width
    page.set_viewport_size(dict(width=1280, height=800))
    page.evaluate("document.body.style.zoom = '200%'")
    assert page.evaluate("document.documentElement.scrollWidth") == 1280
    page.evaluate("document.body.style.zoom = ''")
    page.click("#pause")
    expect(page.locator("#clock")).to_contain_text("Пауза")
    page.unroute("**/api/state*")
    page.route("**/api/state*", lambda route: route.fulfill(status=503))
    page.click("#pause")
    expect(page.locator("#notice")).to_contain_text("последн")
    expect(page.locator("#health")).not_to_contain_text("REST доступен")
    expect(page.locator("#workload")).to_contain_text("sda")
    page.click("#link-profiles")
    expect(page.locator("[data-select]")).to_be_disabled()
    expect(page.locator("#choices")).to_contain_text("Обновите")
    page.unroute("**/api/state*")
    page.click("#refresh")
    expect(page.locator("#notice")).to_be_hidden()
    expect(page.locator("#health")).to_contain_text("REST доступен")
    page.click("#link-performance")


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
    page.route("**/api/profile", lambda route: route.abort("connectionclosed"))
    page.fill("#adminKey", (root / "profile.password").read_text().strip())
    page.click("#apply")
    expect(page.locator("#verifyProfile")).to_be_visible()
    page.click("#cancel")
    expect(page.locator("[data-select]")).to_be_disabled()
    page.click("#checkActive")
    expect(page.locator("#profileMessage")).to_contain_text("Переход не подтверждён")
    assert array.db["dorado_profile"] == "v6"
    page.unroute("**/api/profile")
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
        if profile == "v3":
            page.evaluate("document.getElementById('pause').click()")
            def drop_reply(route):
                assert route.fetch().status == 200
                route.abort("connectionclosed")
            page.route("**/api/profile", drop_reply)
            page.click("#apply")
            expect(page.locator("#verifyProfile")).to_be_visible()
            expect(page.locator("#apply")).to_be_disabled()
            page.click("#verifyProfile")
            page.unroute("**/api/profile")
            expect(page.locator("#profileMessage")).to_contain_text("Повторная смена не требуется")
            page.click("#pause")
        else:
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


def pool_browser(root, array, ui, page):
    errors = []
    page.on("pageerror", lambda error: errors.append(error.message))
    for ident, name in [("0", "db-main"), ("7", "data-backup")]:
        array.execute("POST", "lun", body=dict(NAME=name, PARENTID=ident, CAPACITY=2**21))
    ui.sampler.sample()
    page.goto(f"https://127.0.0.1:{ui.server_port}/")
    page.fill("#password", (root / "monitor.password").read_text().strip())
    page.click("#login button")
    expect(page.locator("#poolTable tbody tr")).to_have_count(2)
    expect(page.get_by_role("button", name="Графики · Backup · ID 7")).to_be_visible()
    expect(page.locator("#capacity")).to_contain_text("34 ГиБ")
    page.click('#poolTable [data-page="dashboard/7"]')
    expect(page.locator("#poolSelector")).to_have_value("7")
    expect(page.locator("#capacity")).to_contain_text("50%")
    expect(page.locator("#recentVolumes")).not_to_contain_text("db-main")
    expect(page.locator('#inventory path[d=undefined]')).to_have_count(0)
    expect(page.locator('#recentVolumes button.more')).to_have_attribute("aria-label", "Все · Тома")
    page.click('#inventory [data-page="volumes/7"]')
    expect(page.locator("#results tbody tr")).to_have_count(1)
    expect(page.locator("#results")).to_contain_text("data-backup")
    page.click("#link-snapshots")
    expect(page.locator("#title")).to_have_text("Снимки")
    expect(page.locator("#poolSelector")).to_have_value("7")
    page.click("#link-volumes")
    expect(page.locator("#title")).to_have_text("Тома")
    expect(page.locator("#poolSelector")).to_have_value("7")
    page.select_option("#poolSelector", "")
    expect(page.locator("#results tbody tr")).to_have_count(2)
    data = deepcopy(ui.sampler.report("array"))
    data["volumes"][0]["hosts"] = ["compute-01"]
    data["volumes"][1]["healthy"] = False
    data["events"] = [dict(at=data["at"], action="attach", kind="mapping",
                          name="db-main", host="compute-01"),
                      dict(at=data["at"], action="link", kind="port",
                           name="test-port", status="Linkdown")]
    page.route("**/api/state*", lambda route: route.fulfill(json=data))
    page.click("#refresh")
    expect(page.locator("#results")).to_contain_text("Ошибка")
    expect(page.locator("#statusFilter")).to_contain_text("Ошибка · 1")
    page.select_option("#statusFilter", "Ошибка")
    expect(page.locator("#results tbody tr")).to_have_count(1)
    expect(page.locator("#results")).to_contain_text("data-backup")
    page.select_option("#statusFilter", "")
    page.fill("#filter", "null")
    expect(page.locator("#results tbody tr")).to_have_count(0)
    for query, name in [("ошибка", "data-backup"), ("Назначен", "db-main")]:
        page.fill("#filter", query)
        expect(page.locator("#results tbody tr")).to_have_count(1)
        expect(page.locator("#results")).to_contain_text(name)
    page.click("#link-dashboard")
    page.locator("#issues button", has_text="Тома с ошибками").click()
    expect(page.locator("#results")).to_contain_text("data-backup")
    expect(page.locator("#results")).not_to_contain_text("db-main")
    page.click("#link-events")
    expect(page.locator("#results")).to_contain_text("Назначение создано")
    page.fill("#filter", "Нет сигнала")
    expect(page.locator("#results")).to_contain_text("test-port")
    expect(page.locator("#results .event")).to_have_count(1)
    page.unroute("**/api/state*")
    page.click("#link-pools")
    expect(page.locator("#title")).to_have_text("Пулы хранения")
    page.fill("#filter", "Backup")
    expect(page.locator("#results tbody tr")).to_have_count(1)
    with page.expect_response("**/api/state?performance=pool:7") as response:
        page.click('#results [data-page="performance/pool:7"]')
    assert response.value.json()["trend"]["points"][-1]["used_bytes"] == 2**30
    expect(page.locator("#perfScope")).to_have_value("pool:7")
    page.reload()
    expect(page.locator("#perfScope")).to_have_value("pool:7")
    page.goto(f"https://127.0.0.1:{ui.server_port}/#dashboard/99")
    expect(page.locator("#poolMissing")).to_be_visible()
    expect(page.locator("#overview")).to_be_hidden()
    page.select_option("#poolSelector", "")
    expect(page.locator("#poolTable")).to_be_visible()
    for width in (320, 390, 768, 1280):
        page.set_viewport_size(dict(width=width, height=840))
        assert page.evaluate("document.body.scrollWidth") == width
    page.close()
    assert not errors, errors


def run(root, browser, multiple=False):
    initialize(root)
    config = dict(EXAMPLE, port=0)
    if multiple:
        from test_pools import multi
        config = multi(config)
    array = Array(root / "data", config)
    with closing(array.storage.lock), Server(array, root) as rest, Console(("127.0.0.1", 0), root) as ui:
        save(root / "config.json", dict(config, port=rest.server_port))
        workers = [threading.Thread(target=s.serve_forever, daemon=True) for s in (rest, ui)]
        for worker in workers:
            worker.start()
        try:
            ui.sampler.sample()
            page = browser.new_page(ignore_https_errors=True)
            if multiple:
                pool_browser(root, array, ui, page)
            else:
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
            run(Path(folder) / "multiple", chromium, multiple=True)
    print("Overview, freshness, keyboard, FC performance, profiles, network, rollback, journal and mobile layout OK")
