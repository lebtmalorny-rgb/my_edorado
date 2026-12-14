"""No system changes. Run the same planner against an isolated fake device inventory."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dorado import monitor
from dorado.__main__ import EXAMPLE


class NetworkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.eth = dict(name="ens1", kind="ether", uuid="01234567-89ab-cdef-0123-456789abcdef",
                        addresses=["192.0.2.11/24"], master=None, mac="12:34:56:78:90:ff")
        self.host = [self.eth, dict(self.eth, name="ens2", uuid=None, addresses=[])]
        self.spec = dict(kind="edit", device="ens1", uuid=self.eth["uuid"], role="iscsi",
                         address="198.51.100.23/24", gateway="", mtu=1500, route="")

    def network(self):
        self.assertTrue(hasattr(monitor, "network"), "No Linux network inventory")
        return monitor.network

    def test_link_addresses_roles_and_vlan(self):
        net = self.network()
        (self.root / "ens1").mkdir()
        (self.root / "ens1/speed").write_text("10000\n")
        records = [dict(ifname="lo"), dict(ifname="ens1", link_type="ether", mtu=1500,
                   flags=["UP", "LOWER_UP"], operstate="UP", address=self.eth["mac"],
                   addr_info=[dict(local="192.0.2.11", prefixlen=24, dynamic=True)]),
                   dict(ifname="vlan12", link="ens1", link_type="ether", flags=[],
                   linkinfo=dict(info_kind="vlan", info_data=dict(id=12)))]
        links = net.links(records, {}, dict(EXAMPLE, mode="lio"), self.root)
        self.assertEqual(["ens1", "vlan12"], [x["name"] for x in links])
        self.assertEqual(10000, links[0]["speed"])
        self.assertTrue(links[0]["dynamic"])
        self.assertEqual(["iSCSI"], links[0]["roles"])
        self.assertEqual(12, links[1]["vlan"])
        self.assertEqual([], net.links(records, {}, EXAMPLE, self.root)[0]["roles"])

    def test_sessions_require_lio_login(self):
        net = self.network()
        info = self.root / "iqn.2026-01.test:node" / "info"
        info.parent.mkdir()
        info.write_text("No active iSCSI Session for Initiator Endpoint: test")
        self.assertEqual([], net.sessions(self.root))
        info.write_text("Session State: TARG_SESS_STATE_LOGGED_IN\nPrivate: not-for-ui\n")
        self.assertEqual([info.parent.name], net.sessions(self.root))
        self.assertIsNone(net.sessions(self.root / "missing"))

    def test_safe_commands_and_guards(self):
        plan = self.network().plan
        steps = plan(self.spec, self.host, EXAMPLE)
        dhcp = dict(self.spec, role="management", address="")
        self.assertIn("auto", plan(dhcp, self.host, EXAMPLE)[0])
        for gw in ("198.51.100.0", "198.51.100.255"):
            with self.assertRaises(ValueError):
                plan(dict(self.spec, role="management", gateway=gw), self.host, EXAMPLE)
        self.assertIn("ipv4.never-default", steps[0])
        self.assertIn("yes", steps[0])
        self.assertIn(self.eth["uuid"], steps[-1])
        for bad in [dict(gateway="198.51.100.1"), dict(address=""), dict(address="127.0.0.1/24"),
                    dict(mtu=True), dict(device="ens1;id"), dict(uuid="bad"), dict(kind="exec"),
                    dict(route="default"), dict(extra="secret"), dict(address="198.51.100.255/24")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(dict(self.spec, **bad), self.host, EXAMPLE)
        for cfg in [dict(EXAMPLE, mode="lio"), dict(EXAMPLE, listen="192.0.2.11")]:
            with self.assertRaises(ValueError):
                plan(self.spec, self.host, cfg)
        vlan = dict(self.spec, kind="vlan", vlan=120)
        self.assertIn("vlan", plan(vlan, self.host, EXAMPLE)[0])
        bond = dict(self.spec, kind="bond", second="ens2", name="bond3")
        self.assertIn("bond", plan(bond, self.host, EXAMPLE)[0])
        for invalid in [dict(vlan, vlan=4095), dict(bond, second="ens1"),
                        dict(bond, name="bond3/../../etc")]:
            with self.assertRaises(ValueError):
                plan(invalid, self.host, EXAMPLE)

    def test_checkpoint_commit_conflict_and_rollback_on_error(self):
        net = self.network()
        operations = []

        def fake_bus(action, *args):
            operations.append(action)
            return 'o "/org/freedesktop/NetworkManager/Checkpoint/77"'

        with patch.object(net, "bus", side_effect=fake_bus), patch.object(net, "run") as run:
            net.apply(self.root, self.spec, self.host, EXAMPLE)
            pending = net.pending(self.root)
            self.assertNotIn("password", pending)
            with self.assertRaises(ValueError):
                net.finish(self.root, "confirm", "stale")
            with self.assertRaises(ValueError):
                net.apply(self.root, self.spec, self.host, EXAMPLE)
            net.finish(self.root, "confirm", pending["id"])
            self.assertIsNone(net.pending(self.root))
            self.assertEqual(["CheckpointCreate", "CheckpointDestroy"], operations)
            run.side_effect = OSError("simulated failure")
            with self.assertRaises(OSError):
                net.apply(self.root, self.spec, self.host, EXAMPLE)
            self.assertEqual("CheckpointRollback", operations[-1])
            self.assertIsNone(net.pending(self.root))
