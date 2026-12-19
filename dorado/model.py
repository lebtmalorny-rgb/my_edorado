"""Subset of the OceanStor wire protocol exercised by Cinder's SCSI drivers."""
import copy
import json
import logging
import re
import secrets
import threading

from .storage import Fault, Storage, chap_credentials, sync_directory
from .history import record
from .pools import definitions, owner
from .profiles import DEFAULT, PRODUCT, PROFILES, occupied

GIB = 2 * 1024 * 1024  # 512-byte sectors
TYPES = {
    "lun": "11", "snapshot": "27", "host": "21", "hostgroup": "14",
    "lungroup": "256", "portgroup": "257", "mappingview": "245",
    "fc_initiator": "223", "iscsi_initiator": "222",
    "fc_port": "212", "eth_port": "213", "luncopy": "219",
}
KINDS = {value: key for key, value in TYPES.items()}
COLLECTIONS = ("host", "hostgroup", "lungroup", "portgroup", "mappingview",
               "fc_initiator", "iscsi_initiator", "lun", "snapshot", "clonepair", "luncopy")
NOT_FOUND = {"lun": 1077936859, "snapshot": 1077937880, "host": 1077937498,
             "mappingview": 1077951819, "clonepair": 1073798147, "luncopy": 50338560}
DISKS = ("lun", "snapshot")
INITIATORS = ("fc_initiator", "iscsi_initiator")
INITIATOR_IQN = re.compile(r"iqn\.[a-z0-9.:-]{1,215}")
GROUPS = {"hostgroup": ("host",), "lungroup": DISKS, "portgroup": ("fc_port", "eth_port")}


def truth(value):
    return "true" if value else "false"


def iqn(device, ip):
    return f"iqn.2026-01.local.lab:dorado:{device}:0:0:{ip}"


def new_state():
    state = {key: {} for key in COLLECTIONS}
    state.update(version=1, device=secrets.token_hex(10), next_id=1, members={},
                 views={}, files={}, slots={})
    return state


class Array:
    def __init__(self, directory, config, target=None):
        self.config = config
        self.pools = definitions(config)
        self.storage = Storage(directory, self.pools)
        self.lock = threading.RLock()
        self.target = target
        self.failed = False
        try:
            self._load(config)
        except Exception:
            self.storage.lock.close()
            raise

    def _load(self, config):
        existing = self.storage.catalog.exists()
        if existing:
            self.db = json.loads(self.storage.catalog.read_text())
            if self.db["version"] not in (1, 2, 3):
                raise ValueError("Unknown catalog version")
            if self.db["version"] >= 2 and "chap" not in self.db:
                raise Fault("Missing iSCSI CHAP catalog")
        else:
            self.db = new_state()
        # Legacy arrays always reported V600R005C11, even if the seed changed.
        migrate = "dorado_profile" not in self.db
        seed = DEFAULT if existing else config.get("initial_profile", DEFAULT)
        if self.db.setdefault("dorado_profile", seed) not in PROFILES:
            raise ValueError("Unknown Dorado profile")
        self.db.setdefault("luncopy", {})
        refs = self.db.setdefault("chap", {})
        if set(refs) != {k for k, v in self.db["iscsi_initiator"].items() if v.get("USECHAP") == "true"}:
            raise Fault("Inconsistent iSCSI CHAP catalog")
        for name, generation in refs.items():
            self.storage.read_chap(name, generation)
        self.device = self.db["device"]
        for lun in self.db["lun"].values():
            pool = self.pools.get(lun["PARENTID"])
            if not pool or pool["name"] != lun["PARENTNAME"]:
                raise ValueError("Cannot remove or rename an occupied pool")
        if set(self.db["files"]) != self.db["lun"].keys() | self.db["snapshot"].keys():
            raise ValueError("Inconsistent disk inventory")
        for key, pool in self.pools.items():
            if pool["capacity_gib"] * GIB < self.used(key):
                raise ValueError(f"Insufficient capacity in pool {key}")
        for key, generation in self.db["files"].items():
            path = self.storage.path(generation, owner(self.db, key))
            if path.is_symlink() or not path.is_file() or path.stat().st_size != int(self.disk(key)["CAPACITY"]) * 512:
                raise ValueError(f"Invalid backing file for object {key}")
        if len(self.pools) > 1:
            migrate |= self.db.get("pools") != self.pools
            self.db["pools"] = self.pools
        else:
            self.db.pop("pools", None)
        self.ports = self.make_ports()
        profile = {k: config[k] for k in ("mode", "fc", "iscsi", "iqns")}
        if self.db.get("profile") != profile:
            if any(self.mappings()):
                raise Fault("Detach all volumes before switching target mode or topology")
            self.db["profile"] = profile
            migrate = True
        self.db["portgroup"].pop("iscsi-all", None)
        self.db["members"].pop("iscsi-all", None)
        if config["iscsi"]:
            self.db["portgroup"]["iscsi-all"] = dict(ID="iscsi-all", TYPE="257", NAME="Dorado-iSCSI")
            self.db["members"]["iscsi-all"] = [key for key, port in self.ports.items() if "IQN" in port]
        desired = self.exports()
        if migrate or self.db["version"] != self.catalog_version():
            self.db["version"] = self.catalog_version()
            self.storage.commit(self.db)
        if self.target:
            self.target.start(self.device, self.ports)
            self.apply_exports(desired)

    def catalog_version(self):
        if len(self.pools) > 1:
            return 3  # Older daemons must not interpret other pools as pool zero.
        # A pre-CHAP server must never restore protected mappings as plain iSCSI.
        return 2 if self.db["chap"] or self.config.get("iscsi_chap_required") else 1

    def switch_profile(self, expected, selected):
        with self.lock:
            if self.failed or self.db["dorado_profile"] != expected or occupied(self.db):
                raise Fault("Profile changed or array in use", 409)
            if selected not in PROFILES or selected == expected:
                raise Fault("Invalid profile", 400)
            updated = dict(self.db, dorado_profile=selected)
            record(self.db, updated)
            self.storage.commit(updated)
            self.db = updated

    def make_ports(self):
        ports = {}
        for i, wwn in enumerate(sorted(self.config["fc"])):
            key = str(10000 + i)
            ports[key] = dict(ID=key, TYPE="212", WWN=wwn, HEALTHSTATUS="1",
                              RUNNINGSTATUS="10", PARENTID="0A", PARENTNAME="0A",
                              LOCATION=f"CTE0.A.{i}", PORTID=str(i))
        for i, ip in enumerate(self.config["iscsi"]):
            key = str(20000 + i)
            ports[key] = dict(ID=key, TYPE="213", IPV4ADDR=ip, HEALTHSTATUS="1",
                              RUNNINGSTATUS="10", IQN=iqn(self.device, ip))
        return ports

    def used(self, pool="0"):
        return sum(int(obj["CAPACITY"]) for kind in DISKS for key, obj in self.db[kind].items()
                   if owner(self.db, key) == pool)

    def pool(self, key="0"):
        limit = self.pools[key]["capacity_gib"] * GIB
        free = str(limit - self.used(key))
        allocated = sum(int(obj["CAPACITY"]) for obj in self.db["lun"].values() if obj["PARENTID"] == key)
        return dict(ID=key, NAME=self.pools[key]["name"], HEALTHSTATUS="1", RUNNINGSTATUS="27",
                    USAGETYPE="1", USERTOTALCAPACITY=str(limit), USERFREECAPACITY=free,
                    DATASPACE=free, LUNCONFIGEDCAPACITY=str(allocated), TIER0CAPACITY=str(limit))

    def links(self, initiator):
        return [wwn for wwn, allowed in self.config["fc"].items()
                if initiator in allowed and (not self.target or self.target.online(wwn))]

    def members(self, group):
        return self.db["members"].get(group, [])

    def mappings(self):
        for view in self.db["views"].values():
            for host in self.members(view.get("hostgroup")):
                for disk in self.members(view.get("lungroup")):
                    yield host, disk, view.get("portgroup")

    def mapped(self, key):
        return any(disk == key for _, disk, _ in self.mappings())

    def disk(self, key):
        if key in self.db["snapshot"]:
            return self.db["snapshot"][key]
        return self.get("lun", key)

    def exports(self):
        result = set()
        for host, disk, group in self.mappings():
            for port_id, port in self.ports.items():
                if group and port_id not in self.members(group):
                    continue
                fc = "WWN" in port
                kind = "fc_initiator" if fc else "iscsi_initiator"
                target = port["WWN"] if fc else port["IQN"]
                for name, ini in self.db[kind].items():
                    if ini.get("PARENTID") != host:
                        continue
                    if fc and name not in self.config["fc"][target]:
                        continue
                    if not fc and self.config["iqns"] and name not in self.config["iqns"]:
                        raise Fault("Initiator removed from allowlist while mapped")
                    if not fc and self.config.get("iscsi_chap_required") and name not in self.db["chap"]:
                        raise Fault("Enable CHAP for the initiator before mapping a LUN")
                    obj = self.disk(disk)
                    result.add((target, name, self.db["slots"][disk], obj["WWN"],
                                str(self.storage.path(self.db["files"][disk])),
                                int(obj["CAPACITY"]) * 512, disk in self.db["snapshot"]))
        return result

    def apply_exports(self, exports):
        # Secrets must never become part of the persistent export journal.
        refs = self.db["chap"]
        access = {}
        for _, name, *_ in exports:
            if name.startswith("iqn.") and name not in access:
                access[name] = self.storage.read_chap(name, refs[name]) if name in refs else None
        self.target.apply(exports, access)

    def execute(self, method, path, query=None, body=None):
        with self.lock:
            if self.failed:
                raise Fault("Storage reconciliation required, restart after checking LIO")
            path = path.strip("/")
            kind, _, action = path.partition("/")
            kind = kind.lower()
            query = query or {}
            if method == "GET":
                return self.read(kind, action, query)
            before = self.db
            old_exports = self.exports() if self.target else set()
            applying = False
            self.db = copy.deepcopy(before)
            try:
                result = self.write(method, kind, action, query, body or {})
                if self.db == before:
                    return result
                if self.target or self.config.get("iscsi_chap_required"):
                    desired = self.exports()
                    if self.target and desired != old_exports:
                        applying = True
                        self.apply_exports(desired)
                record(before, self.db)
                self.storage.commit(self.db)
            except Exception:
                self.db = before
                try:
                    if applying:
                        self.apply_exports(old_exports)
                    self.storage.discard(self.storage.staged)
                except Exception:
                    logging.exception("Could not restore previous exports")
                    self.failed = True
                raise
            try:
                sync_directory(self.storage.root)
                obsolete = self.storage.files(before) - self.storage.files(self.db)
                self.storage.discard(obsolete)
            except OSError:
                logging.exception("Check storage directory for old file generations")
            return result

    def get(self, kind, key):
        if kind in ("fc_port", "eth_port"):
            if self.ports.get(key, {}).get("TYPE") == TYPES[kind]:
                return self.ports[key]
        elif key in self.db[kind]:
            return self.db[kind][key]
        raise Fault(f"{kind} not found", NOT_FOUND.get(kind, 1077948996))

    def describe(self, kind, obj):
        item = obj.copy()
        key = item["ID"]
        if kind in INITIATORS:
            item["ISFREE"] = truth(not item.get("PARENTID"))
            if kind == "fc_initiator":
                item["RUNNINGSTATUS"] = "27" if self.links(key) else "28"
        if kind in DISKS or kind == "host":
            group = "hostgroup" if kind == "host" else "lungroup"
            item["ISADD2" + group.upper()] = truth(any(key in self.members(g) for g in self.db[group]))
            if kind in DISKS:
                item["EXPOSEDTOINITIATOR"] = truth(self.mapped(key))
        if kind == "mappingview":
            group = self.db["views"][key].get("lungroup")
            reserved = {self.db["slots"][k] for k in self.members(group)}
            item["AVAILABLEHOSTLUNIDLIST"] = json.dumps(sorted(set(range(1, 256)) - reserved))
        return item

    def inventory(self, kind):
        if kind in ("clonepair", "luncopy") and kind != PROFILES[self.db["dorado_profile"]]["copy"].lower():
            raise Fault("Copy method unavailable on this profile", 1077949067)
        if kind == "storagepool":
            return [self.pool(key) for key in self.pools]
        if kind == "controller":
            return [dict(ID="0A", LOCATION="0A")]
        if kind in ("fc_port", "eth_port"):
            result = [p.copy() for p in self.ports.values() if p["TYPE"] == TYPES[kind]]
            for port in result:
                if self.target and "WWN" in port and not self.target.online(port["WWN"]):
                    port["RUNNINGSTATUS"] = "11"
            return result
        if kind == "iscsi_tgt_port":
            return [dict(ID="0+" + p["IQN"] + ",0", ETHPORTID=p["ID"])
                    for p in self.ports.values() if "IQN" in p]
        if kind not in COLLECTIONS:
            raise Fault("Unsupported resource", 1077949067)
        rows = self.db[kind].copy()
        if kind == "fc_initiator":
            for initiators in self.config["fc"].values():
                for name in initiators:
                    rows.setdefault(name, dict(ID=name, TYPE="223"))
        return [self.describe(kind, item) for item in rows.values()]

    def associated(self, kind, query, rows):
        other = KINDS[query["ASSOCIATEOBJTYPE"]]
        key = query["ASSOCIATEOBJID"]
        if other == "mappingview":
            ids = [self.db["views"].get(key, {}).get(kind)]
        elif kind == "mappingview":
            ids = [v for v, links in self.db["views"].items() if links.get(other) == key]
        elif other == "host" and kind in DISKS:
            ids = [disk for host, disk, _ in self.mappings() if host == key]
            for row in rows:
                if row["ID"] in ids:
                    slot = self.db["slots"][row["ID"]]
                    row["ASSOCIATEMETADATA"] = json.dumps({"HostLUNID": slot})
        elif other in GROUPS:
            ids = self.members(key)
        elif kind in GROUPS:
            ids = [g for g in self.db[kind] if key in self.members(g)]
        else:
            raise Fault("Unknown association")
        return [row for row in rows if row["ID"] in ids]

    def read(self, kind, action, query):
        if kind == "system" and not action:
            profile = PROFILES[self.db["dorado_profile"]]
            return dict(ID=self.device, NAME="Dorado Lab", PRODUCTVERSION=profile["version"],
                        PRODUCTNAME=PRODUCT, HEALTHSTATUS="1", RUNNINGSTATUS="1")
        if kind == "license" and action == "feature":
            features = dict(SmartThin=1, HyperSnap=1)
            if self.db["dorado_profile"] == "v3":
                features["HyperCopy"] = 1
            return [features]
        if kind == "host_link":
            name = query["INITIATOR_PORT_WWN"].lower()
            return [dict(INITIATOR_PORT_WWN=name, TARGET_PORT_WWN=wwn)
                    for wwn in self.links(name)]
        if kind == "mappingview" and action == "associate/lungroup" and query.get("ASSOCIATEOBJTYPE") == "245":
            kind = "lungroup"
        rows = self.inventory(kind)
        if action and action != "count" and action.split("/")[0] != "associate":
            for row in rows:
                if row["ID"] == action:
                    return row
            raise Fault(f"{kind} not found", NOT_FOUND.get(kind, 1077948996))
        if "ASSOCIATEOBJTYPE" in query:
            rows = self.associated(kind, query, rows)
        filters = {k: query[k] for k in ("ISFREE", "PARENTID", "PARENTTYPE") if k in query}
        if query.get("filter"):
            field, value = query["filter"].split("::", 1)
            filters[field] = value
        for field, value in filters.items():
            rows = [row for row in rows if str(row.get(field)) == value]
        if action == "count":
            return {"COUNT": str(len(rows))}
        if "range" in query:
            start, end = query["range"].strip("[]").split("-")
            rows = rows[int(start):int(end)]
        return rows

    def allocate_id(self):
        key = str(self.db["next_id"])
        self.db["next_id"] += 1
        return key

    def unique(self, kind, name, key=None):
        if not isinstance(name, str) or not name.strip() or len(name) > 255:
            raise Fault("Invalid name")
        if any(v["NAME"] == name and v["ID"] != key for v in self.db[kind].values()):
            raise Fault("Name already exists", 1077948993)

    def create(self, kind, data):
        self.unique(kind, data["NAME"])
        key = self.allocate_id()
        obj = dict(ID=key, NAME=data["NAME"], TYPE=TYPES[kind],
                   DESCRIPTION=data.get("DESCRIPTION", ""))
        if kind in DISKS:
            self.create_disk(kind, obj, data)
        elif kind in GROUPS:
            self.db["members"][key] = []
        elif kind == "mappingview":
            self.db["views"][key] = {}
        self.db[kind][key] = obj
        return self.describe(kind, obj)

    def create_disk(self, kind, obj, data):
        key = obj["ID"]
        parent = str(data["PARENTID"])
        if kind == "snapshot":
            source = self.get("lun", parent)
            pool = source["PARENTID"]
            size = int(source["CAPACITY"])
            parent_name = source["NAME"]
        else:
            pool = parent
            if pool not in self.pools or str(data.get("ALLOCTYPE", "1")) != "1":
                raise Fault("Use thin LUNs on a configured pool")
            for option in ("ENABLESMARTDEDUP", "ENABLECOMPRESSION"):
                if str(data.get(option, False)).lower() == "true":
                    raise Fault("Unsupported storage feature")
            size = int(data["CAPACITY"])
            parent_name = self.pools[pool]["name"]
        if size <= 0 or self.used(pool) + size > self.pools[pool]["capacity_gib"] * GIB:
            raise Fault("Invalid capacity or pool full")
        available = set(range(1, 256)) - set(self.db["slots"].values())
        if not available:
            raise Fault("No available SCSI LUN numbers")
        self.db["slots"][key] = min(available)
        source_file = self.db["files"][parent] if kind == "snapshot" else None
        self.db["files"][key] = self.storage.prepare(size, source_file, kind == "snapshot" and self.mapped(parent), pool)
        obj.update(WWN="6001405" + secrets.token_hex(13)[:25], PARENTID=parent,
                   PARENTNAME=parent_name, HEALTHSTATUS="1", ALLOCTYPE="1",
                   RUNNINGSTATUS="45" if kind == "snapshot" else "27",
                   CAPACITY=str(size), IOCLASSID="", HASRSSOBJECT="{}", SUBTYPE="0",
                   OWNINGCONTROLLER="0A")
        if kind == "snapshot":
            obj.update(ROLLBACKRATE="0", ROLLBACKENDTIME="-1", USERCAPACITY=str(size))

    def replace_disk(self, key, source, size):
        obj = self.get("lun", key)
        old_size = int(obj["CAPACITY"])
        if self.mapped(key) or size < max(old_size, int(self.disk(source)["CAPACITY"])):
            raise Fault("Detach destination and check size")
        pool = obj["PARENTID"]
        if self.used(pool) + size - old_size > self.pools[pool]["capacity_gib"] * GIB:
            raise Fault("Pool full")
        self.db["files"][key] = self.storage.prepare(size, self.db["files"][source],
                                                    self.mapped(source), pool)
        obj["CAPACITY"] = str(size)
        return obj

    def snapshot_op(self, action, data):
        if action == "activate":
            for key in data["SNAPSHOTLIST"]:
                self.get("snapshot", str(key))["RUNNINGSTATUS"] = "43"
            return {}
        snap = self.get("snapshot", str(data["ID"]))
        if action == "stop" and not self.mapped(snap["ID"]):
            snap["RUNNINGSTATUS"] = "45"
        elif action == "rollback" and snap["RUNNINGSTATUS"] == "43":
            parent = self.get("lun", snap["PARENTID"])
            self.replace_disk(parent["ID"], snap["ID"], int(parent["CAPACITY"]))
            snap.update(ROLLBACKRATE="100", ROLLBACKENDTIME="0")
        else:
            raise Fault("Invalid snapshot state")
        return snap

    def luncopy(self, method, action, data):
        if method == "POST" and not action:
            def endpoint(field):
                match = re.fullmatch(r"INVALID;([0-9]+);INVALID;INVALID;INVALID", data[field])
                if not match:
                    raise Fault("Invalid LUNCopy endpoint")
                return match[1]

            source, dest = endpoint("SOURCELUN"), endpoint("TARGETLUN")
            if (source == dest or self.mapped(dest) or
                    int(self.disk(source)["CAPACITY"]) > int(self.get("lun", dest)["CAPACITY"])):
                raise Fault("Invalid LUNCopy destination")
            self.unique("luncopy", data["NAME"])
            key = self.allocate_id()
            job = dict(ID=key, TYPE=TYPES["luncopy"], NAME=data["NAME"],
                       sourceID=source, targetID=dest, HEALTHSTATUS="1", RUNNINGSTATUS="41")
            self.db["luncopy"][key] = job
            return job
        if method == "PUT" and action in ("start", "stop"):
            job = self.get("luncopy", str(data["ID"]))
            if job["RUNNINGSTATUS"] != "40" and action == "start":
                dest = self.get("lun", job["targetID"])
                self.replace_disk(dest["ID"], job["sourceID"], int(dest["CAPACITY"]))
                job["RUNNINGSTATUS"] = "40"
            return job
        raise Fault("Unknown LUNCopy action")

    def clone(self, method, action, data):
        if method == "POST" and action == "relation":
            source, dest = str(data["sourceID"]), str(data["targetID"])
            self.disk(source)
            self.get("lun", dest)
            if source == dest or self.mapped(dest):
                raise Fault("Invalid clone destination")
            key = self.allocate_id()
            pair = dict(ID=key, sourceID=source, targetID=dest, copyStatus="0", syncStatus="0")
            self.db["clonepair"][key] = pair
            return pair
        if method == "PUT" and action == "synchronize":
            pair = self.get("clonepair", str(data["ID"]))
            if int(data["copyAction"]) == 0 and pair["syncStatus"] != "2":
                dest = self.get("lun", pair["targetID"])
                self.replace_disk(dest["ID"], pair["sourceID"], int(dest["CAPACITY"]))
                pair["syncStatus"] = "2"
            return pair
        raise Fault("Unknown clone action")

    def update_chap(self, row, data):
        row.setdefault("USECHAP", "false")
        if not {"USECHAP", "CHAPNAME", "CHAPPASSWORD"}.intersection(data):
            return
        key = row["ID"]
        enabled = str(data.get("USECHAP")).lower()
        if enabled == "true":
            credentials = chap_credentials(data.get("CHAPNAME"), data.get("CHAPPASSWORD"))
        elif enabled == "false" and "CHAPNAME" not in data and "CHAPPASSWORD" not in data:
            credentials = None
        else:
            raise Fault("Invalid iSCSI CHAP request")
        refs = self.db["chap"]
        previous = self.storage.read_chap(key, refs[key]) if key in refs else None
        if previous == credentials:
            return
        if any(ini == key for _, ini, *_ in self.exports()):
            raise Fault("Detach all LUNs from this initiator before changing CHAP")
        if credentials:
            refs[key] = self.storage.prepare_chap(key, credentials)
        else:
            refs.pop(key, None)
        row["USECHAP"] = enabled
        self.db["version"] = self.catalog_version()

    def initiator(self, method, kind, action, data):
        key = data.get("ID", action)
        if kind == "fc_initiator":
            if {"USECHAP", "CHAPNAME", "CHAPPASSWORD"}.intersection(data):
                raise Fault("CHAP applies only to iSCSI")
            key = key.lower()
            if not any(key in values for values in self.config["fc"].values()):
                raise Fault("Unknown initiator WWPN")
        else:
            if (not isinstance(key, str) or not INITIATOR_IQN.fullmatch(key)
                    or action not in ("", key, "remove_iscsi_from_host")):
                raise Fault("Invalid initiator IQN")
            if self.config["iqns"] and key not in self.config["iqns"]:
                raise Fault("Unknown initiator IQN")
        row = self.db[kind].setdefault(key, dict(ID=key, TYPE=TYPES[kind]))
        if kind == "iscsi_initiator":
            self.update_chap(row, data)
        if method == "PUT":
            if action in ("remove_fc_from_host", "remove_iscsi_from_host"):
                row.pop("PARENTID", None)
                row.pop("PARENTTYPE", None)
            elif "PARENTID" in data:
                host = self.get("host", str(data["PARENTID"]))
                if row.get("PARENTID", host["ID"]) != host["ID"]:
                    raise Fault("Initiator already belongs to another host")
                row.update(PARENTID=host["ID"], PARENTTYPE=21)
            elif kind != "iscsi_initiator":
                raise Fault("Missing host")
        return self.describe(kind, row)

    def associate(self, method, kind, action, params):
        if kind == "host":
            kind = "hostgroup"
        if kind == "port":
            kind = "portgroup"
        key, other = str(params["ID"]), str(params["ASSOCIATEOBJID"])
        if key == "iscsi-all":
            raise Fault("Configured port group")
        self.get(kind, key)
        objtype = KINDS[str(params["ASSOCIATEOBJTYPE"])]
        if kind == "mappingview":
            self.get(objtype, other)
            links = self.db["views"][key]
            if objtype not in GROUPS or links.get(objtype, other) != other:
                raise Fault("Invalid view association")
            if method == "PUT" and action == "create_associate":
                links[objtype] = other
            elif method == "PUT" and action == "remove_associate":
                links.pop(objtype, None)
            else:
                raise Fault("Unexpected mapping operation")
            return {}
        if kind == "portgroup" and other in self.ports:
            objtype = KINDS[self.ports[other]["TYPE"]]
        if objtype not in GROUPS[kind]:
            raise Fault("Unexpected member type")
        self.get(objtype, other)
        members = self.members(key)
        if method == "POST":
            if other not in members:
                members.append(other)
        elif method == "DELETE":
            if other in members:
                members.remove(other)
        else:
            raise Fault("Unexpected group operation")
        return {}

    def delete(self, kind, key):
        self.get(kind, key)
        if key == "iscsi-all":
            raise Fault("Configured port group")
        if any(key in group for group in self.db["members"].values()):
            raise Fault("Object belongs to a group")
        if any(key in view.values() for view in self.db["views"].values()):
            raise Fault("Group in use")
        if kind == "host" and any(ini.get("PARENTID") == key for k in INITIATORS
                                  for ini in self.db[k].values()):
            raise Fault("Host has initiators")
        if kind in DISKS:
            if any(s["PARENTID"] == key for s in self.db["snapshot"].values()):
                raise Fault("LUN has snapshots")
            if any(key in (pair["sourceID"], pair["targetID"])
                   for task in ("clonepair", "luncopy") for pair in self.db[task].values()):
                raise Fault("Disk has copy jobs")
            del self.db["files"][key]
            del self.db["slots"][key]
        if kind in GROUPS:
            del self.db["members"][key]
        if kind == "mappingview":
            del self.db["views"][key]
        del self.db[kind][key]
        return {}

    def write(self, method, kind, action, query, data):
        if kind not in COLLECTIONS and kind != "port":
            raise Fault("Unsupported resource")
        if kind in INITIATORS and method in ("POST", "PUT"):
            return self.initiator(method, kind, action, data)
        if action.lower() in ("create_associate", "remove_associate", "associate", "associate/portgroup"):
            return self.associate(method, kind, action.lower(), {**query, **data})
        if kind in ("clonepair", "luncopy") and method != "DELETE":
            if kind != PROFILES[self.db["dorado_profile"]]["copy"].lower():
                raise Fault("Copy method unavailable on this profile")
            operation = self.clone if kind == "clonepair" else self.luncopy
            return operation(method, action, data)
        if kind == "lun" and method == "PUT" and action == "expand":
            key = str(data["ID"])
            return self.replace_disk(key, key, int(data["CAPACITY"]))
        if kind == "snapshot" and (method, action) in (
                ("POST", "activate"), ("PUT", "rollback"), ("PUT", "stop")):
            return self.snapshot_op(action, data)
        if method == "POST" and not action and kind in COLLECTIONS:
            return self.create(kind, data)
        if method == "DELETE" and action and kind in COLLECTIONS and kind not in INITIATORS:
            return self.delete(kind, action)
        if method == "PUT" and action and kind in (*DISKS, "host", "portgroup"):
            obj = self.get(kind, action)
            if action == "iscsi-all" or (kind in DISKS and set(data) - {"ID", "TYPE", "NAME", "DESCRIPTION"}):
                raise Fault("Unsupported property change")
            if "NAME" in data:
                self.unique(kind, data["NAME"], action)
                obj["NAME"] = data["NAME"]
            if "DESCRIPTION" in data:
                obj["DESCRIPTION"] = data["DESCRIPTION"]
            return obj
        raise Fault("Unsupported operation")
