"""Read-only LIO, FC transport and backing-device performance counters."""
import os
from pathlib import Path
import re

from .target import wwpn

FC_ERRORS = ("invalid_crc_count", "link_failure_count", "loss_of_signal_count",
             "loss_of_sync_count", "invalid_tx_word_count", "error_frames", "dumped_frames")
RATES = ("read_mib_s", "write_mib_s", "scsi_ops_s", "mib_s")


def counter(path):
    try:
        value = int(path.read_text().strip(), 0)
        # FC transport reports unsupported u64 attributes as all ones.
        if 0 <= value < 2**64 - 1:
            return value
    except (OSError, ValueError):
        pass
    return None


def delta(new, old):
    if new is not None and old is not None and new >= old:
        return new - old
    return None


def missing(status):
    return dict.fromkeys(RATES) | dict(status=status)


def aggregate(rows):
    if not rows:
        return missing("unmapped")
    for status in ("unavailable", "reset", "warming"):
        if any(row["status"] == status for row in rows):
            return missing(status)
    return dict(status="ok", **{k: sum(row[k] for row in rows) for k in RATES})


class Performance:
    def __init__(self, sys=Path("/sys")):
        self.sys = sys
        self.previous = {}
        self.device = self.last = None

    def changes(self, key, values):
        old = self.previous.get(key)
        self.current[key] = values
        if old is None:
            return None
        return [delta(v, before) for v, before in zip(values, old)]

    def scsi(self, path, key, commands):
        values = [counter(path / field) for field in ("read_mbytes", "write_mbytes", commands)]
        if None in values:
            return missing("unavailable")
        change = self.changes(key, values)
        if change is None:
            return missing("warming")
        if None in change:
            return missing("reset")
        read, write, ops = change
        return dict(status="ok", read_mib_s=read / self.elapsed, write_mib_s=write / self.elapsed,
                    scsi_ops_s=ops / self.elapsed, mib_s=(read + write) / self.elapsed)

    def hba(self, address, host):
        # On ISP2532 the driver's word counters can be initiator-side accounting.
        # Use LIO for target bytes and FC transport only for frames and errors.
        path = self.sys / "class/fc_host" / host / "statistics"
        fields = ("tx_frames", "rx_frames") + FC_ERRORS
        values = [counter(path / field) for field in fields]
        diffs = self.changes((address, host), values) or [None] * len(fields)
        tx, rx = (v / self.elapsed if v is not None else None for v in diffs[:2])
        errors = {name: dict(total=v, delta=d) for name, v, d in zip(FC_ERRORS, values[2:], diffs[2:])}
        return dict(tx_fps=tx, rx_fps=rx, errors=errors)

    def disk(self, folder):
        try:
            dev = folder.stat().st_dev
            path = self.sys / "dev/block" / f"{os.major(dev)}:{os.minor(dev)}"
            name = path.resolve(strict=True).name
            values = [int(v) for v in (path / "stat").read_text().split()[:11]]
            if len(values) != 11 or any(v < 0 or v >= 2**64 for v in values):
                return dict(status="unavailable")
        except (OSError, RuntimeError, ValueError):
            return dict(status="unavailable")

        # Field 9 is an instantaneous gauge, not a cumulative counter.
        row = dict(name=name, in_flight=values[8])
        change = self.changes(("disk", dev, name), [values[i] for i in (0, 2, 3, 4, 6, 7, 9, 10)])
        if change is None or None in change:
            return dict(row, status="warming" if change is None else "reset")
        reads, rsect, rms, writes, wsect, wms, busy, weighted = change
        ops, sectors, dt = reads + writes, rsect + wsect, self.elapsed
        return dict(row, status="ok", read_iops=reads / dt, write_iops=writes / dt, iops=ops / dt,
                    read_mib_s=rsect / 2048 / dt, write_mib_s=wsect / 2048 / dt,
                    mib_s=sectors / 2048 / dt, io_kib=sectors / 2 / ops if ops else None,
                    read_await_ms=rms / reads if reads else None,
                    write_await_ms=wms / writes if writes else None,
                    await_ms=(rms + wms) / ops if ops else None,
                    util_pct=min(100, busy / (10 * dt)), queue_depth=weighted / (1000 * dt))

    def sample(self, state, folder, now, folders=None):
        device = state["device"]
        self.elapsed = now - self.last if self.last is not None else 0
        if self.device != device or not 0 < self.elapsed <= 15:
            self.previous = {}
        self.device, self.last = device, now
        self.current = {}
        folders = folders or {p["id"]: folder for p in state.get("pools", [])} or {"0": folder}
        if state["mode"] == "sim":
            self.previous = {}
            result = dict(array=missing("sim"), disk=dict(status="sim"))
            for key in folders:
                result["pool:" + key] = missing("sim")
                result["disk:" + key] = dict(status="sim")
            return result

        root = self.sys / "kernel/config/target"
        core = root / "core" / f"fileio_{10000 + int(device[:6], 16)}"
        result, devices = {}, {}
        for key, path in folders.items():
            try:
                device_id = path.stat().st_dev
                if device_id not in devices:
                    devices[device_id] = self.disk(path)
                result["disk:" + key] = devices[device_id]
            except OSError:
                result["disk:" + key] = dict(status="unavailable")
        result["disk"] = result["disk:0"]  # legacy endpoint for the original data directory
        fc = {p["address"]: [] for p in state["ports"] if p["protocol"] == "FC"}
        active = []
        for vol in state["volumes"]:
            wwn = vol["wwn"]
            key = "lun:" + wwn
            if not vol["paths"]:
                result[key] = missing("unmapped")
                continue
            # Every multipathed LU has exactly one backing FILEIO object.
            valid = re.fullmatch("[0-9a-f]{32}", wwn) and type(vol["slot"]) is int and 1 <= vol["slot"] <= 255
            if valid:
                path = core / ("dl_" + wwn) / "statistics/scsi_lu"
                row = self.scsi(path, key, "num_cmds")
            else:
                row = missing("unavailable")
            result[key] = row
            active.append(row)
            row["fc"] = {}
            # A target LUN is shared by all its initiator ACLs.
            targets = {p["target_wwn"] for p in vol["paths"] if p["protocol"] == "FC"}
            for port in targets & fc.keys():
                if valid:
                    path = root / "qla2xxx" / wwpn(port) / "tpgt_1/lun" / f"lun_{vol['slot']}"
                    stats = self.scsi(path / "statistics/scsi_tgt_port", (port, wwn, vol["slot"]), "in_cmds")
                else:
                    stats = missing("unavailable")
                row["fc"][port] = stats
                fc[port].append(stats)
        result["array"] = aggregate(active)
        for pool in folders:
            rows = [result["lun:" + v["wwn"]] for v in state["volumes"]
                    if v.get("pool_id", "0") == pool and v["paths"]]
            group = aggregate(rows)
            group["fc"] = {port: aggregate([r["fc"][port] for r in rows if port in r.get("fc", {})])
                           for port in fc}
            result["pool:" + pool] = group
        if fc:
            result["fc"] = aggregate([row for rows in fc.values() for row in rows])
            result["fc"]["ports"] = {port: aggregate(rows) for port, rows in fc.items()}
        for port in fc:
            stats = result["fc"]["ports"][port].copy()
            host = state["network"]["fc"].get(port, {}).get("host")
            if host and re.fullmatch(r"host[0-9]+", host):
                stats.update(self.hba(port, host))
            result["fc:" + port] = stats
        self.previous = self.current
        return result
