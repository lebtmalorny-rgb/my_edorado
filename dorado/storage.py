"""Crash-safe metadata and sparse file generations for the lab array."""
import errno
import fcntl
import json
import os
import re
import secrets
import stat
import sys
from pathlib import Path

from .pools import directories


class Fault(Exception):
    def __init__(self, message, code=50331651):
        super().__init__(message)
        self.code = code


def chap_credentials(user, password):
    # LIO treats the prefix NULL as a request to clear an attribute.
    if (not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_.@:-]{1,64}", user)
            or not isinstance(password, str) or not re.fullmatch(r"[!-~]{12,16}", password)
            or ";" in password or user.startswith("NULL") or password.startswith("NULL")):
        raise Fault("Invalid iSCSI CHAP credentials")
    return user, password


def save(path, obj):
    tmp = path.with_suffix(".new")
    with tmp.open("w") as stream:
        json.dump(obj, stream, sort_keys=True, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def copy_extents(src, dest, active):
    if sys.platform == "linux":
        try:
            fcntl.ioctl(dest, 0x40049409, src.fileno())  # FICLONE
            return
        except OSError as exc:
            if exc.errno not in (errno.EOPNOTSUPP, errno.EXDEV, errno.EINVAL, errno.ENOTTY):
                raise
    if active:
        raise Fault("Detach the source or use a filesystem with reflink support")
    length = os.fstat(src.fileno()).st_size
    offset = 0
    sparse = hasattr(os, "SEEK_HOLE")
    while offset < length:
        end = length
        if sparse:
            try:
                offset = os.lseek(src.fileno(), offset, os.SEEK_DATA)
                end = min(length, os.lseek(src.fileno(), offset, os.SEEK_HOLE))
            except OSError as exc:
                if exc.errno == errno.ENXIO:
                    break
                if exc.errno != errno.EINVAL:
                    raise
                sparse = False
        src.seek(offset)
        dest.seek(offset)
        while offset < end:
            block = src.read(min(1024 * 1024, end - offset))
            if not block:
                raise OSError("Unexpected end of backing file")
            dest.write(block)
            offset += len(block)


class Storage:
    def __init__(self, directory, pools):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.roots = directories(pools, self.root, create=True)
        self.lock = (self.root / "array.lock").open("a")
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.catalog = self.root / "array.json"
        self.staged = set()

    def path(self, generation, expected=None):
        pool, _, token = generation.rpartition(":")
        if (not re.fullmatch(r"(?:[1-9][0-9]{0,8}:)?[0-9a-f]{32}", generation)
                or (pool or "0") not in self.roots or expected is not None and (pool or "0") != expected):
            raise ValueError("Invalid disk generation")
        return self.roots[pool or "0"] / (token + ".img")

    def prepare(self, sectors, source=None, active=False, pool="0"):
        generation = (pool + ":" if pool != "0" else "") + secrets.token_hex(16)
        with self.path(generation).open("xb") as dst:
            self.staged.add(self.path(generation))
            if source:
                with self.path(source).open("rb", buffering=0) as src:
                    copy_extents(src, dst, active)
            dst.truncate(sectors * 512)
            dst.flush()
            os.fsync(dst.fileno())
        return generation

    def chap_path(self, generation):
        return self.path(generation, "0").with_suffix(".chap")

    def prepare_chap(self, iqn, credentials):
        generation = secrets.token_hex(16)
        path = self.chap_path(generation)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as dst:
            self.staged.add(path)
            json.dump([iqn, *credentials], dst)
            dst.flush()
            os.fsync(dst.fileno())
        return generation

    def read_chap(self, iqn, generation):
        path = self.chap_path(generation)
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
                info = os.fstat(src.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                    raise Fault("Unsafe CHAP file permissions")
                identity, user, password = json.load(src)
        except (OSError, TypeError, ValueError):
            raise Fault("Cannot load iSCSI CHAP credentials") from None
        if identity != iqn:
            raise Fault("CHAP initiator mismatch")
        return chap_credentials(user, password)

    def files(self, data):
        return ({self.path(g) for g in data["files"].values()}
                | {self.chap_path(g) for g in data["chap"].values()})

    def discard(self, paths):
        for path in list(paths):
            path.unlink(missing_ok=True)
            self.staged.discard(path)

    def commit(self, data):
        for directory in {p.parent for p in self.staged} - {self.root}:
            sync_directory(directory)
        sync_directory(self.root)
        save(self.catalog, data)
        self.staged.clear()
