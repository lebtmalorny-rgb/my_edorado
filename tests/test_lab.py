import concurrent.futures
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dorado.__main__ import EXAMPLE, validate
from dorado.model import Array, GIB
from dorado.storage import Fault
from dorado.target import wwpn


class ArrayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = dict(EXAMPLE, capacity_gib=1)
        self.open()

    def open(self):
        self.array = Array(self.root, self.config)
        self.addCleanup(self.array.storage.lock.close)

    def create(self, name, size=128):
        return self.array.execute("POST", "lun", body=dict(NAME=name, PARENTID="0", CAPACITY=size))

    def test_concurrent_duplicate_and_pool_exhaustion(self):
        def try_create(_):
            try:
                return self.create("duplicate", GIB)["ID"]
            except Fault as exc:
                return exc.code

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(try_create, range(16)))
        self.assertEqual(15, results.count(1077948993))
        with self.assertRaises(Fault):
            self.create("overflow")
        self.assertEqual("0", self.array.pool()["USERFREECAPACITY"])
        self.assertEqual(1, len(list(self.root.glob("*.img"))))

    def test_restart_rollback_and_identity(self):
        lun = self.create("../../unsafe")
        key = lun["ID"]
        with self.array.storage.path(self.array.db["files"][key]).open("r+b") as stream:
            stream.write(b"original")
        snap = self.array.execute("POST", "snapshot", body=dict(NAME="s", PARENTID=key))
        self.array.execute("POST", "snapshot/activate", body=dict(SNAPSHOTLIST=[snap["ID"]]))
        with self.assertRaises(Fault):
            self.array.execute("DELETE", "lun/" + key)
        with self.array.storage.path(self.array.db["files"][key]).open("r+b") as stream:
            stream.write(b"modified")
        self.array.storage.lock.close()
        self.open()
        self.array.execute("PUT", "snapshot/rollback", body=dict(ID=snap["ID"]))
        self.assertEqual(lun["WWN"], self.array.execute("GET", "lun/" + key)["WWN"])
        with self.array.storage.path(self.array.db["files"][key]).open("rb") as stream:
            self.assertEqual(b"original", stream.read(8))
        with self.assertRaises(Fault):
            self.array.execute("PUT", "lun/expand", body=dict(ID=key, CAPACITY=1))
        self.assertEqual(2, len(list(self.root.glob("*.img"))))

    def test_failure_before_commit(self):
        vol = self.create("keep")
        key = vol["ID"]
        previous = copy.deepcopy(self.array.db)
        with patch.object(self.array.storage, "commit", side_effect=OSError):
            with self.assertRaises(OSError):
                self.array.execute("PUT", "lun/expand", body=dict(ID=key, CAPACITY=1024))
        self.assertEqual(self.array.db, previous)
        self.assertEqual(json.loads(self.array.storage.catalog.read_text()), previous)
        self.assertEqual(1, len(list(self.root.glob("*.img"))))

    def test_fc_allowed_paths_and_initiator_ownership(self):
        name = next(iter(self.config["fc"].values()))[0]
        self.assertEqual(1, len(self.array.links(name)))
        self.assertEqual([], self.array.links("1000000000000000"))
        self.assertEqual("10:00:00:90:fa:01:00:01", wwpn(name))
        with self.assertRaises(Fault):
            self.array.execute("POST", "fc_initiator", body={"ID": "1000000000000000"})
        for host in ("first", "second"):
            key = self.array.execute("POST", "host", body={"NAME": host})["ID"]
            if host == "first":
                self.array.execute("PUT", "fc_initiator/" + name, body={"PARENTID": key})
            else:
                with self.assertRaises(Fault):
                    self.array.execute("PUT", "fc_initiator/" + name, body={"PARENTID": key})

    def test_legacy_array_uses_v6_even_if_config_requests_v3(self):
        lun = self.create("old")
        self.array.storage.lock.close()
        catalog = self.root / "array.json"
        original = json.loads(catalog.read_text())
        del original["dorado_profile"], original["luncopy"]
        catalog.write_text(json.dumps(original))
        self.config["initial_profile"] = "v3"
        self.open()
        self.assertEqual("v6", json.loads(catalog.read_text())["dorado_profile"])
        self.assertEqual(lun["WWN"], self.array.execute("GET", "lun/" + lun["ID"])["WWN"])
        self.assertEqual("V600R005C11", self.array.execute("GET", "system")["PRODUCTVERSION"])

    def test_copy_guards_and_group_block_switch(self):
        execute = self.array.execute
        group = execute("POST", "hostgroup", body={"NAME": "reserved"})
        with self.assertRaises(Fault):
            self.array.switch_profile("v6", "v3")
        execute("DELETE", "hostgroup/" + group["ID"])
        self.array.switch_profile("v6", "v3")
        src, dst = self.create("source")["ID"], self.create("dest")["ID"]
        with self.assertRaises(Fault):
            execute("POST", "clonepair/relation", body=dict(sourceID=src, targetID=dst))
        params = dict(NAME="job", SOURCELUN=f"INVALID;{src};INVALID;INVALID;INVALID",
                      TARGETLUN=f"INVALID;{dst};INVALID;INVALID;INVALID")
        for invalid in ("", "INVALID;2", params["SOURCELUN"]):
            with self.assertRaises(Fault):
                execute("POST", "LUNCOPY", body=dict(params, TARGETLUN=invalid))
        job = execute("POST", "LUNCOPY", body=params)
        for key in (src, dst):
            with self.assertRaises(Fault):
                execute("DELETE", "lun/" + key)
        for _ in range(2):
            result = execute("PUT", "LUNCOPY/start", body={"ID": job["ID"]})
            self.assertEqual("40", result["RUNNINGSTATUS"])
        execute("DELETE", "LUNCOPY/" + job["ID"])
        for key in (src, dst):
            execute("DELETE", "lun/" + key)
        self.array.switch_profile("v3", "v6")
        with self.assertRaises(Fault):
            execute("POST", "LUNCOPY", body=params)

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            validate(dict(self.config, initial_profile="unknown"))
        with self.assertRaises(ValueError):
            validate(dict(self.config, mode="lio", iqns=[]))
        with self.assertRaises(ValueError):
            validate(dict(self.config, fc={"../invalid": ["1"]}))


if __name__ == "__main__":
    unittest.main()
