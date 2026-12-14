"""Crash-safe metadata and sparse file generations for the lab array."""
import errno
import fcntl
import json
import os
import secrets
import sys
from pathlib import Path


class Fault(Exception):
    def __init__(self, message, code=50331651):
        super().__init__(message)
        self.code = code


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
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.lock = (self.root / "array.lock").open("a")
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.catalog = self.root / "array.json"
        self.staged = set()

    def path(self, generation):
        if len(generation) != 32 or not all(c in "0123456789abcdef" for c in generation):
            raise ValueError("Invalid disk generation")
        return self.root / (generation + ".img")

    def prepare(self, sectors, source=None, active=False):
        generation = secrets.token_hex(16)
        with self.path(generation).open("xb") as dst:
            self.staged.add(generation)
            if source:
                with self.path(source).open("rb", buffering=0) as src:
                    copy_extents(src, dst, active)
            dst.truncate(sectors * 512)
            dst.flush()
            os.fsync(dst.fileno())
        return generation

    def discard(self, generations):
        for generation in list(generations):
            self.path(generation).unlink(missing_ok=True)
            self.staged.discard(generation)

    def commit(self, data):
        sync_directory(self.root)
        save(self.catalog, data)
        self.staged.clear()
