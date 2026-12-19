"""Pool configuration and ownership shared by REST and the observer."""
from pathlib import Path
import re


def definitions(config):
    entries = config.get("pools")
    if "pools" not in config:
        entries = [dict(id="0", name=config.get("pool"), capacity_gib=config.get("capacity_gib"))]
    elif "pool" in config or "capacity_gib" in config:
        raise ValueError("Use either pools or the legacy pool and capacity_gib fields")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Expected a nonempty list of pools")
    result, names = {}, set()
    for row in entries:
        if not isinstance(row, dict) or set(row) - {"id", "name", "capacity_gib", "data_dir"}:
            raise ValueError("Invalid pool definition")
        key, name, capacity = row.get("id"), row.get("name"), row.get("capacity_gib")
        if not isinstance(key, str) or not re.fullmatch(r"0|[1-9][0-9]{0,8}", key) or key in result:
            raise ValueError("Use unique numeric string IDs for pools")
        if (not isinstance(name, str) or not name or name.strip() != name or not name.isprintable()
                or any(c in name for c in ";#@") or name.casefold() in names):
            raise ValueError("Use distinct pool names without Cinder delimiters")
        if type(capacity) is not int or capacity < 1:
            raise ValueError("Pool capacity_gib must be a positive integer")
        if "data_dir" in row and (key == "0" or not isinstance(row["data_dir"], str)
                                  or not Path(row["data_dir"]).is_absolute()):
            raise ValueError("Use top-level data_dir for pool 0 and absolute paths for extra pools")
        names.add(name.casefold())
        result[key] = row
    if "0" not in result:
        raise ValueError("Pool 0 is required")
    return dict(sorted(result.items(), key=lambda pair: int(pair[0])))


def directories(pools, root, create=False):
    result = {}
    for key, row in pools.items():
        path = root
        if key != "0":
            path = Path(row["data_dir"]) if "data_dir" in row else root / ("pool-" + key)
            if create and "data_dir" not in row:
                path.mkdir(mode=0o700, exist_ok=True)
        if not path.is_dir() or path.is_symlink() or path.resolve() in result.values():
            raise ValueError(f"Pool {key} needs a distinct existing data directory")
        result[key] = path.resolve()
    return result


def owner(data, key):
    # PARENTID means source LUN for a snapshot, but pool for a LUN.
    if key in data["snapshot"]:
        key = data["snapshot"][key]["PARENTID"]
    return data["lun"][key]["PARENTID"]
