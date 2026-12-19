"""Run in a Cinder source tree/venv with this package on PYTHONPATH."""
import json
import logging
import os
import tempfile
import threading
import uuid
from pathlib import Path
from xml.etree import ElementTree as ET

from oslo_config import cfg

from cinder import context, coordination, objects

objects.register_all()

from cinder.volume import configuration
from cinder.volume.drivers.huawei import huawei_driver

from dorado.__main__ import EXAMPLE, initialize, write_xml
from dorado.model import Array
from dorado.profiles import PROFILES
from dorado.server import Server
from dorado.storage import save
from dorado.monitor import Console
from test_monitor import UIClient
from test_pools import multi


def compare_pool(driver, array):
    state = array.observer.state()
    reported = driver.get_volume_stats(refresh=True)["pools"]
    by_name = {p["pool_name"]: p for p in reported}
    assert len(reported) == len(by_name) == len(state["pools"])
    for pool in state["pools"]:
        stats = by_name[pool["name"]]
        for key, value in pool["pool_stats"].items():
            if key == "provisioned_capacity_gb" and not hasattr(driver, "local_cli"):
                continue
            assert stats[key] == value, (pool["name"], key, stats[key], value)
    return state


def compare_paths(driver, array, vol, conn, protocol):
    state = compare_pool(driver, array)
    meta = json.loads(vol.provider_location)
    row = next(v for v in state["volumes"] if v["id"] == meta["huawei_lun_id"])
    assert row["wwn"] == meta["huawei_lun_wwn"]
    if "huawei_sn" in meta:
        assert state["device"] == meta["huawei_sn"]
    if row["uuid"]:
        assert row["uuid"] == vol.id
    params = conn["data"]
    if "volume_id" in params:
        assert params["volume_id"] == vol.id
    assert row["size"] == vol.size * 2**30
    assert row["pool_name"] == vol.host.split("#")[1]
    paths = row["paths"]
    assert len(paths) == 2 and all(p["protocol"] == protocol for p in paths)
    if protocol == "FC":
        assert conn["driver_volume_type"] == "fibre_channel"
        assert {p["target_lun"] for p in paths} == {params["target_lun"]}
        assert {p["target_wwn"] for p in paths} == set(params["target_wwn"])
        assert {(p["initiator"], p["target_wwn"]) for p in paths} == {
            (source, port) for source, ports in params["initiator_target_map"].items() for port in ports}
    else:
        assert conn["driver_volume_type"] == "iscsi"
        assert sorted((p["target_portal"], p["target_iqn"], p["target_lun"]) for p in paths) == sorted(
            zip(params["target_portals"], params["target_iqns"], params["target_luns"]))


def volume(pool="DoradoPool"):
    return objects.Volume(
        context=context.get_admin_context(), id=str(uuid.uuid4()), host="node@lab#" + pool,
        size=1, _name_id=None, provider_location=None, volume_type_id=None, volume_type=None,
        metadata={}, admin_metadata={}, group_id=None, group=None, multiattach=False,
        replication_driver_data=None, volume_attachment=objects.VolumeAttachmentList(objects=[]))


class TraceArray(Array):
    def write(self, method, kind, action, query, data):
        if method == "POST" and kind in ("clonepair", "luncopy"):
            self.copies.append(kind)
        return super().write(method, kind, action, query, data)


def test_driver(root, driver_class, protocol, profile, chap=False):
    scenario = protocol + ("-CHAP" if chap else "")
    directory = root / profile / scenario
    initialize(directory)
    config = dict(EXAMPLE, port=0, initial_profile=profile, iscsi_chap_required=chap)
    if os.environ.get("DORADO_TEST_MULTIPOOL") == "1":
        config = multi(config)
    array = TraceArray(directory / "data", config)
    array.copies = []
    with Server(array, directory) as server, Console(("127.0.0.1", 0), directory) as monitor:
        config["port"] = server.server_port
        save(directory / "config.json", config)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        monitor_worker = threading.Thread(target=monitor.serve_forever, daemon=True)
        monitor_worker.start()
        try:
            array.observer = UIClient(directory, monitor)
            array.observer.login()
            conf = configuration.Configuration(None)
            xml = directory / "huawei.xml"
            legacy = not hasattr(huawei_driver, "huawei_flow")
            write_xml(config, directory, "127.0.0.1", protocol, xml, epoxy=legacy, chap=chap)
            credentials = None
            if chap:
                initiator = ET.parse(xml).find("iSCSI/Initiator")
                credentials = initiator.get("CHAPinfo").split(";")
            conf.cinder_huawei_conf_file = str(xml)
            conf.retain_storage_mapping = False
            conf.reserved_percentage = 0
            conf.max_over_subscription_ratio = 1.0
            driver = driver_class(configuration=conf)
            driver.do_setup(None)
            driver.check_for_setup_error()
            state = array.observer.state()
            assert state["profile"] == profile
            system = array.execute("GET", "system")
            assert state["profiles"][profile]["version"] == system["PRODUCTVERSION"]
            assert state["product"] == system["PRODUCTNAME"] == "Dorado"
            # Older upstream drivers implicitly return None for pre-V6.
            assert bool((driver if legacy else driver.configuration).is_dorado_v6) == (profile == "v6")
            initial = compare_pool(driver, array)["pools"]
            assert len(initial) == len(config.get("pools", [None]))
            print(driver_class.__name__, driver.VERSION, [p["name"] for p in initial], "setup OK", flush=True)
            exercise(array, driver, protocol, config, credentials)
            assert array.copies == [PROFILES[profile]["copy"].lower()] * 2, array.copies
            assert not array.db["luncopy"] and not array.db["clonepair"]
            print("PROFILE", profile, scenario, driver.VERSION, array.copies, "OK", flush=True)
            if legacy:
                driver.client.logout()
            else:
                driver.local_cli._logout()
            assert not server.tokens
        finally:
            monitor.shutdown()
            monitor_worker.join()
            server.shutdown()
            worker.join()
            array.storage.lock.close()


def exercise(array, driver, protocol, config, credentials):
    src = volume()
    src.provider_location = driver.create_volume(src)["provider_location"]
    key = json.loads(src.provider_location)["huawei_lun_id"]
    marker = b"unique volume content"
    with array.storage.path(array.db["files"][key]).open("r+b") as f:
        f.write(marker)
    snap = objects.Snapshot(
        context=context.get_admin_context(), id=str(uuid.uuid4()), volume_id=src.id,
        volume_size=1, provider_location=None, metadata={})
    snap.volume = src
    snap.provider_location = driver.create_snapshot(snap)["provider_location"]
    state = compare_pool(driver, array)
    assert state["used"] == 2 * 2**30 and state["provisioned"] == 2**30
    clone = volume("Backup" if "pools" in config else "DoradoPool")
    clone.provider_location = driver.create_volume_from_snapshot(clone, snap)["provider_location"]
    clone_id = json.loads(clone.provider_location)["huawei_lun_id"]
    with array.storage.path(array.db["files"][clone_id]).open("rb") as f:
        assert f.read(len(marker)) == marker
    if hasattr(driver, "local_cli"):
        with array.storage.path(array.db["files"][key]).open("r+b") as f:
            f.write(b"changed")
        driver.revert_to_snapshot(None, src, snap)
        with array.storage.path(array.db["files"][key]).open("rb") as f:
            assert f.read(len(marker)) == marker
    driver.delete_snapshot(snap)
    assert not array.db["snapshot"]
    direct = volume()
    direct.provider_location = driver.create_cloned_volume(direct, src)["provider_location"]
    direct_id = json.loads(direct.provider_location)["huawei_lun_id"]
    with array.storage.path(array.db["files"][direct_id]).open("rb") as f:
        assert f.read(len(marker)) == marker
    driver.delete_volume(direct)
    driver.extend_volume(clone, 2)
    clone.size = 2
    pools = compare_pool(driver, array)["pools"]
    assert [p["used"] // 2**30 for p in pools] == ([1, 2] if "pools" in config else [3])
    print("create, snapshot, both clone paths and contents, delete snapshot, extend OK", flush=True)

    connector = dict(host="compute01", multipath=True)
    if protocol == "FC":
        connector["wwpns"] = [ini for group in config["fc"].values() for ini in group]
    else:
        connector["initiator"] = config["iqns"][0]
    slots = []
    for vol in (src, clone, src):
        conn = driver.initialize_connection(vol, connector)
        compare_paths(driver, array, vol, conn, protocol)
        params = conn["data"]
        if credentials:
            assert params["auth_method"] == "CHAP"
            assert [params["auth_username"], params["auth_password"]] == credentials
            ini = connector["initiator"]
            assert array.execute("GET", "iscsi_initiator/" + ini)["USECHAP"] == "true"
            assert list(array.storage.read_chap(ini, array.db["chap"][ini])) == credentials
            assert credentials[1] not in json.dumps(array.observer.state())
        else:
            assert "auth_password" not in params
        if protocol == "FC":
            assert set(params["target_wwn"]) == set(config["fc"])
            assert params["initiator_target_map"] == {
                ini: [target] for target, group in config["fc"].items() for ini in group}
            slots.append(params["target_lun"])
        else:
            assert set(params["target_portals"]) == {ip + ":3260" for ip in config["iscsi"]}
            assert len(set(params["target_iqns"])) == 2
            assert len(set(params["target_luns"])) == 1
            slots.append(params["target_luns"][0])
    assert slots[0] != slots[1] and slots[0] == slots[2]
    assert len(array.exports()) == 4
    driver.terminate_connection(src, connector)
    assert {item[2] for item in array.exports()} == {slots[1]}
    if credentials:
        assert array.execute("GET", "iscsi_initiator/" + ini)["USECHAP"] == "true"
    driver.terminate_connection(clone, connector)
    assert not array.db["chap"] and not list(array.storage.root.glob("*.chap"))
    assert not any(row["paths"] for row in compare_pool(driver, array)["volumes"])
    print("Monitor pool, WWN, provider ID and path comparison OK", flush=True)
    assert not array.exports()
    driver.delete_volume(clone)
    driver.delete_volume(src)
    assert not array.db["files"] and not array.db["mappingview"]
    assert not any(list(folder.glob("*.img")) for folder in array.storage.roots.values())
    print(protocol, "two paths, two LUNs, repeated attach, detach, cleanup OK", slots, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp:
        cfg.CONF.set_override("backend_url", "file://" + tmp + "/locks", group="coordination")
        cfg.CONF.set_override("lock_path", tmp + "/oslo", group="oslo_concurrency")
        coordination.COORDINATOR.start()
        try:
            for profile in PROFILES:
                test_driver(Path(tmp), huawei_driver.HuaweiFCDriver, "FC", profile)
                test_driver(Path(tmp), huawei_driver.HuaweiISCSIDriver, "iSCSI", profile)
                test_driver(Path(tmp), huawei_driver.HuaweiISCSIDriver, "iSCSI", profile, chap=True)
        finally:
            coordination.COORDINATOR.stop()
