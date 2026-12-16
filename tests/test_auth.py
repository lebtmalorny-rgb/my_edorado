"""Dorado management sessions over the real HTTPS transport."""
import http.client
import json
import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from dorado.__main__ import EXAMPLE, initialize
from dorado.model import Array
from dorado.server import Server


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        initialize(root)
        self.password = (root / "password").read_text().strip()
        self.profile_key = (root / "profile.password").read_text().strip()
        array = Array(root / "data", dict(EXAMPLE, port=0))
        self.addCleanup(array.storage.lock.close)
        self.device = array.device
        self.server = Server(array, root)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.context = ssl.create_default_context(cafile=str(root / "cert.pem"))

    def request(self, path, method="GET", data=None, cookie=None, token=None, code=0):
        headers = {}
        if cookie is not None:
            headers["Cookie"] = cookie
        if token is not None:
            headers["iBaseToken"] = token
        conn = http.client.HTTPSConnection(*self.server.server_address, context=self.context, timeout=5)
        try:
            conn.request(method, "/deviceManager/rest/" + path,
                         json.dumps(data) if data else None, headers)
            response = conn.getresponse()
            result = json.loads(response.read())
            self.assertEqual(200, response.status)
            self.assertEqual(code, result["error"]["code"])
            return result.get("data"), response.getheader("Set-Cookie")
        finally:
            conn.close()

    def login(self, prefix="xx"):
        body = dict(username="cinder", password=self.password, scope="0")
        data, cookie = self.request(prefix + "/sessions", "POST", body)
        self.assertEqual(self.device, data["deviceid"])
        self.assertTrue(cookie)
        for attr in ("Secure", "HttpOnly", "Path=/deviceManager/rest/"):
            self.assertIn(attr, cookie)
        self.assertNotIn(data["iBaseToken"], cookie)
        return cookie.split(";", 1)[0], data["iBaseToken"]

    def test_v6_login_pair_and_independent_logout(self):
        bad = dict(username="cinder", password="incorrect")
        self.assertEqual((None, None), self.request("xx/sessions", "POST", bad, code=-401))
        cookie, token = self.login()
        other, second = self.login("xxxxx")
        path = self.device + "/system"
        for c, t in [(None, token), (cookie, None), (cookie, second), (other, token),
                     ("bad cookie", token), (cookie, "wrong")]:
            self.request(path, cookie=c, token=t, code=-401)
        self.request(path, cookie=cookie, token=token)
        _, expired = self.request(self.device + "/sessions", "DELETE", cookie=cookie, token=token)
        self.assertIn("Max-Age=0", expired)
        self.request(path, cookie=cookie, token=token, code=-401)
        self.request(path, cookie=other, token=second)

    def test_v3_cookie_read_only_and_switch_invalidates_session(self):
        self.assertEqual(200, self.server.change_profile("v6", "v3", self.profile_key))
        cookie, token = self.login()
        path = self.device + "/system"
        self.request(path, token=token, code=-401)
        # V3 ignores iBaseToken for GET, even if a stale token was sent.
        self.request(path, cookie=cookie, token="wrong")
        self.request(path, cookie=cookie)
        self.request(self.device + "/host", "POST", {"NAME": "blocked"}, cookie, code=-401)
        self.request(self.device + "/host", "POST", {"NAME": "blocked"}, cookie, "wrong", -401)
        self.request(path, cookie=cookie, token=token)
        self.assertEqual(200, self.server.change_profile("v3", "v6", self.profile_key))
        self.request(path, cookie=cookie, token=token, code=-401)

    def test_idle_timeout(self):
        cookie, token = self.login()
        now = time.monotonic()
        for elapsed, code in [(3500, 0), (3700, 0), (7301, -401)]:
            with patch("dorado.server.time.monotonic", return_value=now + elapsed):
                self.request(self.device + "/system", cookie=cookie, token=token, code=code)
