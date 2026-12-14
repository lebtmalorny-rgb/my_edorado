"""Exercise the real HTTPS API used by the monitoring page."""
from http.client import HTTPSConnection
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
from dorado.storage import Fault


class UIClient:
    def __init__(self, directory, console):
        self.console = console
        self.context = ssl.create_default_context(cafile=str(directory / "cert.pem"))
        self.cookie = ""
        self.directory = directory

    def request(self, path, payload=None):
        client = HTTPSConnection("127.0.0.1", self.console.server_port, context=self.context, timeout=4)
        try:
            client.request("GET" if payload is None else "POST", "/api/" + path,
                           body=payload, headers={"X-Dorado": "monitor", "Cookie": self.cookie})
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

    def test_https_separation_and_logout(self):
        with Console(("127.0.0.1", 0), self.root) as console:
            thread = threading.Thread(target=console.serve_forever, daemon=True)
            thread.start()
            try:
                ui = UIClient(self.root, console)
                self.assertEqual(401, ui.request("state")[0])
                rest_password = (self.root / "password").read_bytes().strip()
                self.assertEqual(401, ui.request("login", rest_password)[0])
                ui.login()
                state = ui.state()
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
