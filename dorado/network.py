"""Linux network inventory and narrowly scoped NetworkManager transactions."""
import fcntl
import hashlib
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import time
import uuid

from .storage import save

SYS = Path("/sys/class/net")
NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
TIMEOUT = 120
CHECKPOINT = re.compile(ROOT + r"/Checkpoint/[0-9]+")
IFNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")


def run(*args):
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=15, check=True, text=True, encoding="utf8",
                                errors="replace", env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin"})
    except subprocess.SubprocessError as exc:
        raise OSError("Network command failed") from exc
    return result.stdout.strip()


def read(path):
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return ""


def number(path):
    value = read(path)
    return int(value) if value.isdecimal() and int(value) > 0 else None


def sessions(acls):
    """Only positively identified LIO sessions. Never return raw ACL contents."""
    active = []
    try:
        for acl in acls.iterdir():
            if not acl.is_dir():
                continue
            info = (acl / "info").read_text()
            if re.search(r"Session State:\s*TARG_SESS_STATE_LOGGED_IN\b", info):
                active.append(acl.name)
            elif not re.search(r"No active iSCSI Session|Session State:", info):
                return None
    except (OSError, UnicodeError):
        return None
    return sorted(active)


def links(records, profiles, config, sys=SYS):
    result = []
    for record in records:
        name = record.get("ifname", "")
        if record.get("link_type") != "ether" or name == "lo" or not IFNAME.fullmatch(name):
            continue
        path = sys / name
        meta = record.get("linkinfo", {})
        kind, details = meta.get("info_kind", "ether"), meta.get("info_data", {})
        addresses = [f"{a['local']}/{a['prefixlen']}" for a in record.get("addr_info", [])
                     if a.get("local") and a.get("scope") != "link"]
        ips = {a.split("/")[0] for a in addresses}
        dynamic = any(a.get("dynamic") and a.get("family", "inet") == "inet"
                      for a in record.get("addr_info", []))
        roles = []
        if config["listen"] in ips:
            roles.append("REST")
        if config["mode"] == "lio" and ips.intersection(config["iscsi"]):
            roles.append("iSCSI")
        flags = record.get("flags", [])
        driver = path / "device/driver"
        result.append(dict(name=name, mac=record.get("address"), mtu=record.get("mtu"),
                           uuid=profiles.get(name), addresses=addresses, roles=roles, dynamic=dynamic,
                           kind=kind, parent=record.get("link"), master=record.get("master"),
                           vlan=details.get("id"), bond=details.get("mode"),
                           admin="UP" in flags, carrier="LOWER_UP" in flags,
                           driver=driver.resolve().name if driver.is_symlink() else None,
                           speed=number(path / "speed")))
    return result


def minimal_inventory():
    """Minimal Linux containers may lack iproute2. Read their own IPv4 namespace."""
    records, routes = [], []
    if not SYS.is_dir():
        return records, routes
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for path in sorted(SYS.iterdir()):
            if read(path / "type") != "1" or not IFNAME.fullmatch(path.name):
                continue
            flags = ["LOWER_UP"] if read(path / "carrier") == "1" else []
            if int(read(path / "flags") or "0", 16) & 1:
                flags.append("UP")
            info = []
            try:
                data = struct.pack("256s", path.name.encode())
                ip, mask = (socket.inet_ntoa(fcntl.ioctl(sock, op, data)[20:24])
                            for op in (0x8915, 0x891b))
                info.append(dict(local=ip, prefixlen=IPv4Network("0.0.0.0/" + mask).prefixlen))
            except OSError:
                pass
            records.append(dict(ifname=path.name, link_type="ether", flags=flags,
                                address=read(path / "address"), mtu=number(path / "mtu"),
                                addr_info=info))
    for line in read(Path("/proc/net/route")).splitlines()[1:]:
        parts = line.split()
        if len(parts) < 8 or not int(parts[3], 16) & 1:
            continue
        dst, gw, mask = (socket.inet_ntoa(struct.pack("=I", int(parts[i], 16))) for i in (1, 2, 7))
        routes.append(dict(dst=str(IPv4Network(dst + "/" + mask)) if mask != "0.0.0.0" else "default",
                           dev=parts[0], gateway=gw if gw != "0.0.0.0" else None, metric=parts[6]))
    return records, routes


def container():
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def enabled():
    return os.environ.get("DORADO_NETWORK") == "1" and not container()


def saved_profile(link):
    """Check the saved profile too. The kernel may only show a subset of its addresses."""
    fields = ("ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.routes,ipv4.never-default,"
              "ipv6.never-default,connection.autoconnect,802-3-ethernet.mtu")
    try:
        values = run("nmcli", "-g", fields, "connection", "show", "uuid", link["uuid"])
    except OSError:
        link["profile_issue"] = "unreadable"
        return
    # Do not expose the raw NetworkManager profile to the browser.
    link["profile_version"] = hashlib.sha256(values.encode()).hexdigest()
    lines = values.split("\n")
    if not lines or lines[0] not in ("auto", "manual", "disabled"):
        link["profile_issue"] = "unsupported"
        return
    saved = lines[1] if len(lines) > 1 else ""
    visible = [a for a in link["addresses"] if ":" not in a]
    if (saved and (lines[0] != "manual" or visible != [saved])) or (lines[0] == "manual" and not saved):
        link["profile_issue"] = "addresses"


def revisions(inventory):
    """Optimistic concurrency for settings only. Link speed and carrier can fluctuate."""
    fields = ("name", "uuid", "mac", "kind", "master", "parent", "bond", "vlan",
              "mtu", "dynamic", "roles", "profile_version", "profile_issue")
    result = {}
    for link in inventory["links"]:
        data = {key: link.get(key) for key in fields}
        data["ipv4"] = [a for a in link["addresses"] if ":" not in a]
        data["routes"] = sorted(json.dumps(r, sort_keys=True) for r in inventory["routes"]
                                if r.get("dev") == link["name"])
        result[link["name"]] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return result


def inventory(config, directory):
    limited = managed = False
    profiles = {}
    try:
        records = json.loads(run("ip", "-j", "-d", "address", "show"))
        routes = json.loads(run("ip", "-j", "-4", "route", "show"))
        if enabled():
            output = run("nmcli", "-t", "-f", "UUID,DEVICE", "connection", "show", "--active")
            profiles = {device: str(uuid.UUID(key)) for key, _, device in
                        (row.partition(":") for row in output.splitlines()) if IFNAME.fullmatch(device)}
            managed = True
    except (OSError, ValueError):
        limited = True
        try:
            records, routes = minimal_inventory()
        except (OSError, ValueError):
            records, routes = [], []
    devices = links(records, profiles, config)
    if managed:
        for link in devices:
            if link["uuid"] and not link["master"] and link["kind"] in ("ether", "vlan", "bond"):
                saved_profile(link)
    return dict(links=devices, limited=limited, container=container(),
                routes=[{k: row.get(k) for k in ("dst", "gateway", "dev", "metric", "protocol")}
                        for row in routes], listen=config["listen"], port=config["port"],
                editable=managed and (directory / "profile.sock").is_socket(),
                pending=pending(directory) if enabled() else None)


def pending(directory):
    path = directory / "network-pending.json"
    if path.exists():
        item = json.loads(path.read_text())
        if item["until"] > time.time() and item["boot"] == read(Path("/proc/sys/kernel/random/boot_id")):
            return item
    return None


def ipv4(value):
    ip = IPv4Address(value)
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_reserved or ip.is_link_local:
        raise ValueError
    return ip


class FieldError(ValueError):
    """Only a fixed field name may cross the control socket."""
    fields = {"address", "gateway", "route", "mtu", "vlan", "name", "second", "role"}

    def __init__(self, field):
        self.field = field
        super().__init__(field)


def validate_ipv4(spec, devices, source):
    address, gateway, route = (spec[key] for key in ("address", "gateway", "route"))
    if spec["role"] == "iscsi" and not address:
        raise FieldError("address")
    if gateway and (spec["role"] == "iscsi" or not address):
        raise FieldError("gateway")
    if not address:
        if route:
            raise FieldError("route")
        return None
    try:
        iface = IPv4Interface(address)
        reserved = ((iface.network.network_address, iface.network.broadcast_address)
                    if iface.network.prefixlen < 31 else ())
        if ("/" not in address or str(iface) != address or not iface.network.prefixlen
                or iface.ip in reserved):
            raise ValueError
        ip = str(ipv4(iface.ip))
        if any(ip in (a.split("/")[0] for a in d["addresses"]) for d in devices
               if spec["kind"] != "edit" or d is not source):
            raise ValueError
    except ValueError:
        raise FieldError("address") from None

    def valid_hop(value):
        hop = ipv4(value)
        return hop in iface.network and hop not in reserved and hop != iface.ip

    if gateway:
        try:
            if not valid_hop(gateway):
                raise ValueError
        except ValueError:
            raise FieldError("gateway") from None
    if route:
        try:
            dest, via = route.split()
            dest = IPv4Network(dest)
            if not dest.prefixlen or not valid_hop(via):
                raise ValueError
            return f"{dest} {via}"
        except ValueError:
            raise FieldError("route") from None
    return None


def plan(spec, devices, config):
    """Build argv only. No shell input, arbitrary nmcli keys, profile names or commands."""
    extra = {"edit": set(), "mtu": set(), "vlan": {"vlan"}, "bond": {"second", "name"}}
    base = {"device", "uuid", "mtu", "kind"}
    if not isinstance(spec, dict) or spec.get("kind") not in extra:
        raise ValueError
    kind = spec["kind"]
    if kind != "mtu":
        base.update(("role", "address", "gateway", "route"))
    if set(spec) != base | extra[kind]:
        raise ValueError
    mtu = spec["mtu"]
    if type(mtu) is not int or not 1280 <= mtu <= 9216:
        raise FieldError("mtu")
    protected = {config["listen"]}
    if config["mode"] == "lio":
        protected.update(config["iscsi"])
    by_name = {d["name"]: d for d in devices}

    def device(name):
        if not isinstance(name, str) or not IFNAME.fullmatch(name) or name not in by_name:
            raise ValueError
        link = by_name[name]
        if link.get("master") or link["kind"] not in ("ether", "bond", "vlan"):
            raise ValueError
        if kind != "vlan" and (link.get("profile_issue")
                               or sum(":" not in a for a in link["addresses"]) > 1
                               or protected.intersection(a.split("/")[0] for a in link["addresses"])
                               or any(d.get("parent") == name for d in devices)):
            raise ValueError
        return link

    source = device(spec["device"])
    if spec["uuid"] != source["uuid"]:
        raise ValueError
    if kind == "mtu":
        if not source["uuid"]:
            raise ValueError
        key = str(uuid.UUID(source["uuid"]))
        return [["modify", "uuid", key, "802-3-ethernet.mtu", str(mtu)],
                ["up", "uuid", key, "ifname", source["name"]]]
    if spec["role"] not in ("management", "iscsi"):
        raise FieldError("role")
    if not all(isinstance(spec[k], str) for k in ("address", "gateway", "route")):
        raise ValueError
    data = spec["role"] == "iscsi"
    address = spec["address"]
    route = validate_ipv4(spec, devices, source)
    opts = ["ipv4.method", "manual" if address else "auto", "ipv4.addresses", address,
            "ipv4.gateway", spec["gateway"], "ipv4.never-default", "yes" if data else "no",
            "802-3-ethernet.mtu", str(mtu), "connection.autoconnect", "yes"]
    if data:
        opts.extend(["ipv6.never-default", "yes"])
    if route:
        opts.extend(["+ipv4.routes", route])
    if kind == "edit" and source["uuid"]:
        key = str(uuid.UUID(source["uuid"]))
        return [["modify", "uuid", key, *opts], ["up", "uuid", key, "ifname", source["name"]]]
    name, attrs = source["name"], []
    if kind == "vlan":
        vid = spec["vlan"]
        if type(vid) is not int or not 1 <= vid <= 4094 or source["kind"] == "vlan":
            raise FieldError("vlan")
        name = "vlan" + str(vid)
        attrs = ["dev", source["name"], "id", str(vid)]
    elif kind == "bond":
        second = device(spec["second"])
        name = spec["name"]
        if not isinstance(name, str) or not re.fullmatch(r"bond[0-9]{1,3}", name):
            raise FieldError("name")
        if second is source or source["kind"] != "ether" or second["kind"] != "ether":
            raise FieldError("second")
        attrs = ["mode", "active-backup", "miimon", "100", "connection.autoconnect-slaves", "1"]
    elif source["kind"] != "ether":
        raise ValueError
    if kind != "edit" and name in by_name:
        raise FieldError("vlan" if kind == "vlan" else "name")
    key = str(uuid.uuid4())
    steps = [["add", "type", "ethernet" if kind == "edit" else kind, "ifname", name,
              "con-name", "dorado-" + name, "connection.uuid", key, *attrs, *opts]]
    if kind == "bond":
        for member in (source, second):
            steps.append(["add", "type", "ethernet", "ifname", member["name"],
                          "con-name", "dorado-" + name + "-" + member["name"],
                          "master", key, "slave-type", "bond", "802-3-ethernet.mtu", str(mtu)])
    return [*steps, ["up", "uuid", key]]


def bus(action, *args):
    return run("busctl", "--system", "--timeout=8", "call", NM, ROOT, NM, action, *args)


def apply(directory, spec, devices, config):
    if pending(directory):
        raise ValueError
    steps = plan(spec, devices, config)
    # NM owns the timer even after loss of SSH, browser or the array service.
    # DELETE_NEW_CONNECTIONS | DISCONNECT_NEW_DEVICES covers VLAN and bond creation.
    start = time.time()
    result = bus("CheckpointCreate", "aouu", "0", str(TIMEOUT), "6")
    match = re.fullmatch(r'o "([^"]+)"', result)
    if not match or not CHECKPOINT.fullmatch(match[1]):
        raise OSError("Missing NetworkManager checkpoint")
    checkpoint = match[1]
    try:
        for args in steps:
            run("nmcli", "--wait", "10", "connection", *args)
        target = spec["device"]
        members = []
        if spec["kind"] == "vlan":
            target, members = "vlan" + str(spec["vlan"]), [spec["device"]]
        elif spec["kind"] == "bond":
            target, members = spec["name"], [spec["device"], spec["second"]]
        routing = {} if spec["kind"] == "mtu" else {
            "role": spec["role"], "gateway": spec["gateway"], "route": " ".join(spec["route"].split())}
        save(directory / "network-pending.json",
             dict(id=secrets.token_hex(16), checkpoint=checkpoint, device=target,
                  members=members, kind=spec["kind"], address=spec.get("address"), mtu=spec["mtu"],
                  until=start + TIMEOUT, boot=read(Path("/proc/sys/kernel/random/boot_id")), **routing))
    except (ValueError, OSError):
        bus("CheckpointRollback", "o", checkpoint)
        raise


def finish(directory, action, token):
    item = pending(directory)
    if (not item or action not in ("confirm", "rollback") or item["id"] != token
            or not CHECKPOINT.fullmatch(item["checkpoint"])):
        raise ValueError
    result = bus("CheckpointDestroy" if action == "confirm" else "CheckpointRollback",
                 "o", item["checkpoint"])
    (directory / "network-pending.json").unlink(missing_ok=True)
    if action == "rollback" and re.search(r'"\s+[1-9]\d*', result):
        raise OSError("Incomplete rollback")
