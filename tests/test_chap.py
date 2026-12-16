import json
import secrets
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from dorado.__main__ import EXAMPLE, validate, write_xml
from dorado.model import Array
from dorado.storage import Fault
from dorado.target import Target


class ChapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.iqn, self.other = EXAMPLE["iqns"][0], "iqn.2026-01.local.lab:compute02"
        self.config = dict(EXAMPLE, fc={}, iqns=[self.iqn, self.other])
        self.auth = dict(USECHAP="true", CHAPNAME="storage-user", CHAPPASSWORD=secrets.token_hex(8))
        self.path = "iscsi_initiator/" + self.iqn
        self.open()

    def open(self):
        self.array = Array(self.root, self.config)
        self.addCleanup(self.array.storage.lock.close)
        self.execute = self.array.execute

    def test_generate_xml_per_iqn_for_pvs_and_epoxy(self):
        management = secrets.token_hex(16)
        (self.root / "password").write_text(management)
        for epoxy in (False, True):
            path = self.root / f"{epoxy}.xml"
            write_xml(self.config, self.root, "localhost", "iSCSI", path, epoxy, chap=True)
            self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
            xml = ET.parse(path)
            self.assertEqual(management, xml.findtext("Storage/UserPassword"))
            initiators = xml.findall("iSCSI/Initiator")
            self.assertEqual(self.config["iqns"], [node.get("Name") for node in initiators])
            passwords = set()
            for node in initiators:
                self.assertEqual("Dorado-iSCSI" if epoxy else None, node.get("TargetPortGroup"))
                user, password = node.get("CHAPinfo").split(";")
                self.assertTrue(user)
                self.assertEqual(16, len(password))
                self.assertNotEqual(management, password)
                passwords.add(password)
            self.assertEqual(2, len(passwords))
            with self.assertRaises(FileExistsError):
                write_xml(self.config, self.root, "localhost", "iSCSI", path, epoxy, chap=True)

    def test_no_accidental_chap_or_empty_allowlist(self):
        (self.root / "password").write_text(secrets.token_hex(16))
        path = self.root / "plain.xml"
        write_xml(EXAMPLE, self.root, "localhost", "iSCSI", path)
        self.assertNotIn("CHAPinfo", path.read_text())
        for cfg, proto in [(EXAMPLE, "FC"), (dict(EXAMPLE, iqns=[]), "iSCSI"),
                           (dict(EXAMPLE, iqns=[self.iqn, self.iqn]), "iSCSI")]:
            with self.assertRaises(ValueError):
                write_xml(cfg, self.root, "localhost", proto, self.root / "bad.xml", chap=True)
        with self.assertRaises(ValueError):
            validate(dict(EXAMPLE, iscsi_chap_required="false"))

    def test_pvs_separate_put_restart_and_disable(self):
        ini = self.execute("POST", "iscsi_initiator", body={"ID": self.iqn})
        self.assertEqual("false", ini["USECHAP"])
        host = self.execute("POST", "host", body={"NAME": "host1"})["ID"]
        self.execute("PUT", self.path, body={"PARENTID": host})
        enabled = self.execute("PUT", self.path, body=self.auth)
        self.assertEqual("true", enabled["USECHAP"])
        self.execute("POST", "iscsi_initiator", body={"ID": self.iqn})
        self.execute("PUT", self.path, body={"PARENTID": host, "MULTIPATHTYPE": "0"})
        self.array.storage.lock.close()
        self.open()
        self.assertEqual(enabled, self.execute("GET", self.path))
        self.assertEqual(2, self.array.db["version"])  # pre-CHAP builds must refuse this catalog
        for visible in (enabled, self.execute("GET", "iscsi_initiator"), self.array.db):
            for field in ("CHAPNAME", "CHAPPASSWORD"):
                self.assertNotIn(field, json.dumps(visible))
                self.assertNotIn(self.auth[field], json.dumps(visible))
        files = list(self.root.glob("*.chap"))
        self.assertEqual(1, len(files))
        self.assertEqual(0o600, stat.S_IMODE(files[0].stat().st_mode))
        self.execute("PUT", self.path, body={"USECHAP": "false", "MULTIPATHTYPE": "0"})
        self.assertFalse(files[0].exists())
        self.assertEqual("false", self.execute("GET", self.path)["USECHAP"])
        self.assertEqual(1, self.array.db["version"])

    def test_mandatory_chap_rejects_plain_xml_and_older_backends(self):
        self.array.storage.lock.close()
        self.config["iscsi_chap_required"] = True
        self.open()
        self.assertEqual(2, json.loads(self.array.storage.catalog.read_text())["version"])
        with self.assertRaises(ValueError):
            write_xml(self.config, self.root, "localhost", "iSCSI", self.root / "plain.xml")
        self.array.storage.lock.close()
        self.config["iscsi_chap_required"] = False
        self.open()
        self.assertEqual(1, self.array.db["version"])

    def test_unreadable_secrets_fail_closed(self):
        self.execute("PUT", self.path, body=self.auth)
        storage = self.array.storage
        generation = self.array.db["chap"][self.iqn]
        path = storage.chap_path(generation)
        with self.assertRaises(Fault):
            storage.read_chap(self.other, generation)
        path.chmod(0o644)
        with self.assertRaises(Fault):
            storage.read_chap(self.iqn, generation)
        path.unlink()
        with self.assertRaises(Fault):
            storage.read_chap(self.iqn, generation)
        self.assertEqual("true", self.execute("GET", self.path)["USECHAP"])

    def test_invalid_chap_never_saved(self):
        invalid = [{"USECHAP": "true"}, {"CHAPPASSWORD": "value"}, {"USECHAP": "yes"},
                   dict(self.auth, USECHAP="false"), dict(self.auth, CHAPNAME="NULLuser"),
                   dict(self.auth, CHAPNAME="u\nx"), dict(self.auth, CHAPPASSWORD="too-short"),
                   dict(self.auth, CHAPPASSWORD="NULLsecret12345"), dict(self.auth, ID=self.other)]
        for data in invalid:
            with self.assertRaises(Fault):
                self.execute("PUT", self.path, body=data)
        self.assertFalse(self.execute("GET", "iscsi_initiator"))
        self.assertFalse(list(self.root.glob("*.chap")))

    def test_epoxy_combined_put_and_transactional_rotation(self):
        host = self.execute("POST", "host", body={"NAME": "host1"})["ID"]
        data = dict(self.auth, ID=self.iqn, PARENTID=host, PARENTTYPE="21")
        self.execute("PUT", self.path, body=data)
        original, = self.root.glob("*.chap")
        self.execute("PUT", self.path, body=data)
        updated = dict(data, CHAPPASSWORD=secrets.token_hex(8))
        with patch.object(self.array.storage, "commit", side_effect=OSError):
            with self.assertRaises(OSError):
                self.execute("PUT", self.path, body=updated)
        self.assertEqual([original], list(self.root.glob("*.chap")))
        self.assertIn(self.auth["CHAPPASSWORD"], original.read_text())
        self.execute("PUT", self.path, body=updated)
        self.assertFalse(original.exists())
        self.execute("PUT", "iscsi_initiator", body={"ID": self.iqn, "USECHAP": "false"})
        self.assertFalse(list(self.root.glob("*.chap")))

    def test_mapped_chap_cannot_be_downgraded_or_rotated(self):
        host = self.execute("POST", "host", body={"NAME": "host1"})["ID"]
        self.execute("PUT", self.path, body=dict(self.auth, PARENTID=host))
        lun = self.execute("POST", "lun", body=dict(NAME="vol", PARENTID="0", CAPACITY=128))["ID"]
        view = self.execute("POST", "mappingview", body={"NAME": "map"})["ID"]
        for group, type_id, member, objtype in (("hostgroup", "14", host, "21"),
                                                 ("lungroup", "256", lun, "11")):
            key = self.execute("POST", group, body={"NAME": group})["ID"]
            member_data = dict(ID=key, ASSOCIATEOBJID=member, ASSOCIATEOBJTYPE=objtype)
            self.execute("POST", group + "/associate", body=member_data)
            self.execute("PUT", "mappingview/create_associate",
                         body=dict(ID=view, ASSOCIATEOBJID=key, ASSOCIATEOBJTYPE=type_id))
        self.assertEqual(2, len(self.array.exports()))
        self.execute("PUT", self.path, body=self.auth)
        for updated in ({"USECHAP": "false"}, dict(self.auth, CHAPNAME="new-user")):
            with self.assertRaises(Fault):
                self.execute("PUT", self.path, body=updated)
        self.assertEqual("true", self.execute("GET", self.path)["USECHAP"])
        self.execute("DELETE", "lungroup/associate", query=member_data)
        self.execute("PUT", self.path, body={"USECHAP": "false"})
        self.config["iscsi_chap_required"] = True
        with self.assertRaises(Fault):
            self.execute("POST", "lungroup/associate", body=member_data)
        self.assertFalse(self.array.exports())
        self.execute("PUT", self.path, body=self.auth)
        self.execute("POST", "lungroup/associate", body=member_data)
        self.assertEqual(2, len(self.array.exports()))


class PortalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tpg = Path(tmp.name) / "tpgt_1"
        (self.tpg / "attrib").mkdir(parents=True)
        (self.tpg / "acls").mkdir()
        self.mode = self.tpg / "attrib/authentication"
        self.mode.write_text("0")
        self.iqn = EXAMPLE["iqns"][0]
        self.acl = self.tpg / "acls" / self.iqn
        self.secret = secrets.token_hex(8)
        self.chap = {self.iqn: ("compute", self.secret)}
        self.target = Target(EXAMPLE)

    def test_portal_auth_and_acl_verified_before_mapping(self):
        # The kernel creates auth/ as part of ACL creation.
        mkdir = Path.mkdir

        def configfs(path, *args, **kwargs):
            mkdir(path, *args, **kwargs)
            if path == self.acl:
                self.assertEqual("1", self.mode.read_text())
                mkdir(path / "auth")

        with patch.object(Path, "mkdir", configfs):
            self.target.iscsi_access(self.tpg, self.chap)
        self.assertEqual("compute", (self.acl / "auth/userid").read_text())
        self.assertEqual(self.secret, (self.acl / "auth/password").read_text())
        self.target.iscsi_access(self.tpg, self.chap)
        (self.acl / "auth/password").write_text("changed")
        with self.assertRaises(Fault):
            self.target.iscsi_access(self.tpg, self.chap)
        with self.assertRaises(Fault):
            self.target.iscsi_access(self.tpg, {self.iqn: None})
        self.assertEqual("1", self.mode.read_text())

    def test_mixed_or_unconfigured_portal_is_rejected(self):
        with self.assertRaises(Fault):
            self.target.iscsi_access(self.tpg, dict(self.chap, **{"iqn.other": None}))
        self.assertFalse(self.acl.exists())
        self.assertEqual("0", self.mode.read_text())
        (self.tpg / "acls/iqn.other").mkdir()
        with self.assertRaises(Fault):
            self.target.iscsi_access(self.tpg, self.chap)
