"""HTTPS endpoint for the Huawei Cinder REST clients."""
import hmac
import json
import logging
import secrets
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

from .storage import Fault


class Server(ThreadingHTTPServer):
    def __init__(self, array, directory):
        self.array = array
        self.password = (directory / "password").read_bytes().strip()
        if not self.password:
            raise ValueError("Empty password")
        self.tokens = {}
        self.auth_lock = threading.Lock()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
        super().__init__((array.config["listen"], array.config["port"]), Handler)

    def finish_request(self, request, client_address):
        request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        request.settimeout(25)
        try:
            with self.context.wrap_socket(request, server_side=True) as sock:
                super().finish_request(sock, client_address)
        except (ConnectionError, TimeoutError, ssl.SSLError):
            pass

    def authorize(self, method, path, data, token):
        now = time.monotonic()
        with self.auth_lock:
            if path == "xx/sessions" and method == "POST":
                if (data.get("username") != "cinder" or
                        not hmac.compare_digest(str(data.get("password", "")).encode(), self.password)):
                    raise Fault("Authentication failed", -401)
                self.tokens = {k: v for k, v in self.tokens.items() if v > now}
                if len(self.tokens) >= 256:
                    raise Fault("Too many sessions")
                token = secrets.token_hex(32)
                self.tokens[token] = now + 3600
                return dict(deviceid=self.array.device, iBaseToken=token, accountstate=2)
            if self.tokens.get(token, 0) <= now:
                raise Fault("Login required", -401)
            if path == self.array.device + "/sessions" and method == "DELETE":
                self.tokens.pop(token)
                return {}
            self.tokens[token] = now + 3600
            return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def process(self):
        method = self.command
        resource = "request"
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
            result = self.server.authorize(method, path, body, self.headers.get("iBaseToken"))
            if result is None:
                if device != self.server.array.device:
                    raise Fault("Array identifier mismatch")
                query = dict(parse_qsl(url.query, max_num_fields=64))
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
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_DELETE = process
