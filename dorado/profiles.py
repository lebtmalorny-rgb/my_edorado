"""Array identities emulated at the Cinder API boundary."""
PROFILES = {
    "v6": dict(model="Dorado V6", version="V600R005C11", reference="T35", copy="ClonePair"),
    "v3": dict(model="Dorado6000 V3", version="V300R003C00", reference="T10", copy="LUNCopy"),
}
DEFAULT = "v6"
PRODUCT = "Dorado"


def occupied(db):
    """Ignore the built-in iSCSI group and unassigned initiators."""
    return bool(any(db.get(k) for k in ("lun", "snapshot", "files", "host", "hostgroup",
                                        "lungroup", "mappingview", "views", "luncopy", "clonepair"))
                or set(db["portgroup"]) - {"iscsi-all"}
                or any(i.get("PARENTID") for k in ("fc_initiator", "iscsi_initiator")
                       for i in db[k].values()))
