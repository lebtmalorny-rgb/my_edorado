"""Manage dedicated Linux LIO ports via configfs. No shell commands from REST."""
import json
import os
import re
from pathlib import Path

from .storage import Fault, save

ROOT = Path("/sys/kernel/config/target")


def read(path):
    return path.read_text().strip()


def probe():
    found = {}
    for host in Path("/sys/class/fc_host").glob("host*"):
        for device in host.resolve().parents:
            if not (device / "vendor").exists() or not (device / "device").is_file():
                continue
            pci_id = read(device / "vendor")[2:] + ":" + read(device / "device")[2:]
            name = read(host / "port_name").lower().removeprefix("0x")
            found[name] = dict(host=host.name, pci=device.name, pci_id=pci_id,
                               driver=(device / "driver").resolve().name,
                               state=read(host / "port_state"), speed=read(host / "speed"))
            break
    return found


def wwpn(name):
    if not re.fullmatch("[0-9a-f]{16}", name):
        raise Fault("Invalid port name")
    return ":".join(name[i:i + 2] for i in range(0, 16, 2))


def ensure_link(link, dest):
    if link.is_symlink():
        if link.resolve(strict=True) != dest:
            raise Fault("Conflicting LIO binding")
    else:
        link.symlink_to(dest)


def remove_link(directory):
    if directory.is_dir():
        (directory / "dorado").unlink(missing_ok=True)
        directory.rmdir()


class Target:
    def __init__(self, config):
        self.config = config
        self.tpgs = {}
        self.hosts = {}

    def start(self, device, ports):
        if not (ROOT / "core").is_dir():
            raise Fault("Mount configfs and load target_core_mod first")
        inventory = probe()
        if self.config["fc"]:
            mode = read(Path("/sys/module/qla2xxx/parameters/qlini_mode"))
            if mode not in ("disabled", "exclusive", "dual"):
                raise Fault("Configure qla2xxx target mode before boot")
        for name in self.config["fc"]:
            port = inventory.get(name, {})
            if port.get("pci_id") != "1077:2532" or port.get("driver") != "qla2xxx":
                raise Fault(f"Missing ISP2532 target {name}")
            self.hosts[name] = Path("/sys/class/fc_host") / port["host"]
            self.tpgs[name] = ROOT / "qla2xxx" / wwpn(name) / "tpgt_1"
        portals = {p["IQN"]: p["IPV4ADDR"] for p in ports.values() if "IQN" in p}
        for name in portals:
            self.tpgs[name] = ROOT / "iscsi" / name / "tpgt_1"
        self.core = ROOT / "core" / f"fileio_{10000 + int(device[:6], 16)}"
        self.record = Path("/run") / f"dorado-{device}.json"
        self.names = sorted(self.tpgs)
        if self.record.exists():
            record = json.loads(self.record.read_text())
            if record["ports"] != self.names:
                raise Fault("Detach volumes and reboot the dedicated VM after changing target ports")
            self.previous = {tuple(x) for x in record["exports"]}
        else:
            if self.core.exists() or any(p.parent.exists() for p in self.tpgs.values()):
                raise Fault("An LIO endpoint is already owned by another service")
            self.previous = set()
            self.remember(set())
        self.core.mkdir(exist_ok=True)
        for name, tpg in self.tpgs.items():
            tpg.mkdir(parents=True, exist_ok=True)
            enabled = read(tpg / "enable") == "1"
            options = dict(generate_node_acls="0", cache_dynamic_acls="0",
                           demo_mode_write_protect="1", prod_mode_write_protect="0")
            if name in portals:
                options["authentication"] = "0"
            for key, value in options.items():
                attr = tpg / "attrib" / key
                if read(attr) != value:
                    if enabled:
                        raise Fault(f"Unexpected live TPG option {key}")
                    attr.write_text(value)
            if name in portals:
                (tpg / "np" / (portals[name] + ":3260")).mkdir(exist_ok=True)
            else:
                for ini in self.config["fc"][name]:
                    (tpg / "acls" / wwpn(ini)).mkdir(exist_ok=True)
            if not enabled:
                (tpg / "enable").write_text("1")

    def online(self, wwn):
        return read(self.hosts[wwn] / "port_state") == "Online"

    def remember(self, exports):
        save(self.record, {"ports": self.names, "exports": sorted(exports)})
        self.previous = exports

    def paths(self, row):
        port, initiator, slot, wwn, _, _, _ = row
        tpg = self.tpgs[port]
        name = wwpn(initiator) if port in self.hosts else initiator
        lun = f"lun_{slot}"
        return (self.core / ("dl_" + wwn), tpg / "lun" / lun, tpg / "acls" / name / lun)

    def attach(self, row):
        store, lun, mapped = self.paths(row)
        _, _, _, wwn, path, size, readonly = row
        if any(c in path for c in ",\n") or len(os.fsencode(path)) >= 256:
            raise Fault("Invalid FILEIO backing path")
        if not store.exists():
            store.mkdir()
            (store / "control").write_text(f"fd_dev_name={path},fd_dev_size={size}")
            (store / "udev_path").write_text(path)
            (store / "enable").write_text("1")
            (store / "wwn/vpd_unit_serial").write_text(wwn[7:])
        if read(store / "udev_path") != path or not read(store / "wwn/vpd_unit_serial").endswith(wwn[7:]):
            raise Fault("Conflicting FILEIO object")
        lun.mkdir(exist_ok=True)
        ensure_link(lun / "dorado", store)
        mapped.mkdir(parents=True, exist_ok=True)
        ensure_link(mapped / "dorado", lun)
        (mapped / "write_protect").write_text("1" if readonly else "0")

    def apply(self, desired):
        # Record paths before changing configfs. Restart can undo an interrupted attach.
        previous = self.previous
        self.remember(previous | desired)
        keep = [self.paths(entry) for entry in desired]
        removed = [self.paths(entry) for entry in previous - desired]
        for store, lun, mapped in removed:
            if not any(item[2] == mapped for item in keep):
                remove_link(mapped)
                if mapped.parent.name.startswith("iqn.") and mapped.parent.exists():
                    if not list(mapped.parent.glob("lun_*")):
                        mapped.parent.rmdir()
        for lun in {entry[1] for entry in removed}:
            if not any(item[1] == lun for item in keep):
                remove_link(lun)
        for store in {entry[0] for entry in removed}:
            if store.is_dir() and not any(item[0] == store for item in keep):
                store.rmdir()
        for entry in sorted(desired):
            self.attach(entry)
        self.remember(desired)
