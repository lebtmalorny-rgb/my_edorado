"""No system changes. Run the same planner against an isolated fake device inventory."""
import json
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

    def test_multi_address_profiles_cannot_be_replaced_or_enslaved(self):
        plan = self.network().plan
        self.eth["addresses"].append("192.0.2.22/24")
        for dynamic in (True, False):
            self.eth["dynamic"] = dynamic
            with self.subTest(dynamic=dynamic), self.assertRaises(ValueError):
                plan(self.spec, self.host, EXAMPLE)
        with self.assertRaises(ValueError):
            plan(dict(self.spec, kind="bond", name="bond0", device="ens2",
                      uuid=None, second="ens1"), self.host, EXAMPLE)
        # Adding a child does not replace its parent's addresses.
        self.assertIn("vlan120", plan(dict(self.spec, kind="vlan", vlan=120), self.host, EXAMPLE)[0])

    def test_mtu_change_preserves_addressing_and_routes(self):
        change = dict(kind="mtu", device="ens1", uuid=self.eth["uuid"], mtu=9000)
        try:
            commands = self.network().plan(change, self.host, EXAMPLE)
        except ValueError:
            self.fail("Cannot set MTU without replacing the IPv4 profile")
        self.assertEqual(["modify", "uuid", self.eth["uuid"], "802-3-ethernet.mtu", "9000"], commands[0])
        self.assertEqual(["up", "uuid", self.eth["uuid"], "ifname", "ens1"], commands[1])
        for bad in [dict(mtu=92000), dict(uuid=None), dict(address="")]:
            with self.assertRaises(ValueError):
                self.network().plan(dict(change, **bad), self.host, EXAMPLE)

    def test_saved_second_ipv4_blocks_edit_even_if_only_one_address_is_live(self):
        net = self.network()
        record = dict(ifname="ens1", link_type="ether", mtu=1500, flags=["UP"],
                      addr_info=[dict(local="192.0.2.11", prefixlen=24)])
        with patch.object(net, "enabled", return_value=True), patch.object(net, "run", side_effect=[
                json.dumps([record]), "[]", self.eth["uuid"] + ":ens1",
                "manual\n192.0.2.11/24,192.0.2.12/24\n\n\nno\nno\nyes\n1500"]):
            links = net.inventory(EXAMPLE, self.root)["links"]
        with self.assertRaises(ValueError):
            net.plan(self.spec, links, EXAMPLE)

    def test_saved_profile_simple_unreadable_and_mixed(self):
        net = self.network()
        for method, saved, blocked in [
            ("manual", "192.0.2.11/24", False),
            ("auto", "", False),
            ("auto", "192.0.2.12/24", True),
            ("manual", "192.0.2.12/24", True),
            ("manual", "", True),
            ("shared", "", True),
        ]:
            link = dict(self.eth, dynamic=method == "auto")
            output = "\n".join([method, saved, "", "", "no", "no", "yes", "1500"])
            with self.subTest(method=method, saved=saved), patch.object(net, "run", return_value=output):
                net.saved_profile(link)
                self.assertEqual(blocked, "profile_issue" in link)
                self.assertTrue(link["profile_version"])
        with patch.object(net, "run", side_effect=OSError):
            net.saved_profile(self.eth)
        self.assertEqual("unreadable", self.eth["profile_issue"])
        with self.assertRaises(ValueError):
            net.plan(self.spec, self.host, EXAMPLE)

    def test_pending_names_the_new_device_and_its_members(self):
        net = self.network()
        with patch.object(net, "bus", return_value='o "/org/freedesktop/NetworkManager/Checkpoint/1"'), \
                patch.object(net, "run", return_value=""):
            for spec, target, members in [
                (dict(self.spec, kind="vlan", vlan=120), "vlan120", ["ens1"]),
                (dict(self.spec, kind="bond", second="ens2", name="bond0"), "bond0", ["ens1", "ens2"])
            ]:
                net.apply(self.root, spec, self.host, EXAMPLE)
                item = net.pending(self.root)
                self.assertEqual(target, item["device"])
                self.assertEqual(members, item["members"])
                self.assertEqual("198.51.100.23/24", item["address"])
                net.finish(self.root, "rollback", item["id"])

    def test_pending_retains_routing_without_credentials(self):
        net = self.network()
        spec = dict(self.spec, role="management", gateway="198.51.100.1",
                    route="203.0.113.0/24 198.51.100.2")
        with patch.object(net, "bus", return_value='o "/org/freedesktop/NetworkManager/Checkpoint/1"'), \
                patch.object(net, "run", return_value=""):
            net.apply(self.root, spec, self.host, EXAMPLE)
            pending = net.pending(self.root)
            for field in ("role", "gateway", "route"):
                self.assertEqual(spec[field], pending.get(field))
            self.assertNotIn("password", pending)
            net.finish(self.root, "rollback", pending["id"])
            net.apply(self.root, dict(kind="mtu", device="ens1", uuid=self.eth["uuid"], mtu=9000),
                      self.host, EXAMPLE)
            self.assertNotIn("role", net.pending(self.root))

    def test_network_field_errors_and_short_prefixes(self):
        net = self.network()
        for prefix in ("/2", "/24", "/31", "/32"):
            address = "192.168.100.101" + prefix
            self.assertIn(address, net.plan(dict(self.spec, address=address), self.host, EXAMPLE)[0])
        for field, value in [("address", "192.0.2.0/24"), ("address", "192.0.2.255/24"),
                             ("address", "192.0.2.1/33"), ("gateway", "203.0.113.1"),
                             ("gateway", "198.51.100.23"), ("route", "192.0.2.1/24 198.51.100.1"),
                             ("route", "192.0.2.0/24 203.0.113.1"), ("mtu", 9217)]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError) as error:
                net.plan(dict(self.spec, role="management", **{field: value}), self.host, EXAMPLE)
            self.assertEqual(field, getattr(error.exception, "field", None))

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
