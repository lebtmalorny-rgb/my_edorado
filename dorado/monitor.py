"""HTTPS observer. Only the array daemon can commit profile changes."""
import argparse
from collections import deque
import hmac
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import threading
import time

from . import network
from .history import bindings
from .model import iqn
from .performance import Performance
from .pools import definitions, directories, owner
from .profiles import DEFAULT, PRODUCT, PROFILES, occupied
from .target import probe

WEB = Path(__file__).with_name("web")
PAGES = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
         "/app.js": ("app.js", "text/javascript"),
         "/performance.js": ("performance.js", "text/javascript"),
         "/network.js": ("network.js", "text/javascript")}


def rest_up(config):
    host = config["listen"]
    try:
        with socket.create_connection(("127.0.0.1" if host == "0.0.0.0" else host,
                                       config["port"]), timeout=0.8):
            return True
    except OSError:
        return False


def mapped_paths(data, config, key):
    """Resolve the actual view, group, initiator and target, not all ports in the pool."""
    paths = []
    for view in data["views"].values():
        members = data["members"]
        if key not in members.get(view.get("lungroup"), []):
            continue
        selected = members.get(view.get("portgroup"))
        for host in members.get(view.get("hostgroup"), []):
            for protocol, endpoints, group, base in [
                    ("FC", sorted(config["fc"]), "fc_initiator", 10000),
                    ("iSCSI", config["iscsi"], "iscsi_initiator", 20000)]:
                for index, endpoint in enumerate(endpoints):
                    if selected is not None and str(index + base) not in selected:
                        continue
                    for source, item in data[group].items():
                        if item.get("PARENTID") != host:
                            continue
                        row = dict(host=data["host"][host]["NAME"], initiator=source,
                                   protocol=protocol, target_lun=data["slots"][key])
                        if protocol == "FC":
                            if source not in config["fc"][endpoint]:
                                continue
                            row["target_wwn"] = endpoint
                        else:
                            row["target_portal"] = endpoint + ":3260"
                            row["target_iqn"] = iqn(data["device"], endpoint)
                        paths.append(row)
    return paths


def snapshot(directory, performance=None):
    config = json.loads((directory / "config.json").read_text())
    folder = Path(config.get("data_dir", directory / "data"))
    data = json.loads((folder / "array.json").read_text())
    definitions_by_id = definitions(config)
    if data.get("pools") != (definitions_by_id if len(definitions_by_id) > 1 else None):
        raise ValueError("Pool configuration is not active")
    folders = directories(definitions_by_id, folder.resolve())
    capacity = sum(p["capacity_gib"] for p in definitions_by_id.values()) * 2**30
    pairs = set(bindings(data))
    volumes = []
    for kind in ("lun", "snapshot"):
        for key, row in data[kind].items():
            ref = re.search(r"\b([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\b",
                            str(row.get("DESCRIPTION", "")), re.I)
            pool = owner(data, key)
            volumes.append(dict(id=key, kind=kind, pool_id=pool, pool_name=definitions_by_id[pool]["name"],
                                name=row["NAME"], size=int(row["CAPACITY"]) * 512,
                                uuid=ref[1] if ref else None, paths=mapped_paths(data, config, key),
                                wwn=row["WWN"], slot=data["slots"][key], parent=row["PARENTNAME"],
                                status=row["RUNNINGSTATUS"], healthy=row["HEALTHSTATUS"] == "1",
                                hosts=sorted(data["host"][h]["NAME"] for h, d in pairs if d == key)))
    hosts = []
    for key, host in data["host"].items():
        initiators = [name for kind in ("fc_initiator", "iscsi_initiator")
                      for name, item in data[kind].items() if item.get("PARENTID") == key]
        hosts.append(dict(id=key, name=host["NAME"], initiators=initiators,
                          slots=sorted(data["slots"][d] for h, d in pairs if h == key)))
    sim = config["mode"] == "sim"
    ports = []
    try:
        hardware = probe()
    except OSError:
        hardware = {}
    net = network.inventory(config, directory)
    if net["editable"]:
        net["revisions"] = network.revisions(net)
    net["fc"] = hardware
    if sim:
        hardware = {}
    for name in sorted(set(config["fc"]) | set(hardware)):
        hba = hardware.get(name, {})
        ports.append(dict(protocol="FC", address=name, allowed=config["fc"].get(name, []),
                          status="Simulated" if sim else hba.get("state", "Missing"),
                          enabled=name in config["fc"], speed=hba.get("speed"),
                          pci=hba.get("pci"), driver=hba.get("driver"), model=hba.get("pci_id")))
    for ip in config["iscsi"]:
        target = iqn(data["device"], ip)
        tpg = Path("/sys/kernel/config/target/iscsi") / target / "tpgt_1"
        status = "Simulated"
        if not sim:
            try:
                status = "Enabled" if (tpg / "enable").read_text().strip() == "1" else "Disabled"
            except OSError:
                status = "Unknown"
        ports.append(dict(protocol="iSCSI", address=ip + ":3260", iqn=target,
                          sessions=None if sim else network.sessions(tpg / "acls"),
                          enabled=True, status=status, allowed=config["iqns"]))
    used = sum(v["size"] for v in volumes)
    provisioned = sum(v["size"] for v in volumes if v["kind"] == "lun")
    pools = []
    devices = {k: path.stat().st_dev for k, path in folders.items()}
    for key, spec in definitions_by_id.items():
        members = [v for v in volumes if v["pool_id"] == key]
        allocated = sum(v["size"] for v in members if v["kind"] == "lun")
        consumed = sum(v["size"] for v in members)
        total = spec["capacity_gib"] * 2**30
        stats = dict(pool_name=spec["name"], location_info=data["device"],
                     total_capacity_gb=total / 2**30, free_capacity_gb=(total-consumed) / 2**30,
                     provisioned_capacity_gb=allocated / 2**30,
                     thin_provisioning_support=True, thick_provisioning_support=False)
        pools.append(dict(id=key, name=spec["name"], total=total, used=consumed, provisioned=allocated,
                          free_disk=shutil.disk_usage(folders[key]).free, pool_stats=stats,
                          shared_with=[k for k, dev in devices.items() if k != key and dev == devices[key]]))
    single = len(pools) == 1
    state = dict(pool=pools[0]["name"] if single else "Dorado Lab", pools=pools,
                 device=data["device"], mode=config["mode"],
                 profile=data.get("dorado_profile", DEFAULT), profiles=PROFILES, product=PRODUCT,
                 occupied=occupied(data), network=net,
                 total=capacity, used=used, provisioned=provisioned,
                 free_disk=pools[0]["free_disk"] if single else None,
                 pool_stats=pools[0]["pool_stats"] if single else None,
                 volumes=volumes, hosts=hosts, ports=ports, events=data.get("history", []),
                 mappings=len(pairs), up=rest_up(config), at=time.time())
    if performance is not None:
        state["performance"] = performance.sample(state, folder, time.monotonic(), folders)
        for pool in pools:
            state["performance"]["pool:" + pool["id"]]["used_bytes"] = pool["used"]
    return state


class Sampler:
    def __init__(self, directory):
        self.directory = directory
        self.performance = Performance()
        self.latest = (None, ())
        self.history = deque(maxlen=120)
        self.alerts = deque(maxlen=100)
        self.previous = {}
        self.lock = threading.Lock()

    @property
    def current(self):
        return self.latest[0]

    def report(self, scope):
        state, history = self.latest
        if not state or not scope:
            return state
        # The lookup is purely in memory. No request value is used as a path.
        points = [dict(at=t, **values[scope]) for t, values in history if scope in values]
        return dict(state, trend=dict(scope=scope, points=points))

    def sample(self):
        with self.lock:
            self._sample()

    def _sample(self):
        try:
            state = snapshot(self.directory, self.performance)
        except (OSError, KeyError, TypeError, ValueError):
            self.latest = (None, ())
            self.performance = Performance()
            return
        values = {"REST": "Online" if state["up"] else "Offline"}
        for link in state["network"]["links"]:
            values["Ethernet · " + link["name"]] = "Online" if link["carrier"] else "Linkdown"
        for row in state["ports"]:
            values[row["address"]] = row["status"]
            if row["protocol"] == "FC":
                metrics = state["performance"].get("fc:" + row["address"], {})
                errors = {k: v["delta"] for k, v in metrics.get("errors", {}).items() if v["delta"]}
                if errors:
                    self.alerts.append(dict(at=state["at"], kind="port", action="errors",
                                            name=row["address"], counters=errors))
        for name in self.previous.keys() | values.keys():
            value = values.get(name, "Missing")
            if self.previous and value != self.previous.get(name):
                self.alerts.append(dict(at=state["at"], kind="port", action="link",
                                        name=name, status=value))
        self.previous = values
        old, history = self.latest
        if not old or any(old[k] != state[k] for k in ("device", "mode", "profile")):
            self.history.clear()
            history = ()
        self.history.append([state["at"], state["used"]])
        state["series"] = list(self.history)
        state["events"] = sorted([*state["events"], *self.alerts],
                                 key=lambda r: r["at"], reverse=True)[:300]
        # Keep WWPN series for pools, without multiplying the window by LUN count.
        point = {scope: {k: v for k, v in row.items()
                         if k != "errors" and (k != "fc" or scope.startswith("pool:"))}
                 for scope, row in state["performance"].items()}
        history = tuple(item for item in history[-119:] if 0 <= state["at"] - item[0] <= 360)
        self.latest = (state, history + ((state["at"], point),))

    def run(self):
        while True:
            self.sample()
            time.sleep(3)


class Console(ThreadingHTTPServer):
    def __init__(self, address, directory, *, plain_http=False):
        self.context = None
        self.cookie_name = "dorado-http" if plain_http else "__Host-dorado"
        if not plain_http:
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.minimum_version = ssl.TLSVersion.TLSv1_2
            self.context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
        self.password = (directory / "monitor.password").read_bytes().strip()
        if not self.password:
            raise ValueError("Missing monitoring password")
        self.sessions = {}
        self.attempts = deque(maxlen=10)
        self.lock = threading.Lock()
        self.sampler = Sampler(directory)
        super().__init__(address, Handler)

    def finish_request(self, request, client_address):
        request.settimeout(10)
        try:
            if self.context is None:
                return super().finish_request(request, client_address)
            with self.context.wrap_socket(request, server_side=True) as secure:
                super().finish_request(secure, client_address)
        except (ConnectionError, TimeoutError, ssl.SSLError):
            pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, result, mime="application/json", cookie=None):
        body = result if isinstance(result, bytes) else json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if cookie is not None:
            secure = "; Secure" if self.server.context is not None else ""
            age = 28800 if cookie else 0
            self.send_header("Set-Cookie", f"{self.server.cookie_name}={cookie}{secure}; "
                             f"HttpOnly; SameSite=Strict; Path=/; Max-Age={age}")
        self.end_headers()
        self.wfile.write(body)

    def session(self):
        try:
            return SimpleCookie(self.headers.get("Cookie", ""))[self.server.cookie_name].value
        except (CookieError, KeyError):
            return ""

    def authenticated(self):
        with self.server.lock:
            return self.server.sessions.get(self.session(), 0) > time.monotonic()

    def change(self, body, *, net=False):
        if not self.authenticated():
            return self.reply(401, {})
        if net and not network.enabled():
            return self.reply(403, {})
        if not net and not body.lstrip().startswith(b"{"):
            return self.reply(400, {})
        sampler = self.server.sampler
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(85 if net else 5)
                sock.connect(str(sampler.directory / "profile.sock"))
                # Keep the existing profile wire format for monitor-only upgrades.
                sock.sendall((b"N" if net else b"") + body)
                sock.shutdown(socket.SHUT_WR)
                with sock.makefile("rb") as stream:
                    reply = stream.read(48).split()
                    code = int(reply[0]) if reply else 503
                    if net and code == 400 and len(reply) == 2:
                        field = reply[1].decode("ascii")
                        if field in network.FieldError.fields:
                            return self.reply(400, {"field": field})
        except (ValueError, OSError):
            return self.reply(503, {})
        if code in (200, 409):
            sampler.sample()
        return self.reply(code if code in (200, 400, 403, 409, 429) else 503, {})

    def do_GET(self):
        if self.path in PAGES:
            file, mime = PAGES[self.path]
            return self.reply(200, (WEB / file).read_bytes(), mime)
        match = re.fullmatch(r"/api/state(?:\?performance=(array|disk|(?:pool|disk):[0-9]{1,9}|fc|fc:[0-9a-f]{16}|lun:[0-9a-f]{32}))?",
                             self.path)
        if not match:
            return self.reply(404, {})
        if not self.authenticated():
            return self.reply(401, {})
        state = self.server.sampler.report(match[1])
        if not state or time.time() - state["at"] > 15:
            return self.reply(503, {})
        return self.reply(200, state)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return self.reply(400, {})
        limit = 1536 if self.path == "/api/network" else 512
        if not 0 <= length <= limit or self.headers.get("Transfer-Encoding"):
            return self.reply(400, {})
        supplied = self.rfile.read(length)
        if self.headers.get("X-Dorado") != "monitor":
            return self.reply(403, {})
        server = self.server
        if self.path == "/api/profile":
            return self.change(supplied)
        if self.path == "/api/network":
            return self.change(supplied, net=True)
        if self.path == "/api/logout":
            with server.lock:
                server.sessions.pop(self.session(), None)
            return self.reply(200, {}, cookie="")
        if self.path != "/api/login":
            return self.reply(404, {})
        if not length:
            return self.reply(400, {})
        now = time.monotonic()
        with server.lock:
            if len(server.attempts) == 10 and now - server.attempts[0] < 60:
                return self.reply(429, {})
            if not hmac.compare_digest(supplied, server.password):
                server.attempts.append(now)
                return self.reply(401, {})
            server.sessions = {k: v for k, v in server.sessions.items() if v > now}
            if len(server.sessions) >= 64:
                del server.sessions[next(iter(server.sessions))]
            token = secrets.token_hex(32)
            server.sessions[token] = now + 28800
        self.reply(200, {}, cookie=token)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=Path("/var/lib/dorado"), type=Path)
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    parser.add_argument("--http", action="store_true", help="serve plain HTTP on the lab interface")
    args = parser.parse_args()
    port = args.port if args.port is not None else (80 if args.http else 8443)
    os.umask(0o077)
    with Console((args.listen, port), args.dir, plain_http=args.http) as server:
        threading.Thread(target=server.sampler.run, daemon=True).start()
        server.serve_forever()


if __name__ == "__main__":
    main()
