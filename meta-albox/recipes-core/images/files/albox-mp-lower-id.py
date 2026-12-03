#!/usr/bin/env python3
"""Derive an MP lower compatibility ID from a canonical tree hash."""
import hashlib
import os
import stat
import sys


def add(digest, value):
    if isinstance(value, str):
        value = value.encode()
    digest.update(len(value).to_bytes(8, "big"))
    digest.update(value)


def walk(digest, root, relative=b""):
    with os.scandir(os.path.join(os.fsdecode(root), os.fsdecode(relative)) or root) as entries:
        children = sorted(entries, key=lambda entry: os.fsencode(entry.name))
    for entry in children:
        name = os.fsencode(entry.name)
        path = relative + b"/" + name if relative else name
        if path == b"etc/albox-mp-lower-id":
            continue
        info = entry.stat(follow_symlinks=False)
        kind = stat.S_IFMT(info.st_mode)
        add(digest, path)
        add(digest, oct(kind))
        add(digest, oct(stat.S_IMODE(info.st_mode)))
        add(digest, str(info.st_uid))
        add(digest, str(info.st_gid))
        if stat.S_ISLNK(info.st_mode):
            add(digest, os.readlink(entry.path).encode())
        elif stat.S_ISDIR(info.st_mode):
            add(digest, b"dir")
            walk(digest, root, path)
        elif stat.S_ISREG(info.st_mode):
            contents = hashlib.sha256()
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(entry.path, flags)
            try:
                with os.fdopen(descriptor, "rb", closefd=False) as source:
                    while True:
                        chunk = source.read(1 << 20)
                        if not chunk:
                            break
                        contents.update(chunk)
            finally:
                os.close(descriptor)
            add(digest, b"file")
            add(digest, contents.hexdigest())
        elif stat.S_ISBLK(info.st_mode) or stat.S_ISCHR(info.st_mode):
            add(digest, "dev %d:%d" % (os.major(info.st_rdev), os.minor(info.st_rdev)))
        elif stat.S_ISFIFO(info.st_mode):
            add(digest, b"fifo")
        else:
            raise SystemExit("albox-mp-lower-id: unsupported entry %s" % os.fsdecode(path))


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: albox-mp-lower-id.py ROOT SLOT")
    root, slot = sys.argv[1:]
    if not slot or len(slot) > 32 or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in slot):
        raise SystemExit("albox-mp-lower-id: invalid slot %r" % slot)
    if not os.path.isdir(root) or os.path.islink(root):
        raise SystemExit("albox-mp-lower-id: root is not a directory: %s" % root)
    digest = hashlib.sha256()
    walk(digest, root)
    print("%s-%s" % (slot, digest.hexdigest()))


if __name__ == "__main__":
    main()
