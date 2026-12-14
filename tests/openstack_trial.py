"""Exercise a configured DoradoLab Cinder backend via the OpenStack CLI."""
import argparse
import json
import subprocess
import time
import uuid


def osc(*args):
    return subprocess.check_output(["openstack", *args], text=True, timeout=90).strip()


def info(kind, action, *args):
    return json.loads(osc("volume", *kind, action, *args, "-f", "json"))


def check(ident, snapshot=False, size=1):
    kind = ["snapshot"] if snapshot else []
    for _ in range(60):
        result = info(kind, "show", ident)
        status = result["status"]
        if status == "available" and int(result["size"]) == size:
            print(ident, status, size, "GiB", flush=True)
            return
        if status.startswith("error"):
            raise RuntimeError(f"{ident} {status}")
        time.sleep(2)
    raise TimeoutError(ident)


def remove(kind, ident):
    osc("volume", *kind, "delete", ident)
    for _ in range(60):
        remaining = json.loads(osc("volume", *kind, "list", "-f", "json",
                                   "-c", "ID", "-c", "Status"))
        item = next((row for row in remaining if row["ID"] == ident), None)
        if item is None:
            print("deleted", ident, flush=True)
            return
        if item["Status"].lower().startswith("error"):
            raise RuntimeError(item["Status"])
        time.sleep(2)
    raise TimeoutError("delete " + ident)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--type", required=True, help="type with volume_backend_name=DoradoLab")
    parser.add_argument("--keep", action="store_true", help="leave created volumes and snapshot")
    args = parser.parse_args()
    props = info(["type"], "show", args.type, "-c", "properties")["properties"]
    if not isinstance(props, dict) or props.get("volume_backend_name") != "DoradoLab":
        raise SystemExit("Cannot confirm volume_backend_name=DoradoLab")
    prefix = "dorado-check-" + uuid.uuid4().hex[:10]
    created = []

    def create(name, *options, snapshot=False):
        kind = ["snapshot"] if snapshot else []
        flags = [] if snapshot else ["--size", "1", "--type", args.type]
        obj = info(kind, "create", *flags, *options, prefix + name, "-c", "id")
        ident = str(uuid.UUID(obj["id"]))
        created.append((kind, ident))
        print(prefix + name, ident, flush=True)
        check(ident, snapshot)
        return ident

    try:
        source = create("-source")
        snap = create("-snapshot", "--volume", source, snapshot=True)
        create("-from-snapshot", "--snapshot", snap)
        clone = create("-clone", "--source", source)
        osc("volume", "set", "--size", "2", clone)
        check(clone, size=2)
    finally:
        if not args.keep:
            failures = []
            for kind, ident in reversed(created):
                try:
                    remove(kind, ident)
                except Exception as exc:
                    print("Check manually", ident, str(exc), flush=True)
                    failures.append(ident)
            if failures:
                raise SystemExit("Cleanup incomplete: " + " ".join(failures))


if __name__ == "__main__":
    main()
