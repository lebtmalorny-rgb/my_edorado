"""Bounded change history stored atomically with successful catalog writes."""
import time


def bindings(state):
    for view in state["views"].values():
        for host in state["members"].get(view.get("hostgroup"), []):
            for volume in state["members"].get(view.get("lungroup"), []):
                yield host, volume


def changes(old, new):
    if old.get("dorado_profile") != new.get("dorado_profile"):
        yield dict(kind="profile", action="switch", id=new["dorado_profile"],
                   name=old["dorado_profile"].upper() + " → " + new["dorado_profile"].upper())
    for kind in ("lun", "snapshot", "host"):
        before, after = old[kind], new[kind]
        for ident in sorted(before.keys() | after.keys()):
            a, b = before.get(ident), after.get(ident)
            if not a:
                action = "create"
            elif not b:
                action = "delete"
            elif a.get("CAPACITY") != b.get("CAPACITY"):
                action = "resize"
            elif a.get("NAME") != b.get("NAME"):
                action = "rename"
            elif a.get("RUNNINGSTATUS") != b.get("RUNNINGSTATUS"):
                action = "status"
            elif old["files"].get(ident) != new["files"].get(ident):
                action = "replace"
            else:
                continue
            yield dict(kind=kind, action=action, name=(b or a)["NAME"], id=ident,
                       size=int((b or a).get("CAPACITY", 0)) * 512)
    previous, current = set(bindings(old)), set(bindings(new))
    for host, disk in sorted(previous ^ current):
        attach = (host, disk) in current
        state = new if attach else old
        volume = state["lun"].get(disk) or state["snapshot"][disk]
        yield dict(kind="mapping", action="attach" if attach else "detach",
                   id=disk, name=volume["NAME"], host=state["host"][host]["NAME"])


def record(old, new):
    now = time.time()
    events = [dict(row, at=now) for row in changes(old, new)]
    if events:
        new["history"] = (old.get("history", []) + events)[-300:]
