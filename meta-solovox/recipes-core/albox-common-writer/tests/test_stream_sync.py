#!/usr/bin/env python3
"""Exercise mapped writeback cadence and the shell caller's failure path."""

import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest


FILES = pathlib.Path(__file__).resolve().parents[1] / "files"
SOURCE = FILES / "albox-flash-stream.c"
LIB = FILES / "albox-writer-lib.sh"
BLOCK = 4096
CADENCE = 32 * 1024 * 1024
MAPPED_BLOCKS = 2 * CADENCE // BLOCK + 1
IMAGE_BLOCKS = MAPPED_BLOCKS + 5
SHIM = r"""
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int __real_fdatasync(int fd);
int __real_fsync(int fd);
static void record(const char *name) {
    FILE *file = fopen(getenv("SYNC_TRACE"), "a");
    if (file) { fprintf(file, "%s\n", name); fclose(file); }
}
int __wrap_fdatasync(int fd) {
    static int calls;
    record("fdatasync");
    if (++calls == atoi(getenv("FAIL_SYNC") ? getenv("FAIL_SYNC") : "0")) {
        errno = EIO;
        return -1;
    }
    return __real_fdatasync(fd);
}
int __wrap_fsync(int fd) { record("fsync"); return __real_fsync(fd); }
"""


class StreamSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="T606-", dir="/tmp/agentboard/scratch")
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        shim = self.root / "shim.c"
        shim.write_text(SHIM)
        self.helper = self.root / "albox-flash-stream"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(SOURCE), str(shim),
                        "-Wl,--wrap=fdatasync", "-Wl,--wrap=fsync", "-o", str(self.helper)], check=True)
        self.image = self.root / "image"
        self.target = self.root / "target"
        self.ranges = self.root / "ranges"
        self.trace = self.root / "sync.trace"
        self.work = self.root / "work"
        self.work.mkdir()
        block = b"mapped" + bytes(BLOCK - 6)
        with self.image.open("wb") as image:
            image.truncate(IMAGE_BLOCKS * BLOCK)
        with self.image.open("r+b") as image:
            for first, count in ((0, CADENCE // BLOCK), (CADENCE // BLOCK + 2, CADENCE // BLOCK + 1)):
                image.seek(first * BLOCK)
                image.write(block * count)
        digest1 = hashlib.sha256(block * (CADENCE // BLOCK)).hexdigest()
        digest2 = hashlib.sha256(block * (CADENCE // BLOCK + 1)).hexdigest()
        self.ranges.write_text(f"0 {CADENCE // BLOCK - 1} {digest1}\n"
                               f"{CADENCE // BLOCK + 2} {MAPPED_BLOCKS + 1} {digest2}\n")
        with self.target.open("wb") as target:
            target.truncate(IMAGE_BLOCKS * BLOCK)
        self.env = os.environ.copy()
        self.env.update(ALBOX_IMAGE_SIZE=str(IMAGE_BLOCKS * BLOCK),
                        ALBOX_MAPPED_BLOCKS=str(MAPPED_BLOCKS), SYNC_TRACE=str(self.trace))

    def helper_run(self, fail="0"):
        env = dict(self.env, FAIL_SYNC=fail)
        with self.image.open("rb") as source:
            return subprocess.run([str(self.helper), str(self.work / "stream.bytes"),
                                   str(self.ranges), str(self.target), str(self.work / "stream.mapped")],
                                  stdin=source, env=env, capture_output=True, text=True)

    def test_cadence(self):
        result = self.helper_run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.trace.read_text().splitlines(), ["fdatasync", "fdatasync", "fsync"])
        self.assertEqual(int((self.work / "stream.bytes").read_text()), IMAGE_BLOCKS * BLOCK)
        self.assertEqual(int((self.work / "stream.mapped").read_text()), MAPPED_BLOCKS * BLOCK)
        with self.target.open("rb") as target:
            target.seek((CADENCE // BLOCK + 2) * BLOCK)
            self.assertEqual(target.read(BLOCK), b"mapped" + bytes(BLOCK - 6))

    def test_sync_failure(self):
        result = self.helper_run("1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("albox-flash-stream: fdatasync", result.stderr)
        self.assertEqual(self.trace.read_text().splitlines(), ["fdatasync"])

        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name, body in (("wget", '#!/bin/sh\ncat "$TEST_IMAGE" || :\n'),
                           ("gunzip", '#!/bin/sh\ncat || :\n')):
            path = bin_dir / name
            path.write_text(body)
            path.chmod(0o755)
        env = dict(self.env, FAIL_SYNC="1", TEST_IMAGE=str(self.image),
                   ALBOX_STREAM_HELPER=str(self.helper), PATH=str(bin_dir) + ":" + self.env["PATH"])
        script = f'. "{LIB}"; write_slot http://example.invalid/image "{self.target}" "{self.ranges}" "{self.work}" && echo SUCCESS'
        result = subprocess.run(["/bin/sh", "-c", script], env=env, capture_output=True, text=True)
        self.assertNotIn("SUCCESS", result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.work / "write.step").read_text().strip(), "writer")
        self.assertNotEqual((self.work / "writer.status").read_text().strip(), "0")



if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if result.wasSuccessful():
        print("PASS periodic fdatasync: mapped-only count, final fsync, hard error")
    else:
        sys.exit(1)
