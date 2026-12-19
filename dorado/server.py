"""HTTPS endpoint for the Huawei Cinder REST clients."""
import hmac
from collections import deque
import json
import logging
import secrets
import socket
from socketserver import StreamRequestHandler, UnixStreamServer
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qsl, unquote, urlsplit

from . import network
from .profiles import occupied
from .storage import Fault


class ProfileHandler(StreamRequestHandler):
    """Local socket only. Cinder tokens and monitor cookies grant no admin access."""
    timeout = 3

    def handle(self):
        try:
            raw = self.rfile.read(1538)
            net = raw.startswith(b"N")
            request = json.loads(raw[1:] if net else raw)
            if not isinstance(request, dict):
                raise ValueError
            if net:
                status = self.server.rest.change_network(request)
            elif (set(request) == {"profile", "expected", "password"}
                  and all(isinstance(v, str) for v in request.values())):
                status = self.server.rest.change_profile(**request)
            else:
                raise ValueError
        except network.FieldError as exc:
            # Legacy monitors read the first four bytes as an integer.
            status = "400 " + exc.field if exc.field in network.FieldError.fields else 400
        except Fault as exc:
            status = exc.code
        except (TypeError, ValueError, RecursionError):
            status = 400
        except OSError:
            status = 503
        self.wfile.write(str(status).encode())


class Server(ThreadingHTTPServer):
    def __init__(self, array, directory):
        self.array = array
        self.control_path = directory / "profile.sock"
        self.profile_key = (directory / "profile.password").read_bytes().strip()
        self.failures = deque(maxlen=10)
        self.password = (directory / "password").read_bytes().strip()
        if not self.password or not self.profile_key:
            raise ValueError("Empty password")
        self.tokens = {}
        self.auth_lock = threading.Lock()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
        super().__init__((array.config["listen"], array.config["port"]), Handler)

    def serve_forever(self, poll_interval=0.2):
        if self.control_path.is_socket():
            self.control_path.unlink()
        with UnixStreamServer(str(self.control_path), ProfileHandler) as control:
            self.control_path.chmod(0o600)
            control.rest = self
            thread = threading.Thread(target=control.serve_forever, args=(0.1,), daemon=True)
            thread.start()
            try:
                super().serve_forever(poll_interval)
            finally:
                control.shutdown()
                thread.join()
                self.control_path.unlink(missing_ok=True)

    def check_key(self, password, key):
        now = time.monotonic()
        if len(self.failures) == self.failures.maxlen and now - self.failures[0] < 60:
            return 429
        if not key or not isinstance(password, str) or not hmac.compare_digest(password.encode(), key):
            self.failures.append(now)
            return 403
        return None

    def change_network(self, request):
        if not network.enabled():
            return 403
        directory = self.control_path.parent
        error = self.check_key(request.get("password"), (directory / "network.password").read_bytes().strip())
        if error:
            return error
        action = request.get("action")
        with self.array.lock:
            if action == "apply":
                config = self.array.config
                if occupied(self.array.db) or network.pending(directory):
                    return 409
                if set(request) != {"action", "password", "spec", "expected"}:
                    return 400
                spec, expected = request["spec"], request["expected"]
                if not isinstance(spec, dict) or not isinstance(expected, dict):
                    return 400
                names = [spec.get("device")]
                if spec.get("kind") == "bond":
                    names.append(spec.get("second"))
                if not all(isinstance(name, str) for name in names) or set(names) != set(expected):
                    return 400
                current = network.inventory(config, directory)
                if not current["editable"]:
                    return 503
                versions = network.revisions(current)
                if any(name not in versions or expected[name] != versions[name] for name in names):
                    return 409
                network.apply(directory, spec, current["links"], config)
            elif action in ("confirm", "rollback") and set(request) == {"action", "password", "id"}:
                if not network.pending(directory):
                    return 409
                network.finish(directory, action, request["id"])
            else:
                return 400
        return 200

    def change_profile(self, expected, profile, password):
        error = self.check_key(password, self.profile_key)
        if error:
            return error
        # A request authorized before the switch must not execute afterwards.
        with self.array.lock:
            if network.enabled() and network.pending(self.control_path.parent):
                return 409
            self.array.switch_profile(expected, profile)
            with self.auth_lock:
                self.tokens.clear()
        return 200

    def finish_request(self, request, client_address):
        request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        request.settimeout(25)
        try:
            with self.context.wrap_socket(request, server_side=True) as sock:
                super().finish_request(sock, client_address)
        except (ConnectionError, TimeoutError, ssl.SSLError):
            pass

    def authorize(self, method, path, data, headers):
        """Return (session response or None for array requests, cookie to set)."""
        now = time.monotonic()
        with self.auth_lock:
            if path in ("xx/sessions", "xxxxx/sessions") and method == "POST":
                if (data.get("username") != "cinder" or
                        not hmac.compare_digest(str(data.get("password", "")).encode(), self.password)):
                    raise Fault("Authentication failed", -401)
                self.tokens = {k: v for k, v in self.tokens.items() if v[1] > now}
                if len(self.tokens) >= 256:
                    raise Fault("Too many sessions")
                sid = secrets.token_hex(32)
                token = secrets.token_hex(32)
                self.tokens[sid] = (token, now + 3600)
                return dict(deviceid=self.array.device, iBaseToken=token, accountstate=2), sid
            try:
                sid = SimpleCookie(headers.get("Cookie", ""))["dorado-rest"].value
            except (CookieError, KeyError):
                raise Fault("Login required", -401) from None
            expected, deadline = self.tokens.get(sid, ("", 0))
            token = headers.get("iBaseToken", "")
            cookie_only = method == "GET" and self.array.db["dorado_profile"] == "v3"
            if deadline <= now or (not cookie_only and not hmac.compare_digest(token.encode(), expected.encode())):
                raise Fault("Login required", -401)
            if path == self.array.device + "/sessions" and method == "DELETE":
                del self.tokens[sid]
                return {}, ""
            self.tokens[sid] = (expected, now + 3600)
            return None, None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def process(self):
        method = self.command
        resource = "request"
        cookie = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get("Transfer-Encoding") or not 0 <= length <= 1024 * 1024:
                self.close_connection = True
                raise Fault("Invalid request size")
            body = json.loads(self.rfile.read(length)) if length else {}
            if not isinstance(body, dict):
                raise Fault("Expected a JSON object")
            url = urlsplit(self.path)
            prefix = "/deviceManager/rest/"
            if not url.path.startswith(prefix):
                raise Fault("Invalid REST path")
            path = unquote(url.path[len(prefix):]).strip("/")
            device, _, route = path.partition("/")
            resource = route.split("/")[0]
            with self.server.array.lock:
                result, cookie = self.server.authorize(method, path, body, self.headers)
                if result is None:
                    if device != self.server.array.device:
                        raise Fault("Array identifier mismatch")
                    query = dict(parse_qsl(url.query, max_num_fields=64))
                    if (method != "GET" and network.enabled() and
                            network.pending(self.server.control_path.parent)):
                        raise Fault("Pending network change")
                    result = self.server.array.execute(method, route, query, body)
            response = {"error": {"code": 0, "description": "Success"}, "data": result}
        except Fault as exc:
            response = {"error": {"code": exc.code, "description": str(exc)}}
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            response = {"error": {"code": 50331651, "description": "Invalid arguments"}}
        except Exception:
            logging.exception("Failed to apply storage request")
            response = {"error": {"code": 1077949005, "description": "Storage operation failed"}}
        logging.debug("%s %r code=%s", method, resource, response["error"]["code"])
        payload = json.dumps(response).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if cookie is not None:
            attrs = "Path=/deviceManager/rest/; Secure; HttpOnly; SameSite=Strict"
            if not cookie:
                attrs += "; Max-Age=0"
            self.send_header("Set-Cookie", f"dorado-rest={cookie}; {attrs}")
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_DELETE = process
