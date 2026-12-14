"""Linux network inventory and narrowly scoped NetworkManager transactions."""
import fcntl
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
    return dict(links=links(records, profiles, config), limited=limited, container=container(),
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


def plan(spec, devices, config):
    """Build argv only. No shell input, arbitrary nmcli keys, profile names or commands."""
    extra = {"edit": set(), "vlan": {"vlan"}, "bond": {"second", "name"}}
    base = {"device", "uuid", "role", "address", "gateway", "route", "mtu", "kind"}
    if not isinstance(spec, dict) or spec.get("kind") not in extra:
        raise ValueError
    kind = spec["kind"]
    if set(spec) != base | extra[kind] or not all(isinstance(spec[k], str) for k in
                                                  ("device", "address", "gateway", "route")):
        raise ValueError
    mtu = spec["mtu"]
    if type(mtu) is not int or not 1280 <= mtu <= 9216 or spec["role"] not in ("management", "iscsi"):
        raise ValueError
    data = spec["role"] == "iscsi"
    if (data and (spec["gateway"] or not spec["address"])) or (spec["gateway"] and not spec["address"]):
        raise ValueError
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
        if kind != "vlan" and (protected.intersection(a.split("/")[0] for a in link["addresses"])
                               or any(d.get("parent") == name for d in devices)):
            raise ValueError
        return link

    source = device(spec["device"])
    if spec["uuid"] != source["uuid"]:
        raise ValueError
    address = spec["address"]
    if address:
        iface = IPv4Interface(address)
        reserved = ((iface.network.network_address, iface.network.broadcast_address)
                    if iface.network.prefixlen < 31 else ())
        if ("/" not in address or str(iface) != address or iface.network.prefixlen == 0
                or iface.ip in reserved):
            raise ValueError
        ip = str(ipv4(iface.ip))
        if any(ip in (a.split("/")[0] for a in d["addresses"]) for d in devices
               if kind != "edit" or d is not source):
            raise ValueError
        if spec["gateway"] and (ipv4(spec["gateway"]) not in iface.network
                                or ipv4(spec["gateway"]) in reserved or spec["gateway"] == ip):
            raise ValueError
    opts = ["ipv4.method", "manual" if address else "auto", "ipv4.addresses", address,
            "ipv4.gateway", spec["gateway"], "ipv4.never-default", "yes" if data else "no",
            "802-3-ethernet.mtu", str(mtu), "connection.autoconnect", "yes"]
    if data:
        opts.extend(["ipv6.never-default", "yes"])
    if spec["route"]:
        dest, via = spec["route"].split()
        dest = IPv4Network(dest)
        if (not dest.prefixlen or not address or ipv4(via) not in iface.network
                or ipv4(via) in reserved or via == ip):
            raise ValueError
        opts.extend(["+ipv4.routes", f"{dest} {via}"])
    if kind == "edit" and source["uuid"]:
        key = str(uuid.UUID(source["uuid"]))
        return [["modify", "uuid", key, *opts], ["up", "uuid", key, "ifname", source["name"]]]
    name, attrs = source["name"], []
    if kind == "vlan":
        vid = spec["vlan"]
        if type(vid) is not int or not 1 <= vid <= 4094 or source["kind"] == "vlan":
            raise ValueError
        name = "vlan" + str(vid)
        attrs = ["dev", source["name"], "id", str(vid)]
    elif kind == "bond":
        second = device(spec["second"])
        name = spec["name"]
        if (not isinstance(name, str) or not re.fullmatch(r"bond[0-9]{1,3}", name) or
                second is source or source["kind"] != "ether" or second["kind"] != "ether"):
            raise ValueError
        attrs = ["mode", "active-backup", "miimon", "100", "connection.autoconnect-slaves", "1"]
    elif source["kind"] != "ether":
        raise ValueError
    if kind != "edit" and name in by_name:
        raise ValueError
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
        save(directory / "network-pending.json",
             dict(id=secrets.token_hex(16), checkpoint=checkpoint, device=spec["device"],
                  until=start + TIMEOUT, boot=read(Path("/proc/sys/kernel/random/boot_id"))))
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
