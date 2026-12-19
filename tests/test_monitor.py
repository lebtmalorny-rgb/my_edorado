"""Exercise the real HTTPS API used by the monitoring page."""
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPSConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from dorado.__main__ import EXAMPLE, initialize
from dorado.model import Array, GIB
from dorado.monitor import Console, Sampler, snapshot
from dorado.server import Server
from dorado.storage import Fault


class UIClient:
    def __init__(self, directory, console):
        self.console = console
        self.context = ssl.create_default_context(cafile=str(directory / "cert.pem"))
        self.cookie = ""
        self.directory = directory

    def request(self, path, payload=None, header="monitor"):
        client = HTTPSConnection("127.0.0.1", self.console.server_port, context=self.context, timeout=4)
        try:
            client.request("GET" if payload is None else "POST", "/api/" + path,
                           body=payload, headers={"X-Dorado": header, "Cookie": self.cookie})
            resp = client.getresponse()
            if resp.getheader("Set-Cookie"):
                self.cookie = resp.getheader("Set-Cookie").split(";", 1)[0]
            return resp.status, json.loads(resp.read())
        finally:
            client.close()

    def login(self):
        code, _ = self.request("login", (self.directory / "monitor.password").read_bytes().strip())
        if code != 200:
            raise RuntimeError("Cannot authenticate local test observer")

    def state(self):
        self.console.sampler.sample()
        code, data = self.request("state")
        if code != 200:
            raise RuntimeError("Unexpected monitor response %s" % code)
        return data


class MonitorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        initialize(self.root)
        self.array = Array(self.root / "data", EXAMPLE)
        self.addCleanup(self.array.storage.lock.close)

    def test_lab_http_login_and_https_sessions_are_separate(self):
        with Console(("127.0.0.1", 0), self.root, plain_http=True) as plain, \
                Console(("127.0.0.1", 0), self.root) as secure, ExitStack() as workers:
            for server in (plain, secure):
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                workers.callback(worker.join)
                workers.callback(server.shutdown)
            plain.sampler.sample()
            https = UIClient(self.root, secure)
            https.login()
            https_cookie = https.cookie
            self.assertTrue(https_cookie.startswith("__Host-dorado="))
            http = HTTPConnection("127.0.0.1", plain.server_port, timeout=4)
            self.addCleanup(http.close)
            http.request("GET", "/api/state", headers={"Cookie": https_cookie})
            response = http.getresponse()
            self.assertEqual(401, response.status)
            response.read()
            http.request("POST", "/api/login", (self.root / "monitor.password").read_bytes().strip(),
                         headers={"X-Dorado": "monitor"})
            response = http.getresponse()
            self.assertEqual(200, response.status)
            cookie = SimpleCookie(response.getheader("Set-Cookie"))["dorado-http"]
            response.read()
            self.assertFalse(cookie["secure"])
            self.assertTrue(cookie["httponly"])
            self.assertEqual("Strict", cookie["samesite"])
            http_cookie = f"dorado-http={cookie.value}"
            http.request("GET", "/api/state", headers={"Cookie": http_cookie})
            response = http.getresponse()
            self.assertEqual(200, response.status)
            self.assertIn("pool", json.loads(response.read()))
            https.cookie = http_cookie
            self.assertEqual(401, https.request("state")[0])

    def test_https_separation_and_logout(self):
        with Console(("127.0.0.1", 0), self.root) as console:
            thread = threading.Thread(target=console.serve_forever, daemon=True)
            thread.start()
            try:
                ui = UIClient(self.root, console)
                self.assertEqual(401, ui.request("network", b"{}")[0])
                self.assertEqual(401, ui.request("state")[0])
                self.assertEqual(401, ui.request("state?performance=array")[0])
                rest_password = (self.root / "password").read_bytes().strip()
                self.assertEqual(401, ui.request("login", rest_password)[0])
                ui.login()
                state = ui.state()
                self.assertIn("performance", state)
                self.assertEqual("sim", state["performance"]["array"]["status"])
                self.assertNotIn("trend", state)
                self.assertEqual(404, ui.request("state?performance=../../config.json")[0])
                code, report = ui.request("state?performance=array")
                self.assertEqual(200, code)
                self.assertEqual("array", report["trend"]["scope"])
                self.assertEqual(state["at"], report["trend"]["points"][-1]["at"])
                self.assertIn("network", state)
                self.assertFalse(state["network"]["editable"])
                self.assertEqual("127.0.0.1", state["network"]["listen"])
                self.assertEqual(403, ui.request("network", b"{}", header="")[0])
                self.assertEqual(403, ui.request("network", b"{}")[0])
                self.assertNotIn((self.root / "network.password").read_text().strip(), json.dumps(state))
                self.assertNotIn(rest_password.decode(), json.dumps(state))
                self.assertNotIn("files", state)
                self.assertEqual(404, ui.request("state", b"{}")[0])
                previous = ui.cookie
                self.assertEqual(200, ui.request("logout", b"")[0])
                ui.cookie = previous
                self.assertEqual(401, ui.request("state")[0])
            finally:
                console.shutdown()
                thread.join()

    def test_network_admin_is_separate_and_writes_fail_closed(self):
        from dorado import network
        self.array.config = dict(EXAMPLE, port=0)
        with Server(self.array, self.root) as server, Console(("127.0.0.1", 0), self.root) as ui:
            workers = [threading.Thread(target=s.serve_forever, daemon=True) for s in (server, ui)]
            for worker in workers:
                worker.start()
            try:
                client = UIClient(self.root, ui)
                client.login()
                key = (self.root / "network.password").read_text().strip()
                def send(password=key, action="apply", data=None, path="network"):
                    req = dict(password=password, action=action)
                    req.update({"spec": {}} if data is None else data)
                    return client.request(path, json.dumps(req).encode())[0]

                with patch.object(network, "enabled", return_value=True), \
                        patch.object(network, "inventory", return_value=dict(editable=True, links=[])), \
                        patch.object(network, "run", side_effect=AssertionError("system command")):
                    for filename in ("password", "monitor.password", "profile.password"):
                        self.assertEqual(403, send((self.root / filename).read_text().strip()))
                    self.assertEqual(400, send(path="profile"))
                    self.assertEqual(400, send(action="arbitrary"))
                    self.assertEqual(400, send())
                    self.assertEqual(409, send(action="confirm", data=dict(id="expired")))
                    # Field codes survive the local socket and HTTPS, without echoing submitted values.
                    link = dict(name="ens1", kind="ether", addresses=[], uuid=None, mtu=1500)
                    inventory = dict(editable=True, links=[link], routes=[])
                    with patch.object(network, "inventory", return_value=inventory):
                        spec = dict(kind="edit", device="ens1", uuid=None, role="management",
                                    address="192.0.2.11/24", mtu=1500, gateway="198.51.100.1", route="")
                        payload = dict(action="apply", spec=spec, expected=network.revisions(inventory), password=key)
                        self.assertEqual((400, {"field": "gateway"}),
                                         client.request("network", json.dumps(payload).encode()))
                        payload["password"] = "wrong"
                        self.assertEqual((403, {}), client.request("network", json.dumps(payload).encode()))
                    self.array.execute("POST", "lun", body=dict(NAME="busy", PARENTID="0", CAPACITY=128))
                    self.assertEqual(409, send())
            finally:
                ui.shutdown()
                server.shutdown()
                for worker in workers:
                    worker.join()

    def test_network_rechecks_both_revisions_before_creating_checkpoint(self):
        from dorado import network
        self.array.config = dict(EXAMPLE, port=0)
        links = [dict(name=name, kind="ether", addresses=[], uuid=None, mtu=1500,
                      roles=[], mac="02:00:00:00:00:0" + str(i), carrier=True)
                 for i, name in enumerate(("ens1", "ens2"))]
        routes = []
        with Server(self.array, self.root) as server, Console(("127.0.0.1", 0), self.root) as ui, \
                patch.object(network, "enabled", return_value=True), \
                patch.object(network, "inventory", return_value=dict(editable=True, links=links, routes=routes)), \
                patch.object(network, "run", return_value=""), \
                patch.object(network, "bus", return_value='o "/org/freedesktop/NetworkManager/Checkpoint/1"') as bus:
            observer = UIClient(self.root, ui)
            key = (self.root / "network.password").read_text().strip()
            thread = threading.Thread(target=ui.serve_forever, daemon=True)
            thread.start()
            try:
                observer.login()
                result = observer.state()["network"]
                self.assertIn("revisions", result)
                before = result["revisions"]
                spec = dict(kind="bond", device="ens1", second="ens2", uuid=None, name="bond0",
                            role="iscsi", address="198.51.100.10/24", mtu=1500, gateway="", route="")
                request = dict(action="apply", password=key, spec=spec)
                self.assertEqual(400, server.change_network(request))
                request["expected"] = before
                links[1]["mtu"] = 9000
                self.assertEqual(409, server.change_network(request))
                links[1]["mtu"] = 1500
                links[0]["addresses"] = ["192.0.2.4/24"]
                self.assertEqual(409, server.change_network(request))
                links[0]["addresses"] = []
                routes.append(dict(dev="ens1", dst="default", gateway="192.0.2.1"))
                self.assertEqual(409, server.change_network(request))
                routes.clear()
                links[1]["profile_version"] = "new-saved-settings"
                self.assertEqual(409, server.change_network(request))
                self.assertFalse(bus.called)
                request["expected"] = observer.state()["network"]["revisions"]
                links[0]["carrier"] = False
                self.assertEqual(200, server.change_network(request))
                self.assertEqual("bond0", network.pending(self.root)["device"])
            finally:
                ui.shutdown()
                thread.join()

    def test_profile_admin_and_restart(self):
        self.array.config = dict(EXAMPLE, port=0)
        with Server(self.array, self.root) as server, Console(("127.0.0.1", 0), self.root) as ui:
            workers = [threading.Thread(target=s.serve_forever, daemon=True) for s in (server, ui)]
            for worker in workers:
                worker.start()
            try:
                observer = UIClient(self.root, ui)
                admin = (self.root / "profile.password").read_text().strip()

                def switch(key=admin, current="v6", selected="v3", header="monitor"):
                    data = dict(profile=selected, expected=current, password=key)
                    return observer.request("profile", json.dumps(data).encode(), header)[0]

                self.assertEqual(401, switch())
                observer.login()
                before = observer.state()
                self.assertNotIn(admin, json.dumps(before))
                self.assertFalse(before["occupied"])
                self.assertEqual(403, switch(header=""))
                for filename in ("password", "monitor.password"):
                    self.assertEqual(403, switch(key=(self.root / filename).read_text().strip()))
                self.assertEqual(400, switch(selected="unknown"))
                self.assertEqual(400, observer.request("profile", b"bad")[0])
                self.assertEqual(409, switch(current="v3", selected="v6"))
                server.tokens["old"] = 1
                with patch.object(self.array.storage, "commit", side_effect=OSError("full")):
                    self.assertEqual(503, switch())
                self.assertIn("old", server.tokens)
                self.assertEqual("v6", observer.state()["profile"])
                self.assertEqual(200, switch())
                self.assertEqual(1, len(ui.sampler.report("array")["trend"]["points"]))
                self.assertFalse(server.tokens)
                after = observer.request("state")[1]
                self.assertEqual("v3", after["profile"])
                self.assertEqual("V6 → V3", after["events"][0]["name"])
                self.assertEqual("V300R003C00", self.array.execute("GET", "system")["PRODUCTVERSION"])
                self.assertEqual(409, switch())
                self.array.execute("POST", "lun", body=dict(NAME="vol", PARENTID="0", CAPACITY=128))
                self.assertEqual(409, switch(current="v3", selected="v6"))
                self.assertTrue(observer.state()["occupied"])
                self.assertEqual("v3", observer.state()["profile"])
            finally:
                ui.shutdown()
                server.shutdown()
                for worker in workers:
                    worker.join()
        self.array.storage.lock.close()
        reopened = Array(self.root / "data", EXAMPLE)
        self.addCleanup(reopened.storage.lock.close)
        self.assertEqual("v3", reopened.db["dorado_profile"])
        self.assertEqual(before["device"], reopened.device)
        self.assertEqual(1, len(reopened.db["lun"]))

    def test_journal_commit_rollback_restart(self):
        opts = dict(PARENTID="0", NAME="demo", CAPACITY=GIB)
        key = self.array.execute("POST", "lun", body=opts)["ID"]
        with self.assertRaises(Fault):
            self.array.execute("POST", "lun", body=opts)
        with patch.object(self.array.storage, "commit", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.array.execute("PUT", "lun/" + key, body={"NAME": "failed"})
        self.array.execute("PUT", "lun/expand", body={"ID": key, "CAPACITY": 2 * GIB})
        self.array.execute("DELETE", "lun/" + key)
        data = snapshot(self.root)
        self.assertEqual(["create", "resize", "delete"], [e["action"] for e in data["events"]])
        self.assertEqual([], data["volumes"])
        self.assertEqual(0, data["used"])
        self.array.storage.lock.close()
        reopened = Array(self.root / "data", EXAMPLE)
        self.addCleanup(reopened.storage.lock.close)
        self.assertEqual(data["events"], reopened.db["history"])

    def test_real_sampler_tracks_fc_errors_without_luns_and_discards_resets(self):
        from dorado.performance import Performance
        from dorado.storage import save
        address = next(iter(EXAMPLE["fc"]))
        save(self.root / "config.json", dict(EXAMPLE, mode="lio"))
        sampler = Sampler(self.root)
        sampler.performance = Performance(sys=self.root)
        crc = self.root / "class/fc_host/host4/statistics/invalid_crc_count"
        crc.parent.mkdir(parents=True)
        hw = {address: dict(host="host4", state="Online")}
        with patch("dorado.monitor.probe", return_value=hw), patch("dorado.monitor.rest_up", return_value=True):
            for count in (9, 12, 12, 0):
                crc.write_text(str(count))
                sampler.sample()
        alerts = [e for e in sampler.current["events"] if e["action"] == "errors"]
        self.assertEqual(1, len(alerts))
        self.assertEqual(address, alerts[0]["name"])
        self.assertEqual({"invalid_crc_count": 3}, alerts[0]["counters"])
        self.assertEqual(4, len(sampler.report("fc")["trend"]["points"]))
        self.assertEqual("unmapped", sampler.current["performance"]["fc"]["status"])
        self.assertFalse(self.array.db.get("history"))

    def test_no_fictitious_port_and_stale_data(self):
        sampler = Sampler(self.root)
        with patch("dorado.monitor.rest_up", side_effect=[True, False]):
            sampler.sample()
            self.assertTrue(all(p["status"] == "Simulated" for p in sampler.current["ports"]))
            sampler.sample()
        self.assertEqual("Offline", sampler.current["events"][0]["status"])
        (self.root / "data/array.json").unlink()
        sampler.sample()
        self.assertIsNone(sampler.current)
