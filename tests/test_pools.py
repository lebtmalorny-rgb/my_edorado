"""Capacity, storage isolation and migration for several pools on one array."""
import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from dorado.__main__ import EXAMPLE, validate, write_xml
from dorado.model import Array, GIB
from dorado.monitor import Sampler
from dorado.storage import Fault, save


def multi(config, directory=None):
    config = config.copy()
    pools = [dict(id="0", name=config.pop("pool"), capacity_gib=config.pop("capacity_gib")),
             dict(id="7", name="Backup", capacity_gib=2)]
    if directory:
        pools[1]["data_dir"] = str(directory)
    return dict(config, pools=pools)


class PoolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.other = self.root / "disk"
        self.other.mkdir()
        self.legacy = dict(EXAMPLE, capacity_gib=1)
        self.config = multi(self.legacy, self.other)

    def start(self, config):
        save(self.root / "config.json", config)
        self.array = Array(self.root / "data", config)
        self.addCleanup(self.array.storage.lock.close)
        self.call = self.array.execute

    def create(self, name, pool="0", size=GIB):
        return self.call("POST", "lun", body=dict(NAME=name, PARENTID=pool, CAPACITY=size))

    def test_limits_snapshots_and_inventory(self):
        self.start(self.config)
        self.create("primary")
        lun = self.create("backup", "7")
        self.call("POST", "snapshot", body=dict(PARENTID=lun["ID"], NAME="snap"))
        self.assertEqual("Backup", lun["PARENTNAME"])
        for pool in ("0", "7", "99"):
            with self.assertRaises(Fault):
                self.create("overflow", pool, 1)
        with self.assertRaises(Fault):
            self.call("PUT", "lun/expand", body=dict(ID=lun["ID"], CAPACITY=GIB+1))
        self.assertEqual(["0", "7"], [p["ID"] for p in self.call("GET", "storagepool")])
        self.assertEqual("2", self.call("GET", "storagepool/count")["COUNT"])
        self.assertEqual("0", self.call("GET", "storagepool/7")["USERFREECAPACITY"])
        self.assertEqual(str(GIB), self.call("GET", "storagepool", {"filter": "NAME::Backup"})[0]["LUNCONFIGEDCAPACITY"])
        self.assertEqual([lun["ID"]], [v["ID"] for v in self.call("GET", "lun", {"PARENTID": "7"})])
        sampler = Sampler(self.root)
        sampler.sample()
        report = sampler.report("pool:7")
        self.assertEqual(3 * 2**30, report["used"])
        self.assertEqual(["0", "7", "7"], [v["pool_id"] for v in report["volumes"]])
        self.assertEqual(2 * 2**30, report["pools"][1]["used"])
        self.assertEqual(1, report["pools"][1]["pool_stats"]["provisioned_capacity_gb"])
        self.assertEqual("sim", report["trend"]["points"][-1]["status"])
        self.assertNotIn(str(self.other), json.dumps(report))

    def test_migration_reorder_copy_resize_and_rollback(self):
        self.start(self.legacy)
        src = self.create("original", size=128)
        self.array.storage.path(self.array.db["files"][src["ID"]]).write_bytes(b"hello".ljust(65536, b"\0"))
        self.array.storage.lock.close()
        self.start(self.config)
        self.assertEqual(3, self.array.db["version"])
        self.assertEqual(src["WWN"], self.call("GET", "lun/"+src["ID"])["WWN"])
        dest = self.create("clone", "7", size=128)
        job = self.call("POST", "clonepair/relation", body=dict(sourceID=src["ID"], targetID=dest["ID"]))
        self.call("PUT", "clonepair/synchronize", body=dict(ID=job["ID"], copyAction="0"))
        self.call("DELETE", "clonepair/"+job["ID"])
        self.assertEqual(b"hello", next(self.other.glob("*.img")).read_bytes()[:5])
        with patch.object(self.array.storage, "commit", side_effect=OSError):
            with self.assertRaises(OSError):
                self.call("PUT", "lun/expand", body=dict(ID=dest["ID"], CAPACITY=256))
        self.assertEqual(1, len(list(self.other.glob("*.img"))))
        self.array.storage.lock.close()
        self.config["pools"].reverse()
        self.start(self.config)
        self.assertEqual(128, int(self.call("GET", "lun/"+dest["ID"])["CAPACITY"]))
        self.call("PUT", "lun/expand", body=dict(ID=dest["ID"], CAPACITY=256))
        self.assertEqual(str(2 * GIB - 256), self.call("GET", "storagepool/7")["USERFREECAPACITY"])
        self.call("DELETE", "lun/"+dest["ID"])
        self.assertEqual([], list(self.other.glob("*.img")))
        self.assertEqual(1, len(list((self.root / "data").glob("*.img"))))
        self.array.storage.lock.close()
        self.start(self.legacy)
        catalog = json.loads(self.array.storage.catalog.read_text())
        self.assertEqual(1, catalog["version"])
        self.assertNotIn("pools", catalog)
        self.assertEqual(src["WWN"], catalog["lun"][src["ID"]]["WWN"])

    def test_multi_pool_catalog_keeps_chap_protection_when_returning_to_one_pool(self):
        legacy = dict(self.legacy, iscsi_chap_required=True)
        self.start(multi(legacy))
        self.assertEqual(3, self.array.db["version"])
        self.array.storage.lock.close()
        self.start(legacy)
        self.assertEqual(2, json.loads(self.array.storage.catalog.read_text())["version"])

    def test_missing_pool_or_directory_does_not_reassign_files(self):
        self.start(self.config)
        self.create("keep", "7", 128)
        self.array.storage.lock.close()
        before = self.array.storage.catalog.read_bytes()
        for config in (self.legacy, multi(self.legacy, self.root / "missing"),
                       multi(self.legacy), multi(self.legacy, self.root / "data")):
            with self.assertRaises(ValueError):
                self.start(config)
            self.assertEqual(before, self.array.storage.catalog.read_bytes())

    def test_validate_and_cinder_xml(self):
        for changes in (dict(id="0"), dict(name="DoradoPool"), dict(name="foo;bar"),
                        dict(capacity_gib=0), dict(id="../7"), dict(data_dir="relative")):
            config = multi(EXAMPLE)
            config["pools"][1].update(changes)
            with self.assertRaises(ValueError):
                validate(config)
        (self.root / "password").write_text("test")
        for proto in ("FC", "iSCSI"):
            output = self.root / (proto+".xml")
            write_xml(self.config, self.root, "127.0.0.1", proto, output)
            self.assertEqual("DoradoPool;Backup", ET.parse(output).findtext("LUN/StoragePool"))

    def test_example_default_directory_and_cross_filesystem_copy(self):
        config = json.loads((Path(__file__).resolve().parents[1] / "deploy/pools.example.json").read_text())
        validate(config)
        self.start(config)
        src = self.create("original", "7", 128)
        dest = self.create("copy", "0", 128)
        source = self.array.storage.path(self.array.db["files"][src["ID"]])
        self.assertEqual(self.root / "data" / "pool-7", source.parent)
        with source.open("r+b") as f:
            f.write(b"cross-pool")
        job = self.call("POST", "clonepair/relation", body=dict(sourceID=src["ID"], targetID=dest["ID"]))
        with patch("dorado.storage.fcntl.ioctl", side_effect=OSError(errno.EXDEV, "cross-device link")):
            self.call("PUT", "clonepair/synchronize", body=dict(ID=job["ID"], copyAction="0"))
        target = self.array.storage.path(self.array.db["files"][dest["ID"]])
        self.assertEqual(self.root / "data", target.parent)
        self.assertEqual(source.read_bytes(), target.read_bytes())
