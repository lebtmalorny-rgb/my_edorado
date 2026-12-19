import argparse
import ipaddress
import json
import logging
import os
import re
import secrets
import signal
import subprocess
import threading
from pathlib import Path
from xml.etree import ElementTree as ET

from .model import Array, INITIATOR_IQN
from .pools import definitions
from .profiles import DEFAULT, PRODUCT, PROFILES
from .server import Server
from .storage import save

EXAMPLE = {
    "initial_profile": DEFAULT,
    "mode": "sim",
    "listen": "127.0.0.1",
    "port": 8088,
    "pool": "DoradoPool",
    "capacity_gib": 32,
    "fc": {
        "21000024ff010001": ["10000090fa010001"],
        "21000024ff010002": ["10000090fa010002"],
    },
    "iscsi": ["192.0.2.11", "192.0.2.12"],
    "iqns": ["iqn.2026-01.local.lab:compute01"],
}


def validate(config):
    definitions(config)
    if config.get("initial_profile", DEFAULT) not in PROFILES:
        raise ValueError("Unknown initial Dorado profile")
    if config["mode"] not in ("sim", "lio"):
        raise ValueError("Choose sim or lio")
    if not config["fc"] and not config["iscsi"]:
        raise ValueError("Configure at least one FC or iSCSI port")
    ipaddress.IPv4Address(config["listen"])
    for target, initiators in config["fc"].items():
        if not isinstance(initiators, list) or not initiators:
            raise ValueError("Configure initiator WWPNs for each target")
        for value in [target, *initiators]:
            if not re.fullmatch("[0-9a-f]{16}", value):
                raise ValueError("Use lowercase 16-digit WWPNs")
    if not isinstance(config.get("iscsi_chap_required", False), bool):
        raise ValueError("iscsi_chap_required must be a boolean")
    if not isinstance(config["iqns"], list) or any(
            not isinstance(iqn, str) or not INITIATOR_IQN.fullmatch(iqn) for iqn in config["iqns"]):
        raise ValueError("Invalid initiator IQN")
    if len(config["iqns"]) != len(set(config["iqns"])):
        raise ValueError("Repeated initiator IQN")
    if (config["mode"] == "lio" or config.get("iscsi_chap_required")) and config["iscsi"] and not config["iqns"]:
        raise ValueError("Specify allowed initiator IQNs")
    for ip in config["iscsi"]:
        if ipaddress.IPv4Address(ip).is_unspecified:
            raise ValueError("Explicit iSCSI portal address required")
    if len(config["iscsi"]) != len(set(config["iscsi"])):
        raise ValueError("Repeated iSCSI portal")


def initialize(directory, listen=None, profile=None):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = directory / "config.json"
    if not config.exists():
        save(config, dict(EXAMPLE, listen=listen or EXAMPLE["listen"],
                          initial_profile=profile or DEFAULT))
    elif profile:
        settings = json.loads(config.read_text())
        if (Path(settings.get("data_dir", directory / "data")) / "array.json").exists():
            raise ValueError("Use the web console to switch an existing array")
        save(config, dict(settings, initial_profile=profile))
    password = directory / "password"
    if not password.exists():
        with password.open("x") as stream:
            stream.write(secrets.token_urlsafe(32) + "\n")
    for filename in ("monitor.password", "profile.password", "network.password"):
        secret = directory / filename
        if not secret.exists():
            with secret.open("x") as stream:
                secret.chmod(0o600)
                stream.write(secrets.token_urlsafe(24) + "\n")
    key = directory / "key.pem"
    cert = directory / "cert.pem"
    if not key.exists() and not cert.exists():
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec",
                        "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                        "-days", "730", "-subj", "/CN=dorado-lab",
                        "-addext", "subjectAltName=DNS:dorado-lab,IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True)
    elif not key.exists() or not cert.exists():
        raise ValueError("Complete the TLS certificate and key pair")


def write_xml(config, directory, address, protocol, output, epoxy=False, chap=False):
    validate(config)
    if not address or not output:
        raise ValueError("Specify --address and --output")
    if chap and (protocol != "iSCSI" or not config["iqns"]):
        raise ValueError("--chap requires iSCSI and explicit initiator IQNs")
    if protocol == "iSCSI" and config.get("iscsi_chap_required") and not chap:
        raise ValueError("This array requires --chap for iSCSI")
    if protocol == "iSCSI" and not config["iscsi"] or protocol == "FC" and not config["fc"]:
        raise ValueError("Requested protocol is disabled")
    root = ET.Element("config")
    storage = ET.SubElement(root, "Storage")
    url = f"https://{address}:{config['port']}/deviceManager/rest/"
    fields = dict(RestURL=url, UserName="cinder", Product=PRODUCT, Protocol=protocol,
                  UserPassword=(directory / "password").read_text().strip())
    for name, value in fields.items():
        ET.SubElement(storage, name).text = value
    lun = ET.SubElement(root, "LUN")
    ET.SubElement(lun, "LUNType").text = "Thin"
    ET.SubElement(lun, "StoragePool").text = ";".join(p["name"] for p in definitions(config).values())
    if protocol == "iSCSI":
        iscsi = ET.SubElement(root, "iSCSI")
        separator = ";" if epoxy else " "
        ET.SubElement(iscsi, "DefaultTargetIP").text = separator.join(config["iscsi"])
        if epoxy or chap:
            for name in config["iqns"]:
                node = ET.SubElement(iscsi, "Initiator", Name=name)
                if epoxy:
                    node.set("TargetPortGroup", "Dorado-iSCSI")
                if chap:
                    password = secrets.token_urlsafe(12)
                    while password.startswith("NULL"):
                        password = secrets.token_urlsafe(12)
                    node.set("CHAPinfo", f"dorado-{secrets.token_hex(6)};{password}")
    ET.indent(root)
    with os.fdopen(os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        ET.ElementTree(root).write(stream, encoding="utf-8", xml_declaration=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Dorado Lab for OpenStack Cinder")
    parser.add_argument("action", choices=["init", "serve", "xml", "probe", "status"])
    parser.add_argument("--dir", type=Path, default=Path("/var/lib/dorado"))
    parser.add_argument("--listen", help="management IPv4 for initial config")
    parser.add_argument("--profile", choices=list(PROFILES), help="initial array profile for init")
    parser.add_argument("--address", help="management address used by Cinder")
    parser.add_argument("--protocol", choices=["FC", "iSCSI"], default="FC")
    parser.add_argument("--output")
    parser.add_argument("--epoxy", action="store_true", help="upstream 2025.1 iSCSI XML")
    parser.add_argument("--chap", action="store_true", help="generate iSCSI CHAP credentials per IQN in XML")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    if args.chap and args.action != "xml":
        parser.error("--chap requires xml")
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO)
    directory = args.dir.resolve()
    if args.action == "probe":
        from .target import probe
        print(json.dumps(probe(), indent=2))
        return
    if args.action == "init":
        initialize(directory, args.listen, args.profile)
        return
    if args.profile:
        parser.error("--profile requires init")
    config = json.loads((directory / "config.json").read_text())
    validate(config)
    data_dir = Path(config.get("data_dir", directory / "data"))
    if "data_dir" in config and (not data_dir.is_absolute() or not data_dir.is_dir()):
        raise ValueError("Provide an existing absolute data directory")
    if args.action == "xml":
        write_xml(config, directory, args.address, args.protocol, args.output, args.epoxy, args.chap)
        return
    if args.action == "status":
        state = json.loads((data_dir / "array.json").read_text())
        print(json.dumps(state, indent=2))
        return
    target = None
    if config["mode"] == "lio":
        from .target import Target
        if not Path("/sys/kernel/config").is_mount():
            raise ValueError("LIO requires mounted configfs in the dedicated Linux VM")
        subprocess.run(["modprobe", "target_core_file"], check=True)
        if config["fc"]:
            subprocess.run(["modprobe", "tcm_qla2xxx"], check=True)
        if config["iscsi"]:
            subprocess.run(["modprobe", "iscsi_target_mod"], check=True)
        target = Target(config)
    array = Array(data_dir, config, target)
    with Server(array, directory) as server:
        logging.info("Dorado Lab %s on %s:%d", config["mode"], *server.server_address)

        def stop(signum, frame):
            threading.Thread(target=server.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        server.serve_forever()
        with array.lock:
            array.failed = True


if __name__ == "__main__":
    main()
