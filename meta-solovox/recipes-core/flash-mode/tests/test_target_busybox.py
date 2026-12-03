"""Run the real flash writer with the target BusyBox from the built initramfs.

Every child command is dispatched to the packaged aarch64 executable through
qemu-aarch64; host binaries are never used for the writer pipeline. The p1
fixture is a sparse file capped at the image size by RLIMIT_FSIZE, which gives
the same write boundary as the p1 partition node without needing root.
"""

import gzip
import hashlib
import http.server
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[4]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
import test_flash_mode as c2  # noqa: E402

FILES = ROOT / "meta-solovox/recipes-core/flash-mode/files"
COMMON = ROOT / "meta-solovox/recipes-core/albox-common-writer/files"
LIB = FILES / "albox-flash-lib.sh"
COMMON_LIB = COMMON / "albox-writer-lib.sh"
WRITER = FILES / "albox-flash-writer.sh"
STREAM_SRC = COMMON / "albox-flash-stream.c"
INIT = FILES / "init"
ALBOX_FLASH = FILES / "albox-flash"
INITRAMFS = ROOT / "tmp/deploy/images/solovox-z8pro/albox-flash-initramfs-solovox-z8pro.cpio.gz"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T575-target-test")

IMAGE_SIZE = 4 * 1024 * 1024
BLOCK_SIZE = 4096
BLOCKS = IMAGE_SIZE // BLOCK_SIZE
RANGES = ((0, 0), (128, 128), (900, 900))
MARKERS = ((0, b"BOOT-BLOCK"), (128, b"DATA-BLOCK"), (900, b"TAIL-BLOCK"))
STAMP = "20261201000000"
FULL_NAME = "target-%s.rootfs.gz" % STAMP
BMAP_NAME = FULL_NAME.replace(".rootfs.gz", ".rootfs.bmap")
COMMANDS = (
    "awk", "blockdev", "blkid", "cat", "cmp", "cp", "dd", "grep", "gunzip",
    "head", "mkdir", "mount", "mv", "readlink", "reboot", "rm",
    "sed", "sha256sum", "sleep", "sync", "tr", "udhcpc", "umount",
    "wc", "wget",
)
OPTION_TABLE = {
    "awk": ("-v",),
    "blkid": ("-p", "-s", "-o", "value"),
    "blockdev": ("--flushbufs", "--getsize64"),
    "cat": (),
    "cmp": ("-s",),
    "cp": (),
    "dd": ("bs=", "count=", "if=", "of=", "skip="),
    "grep": ("-c", "-q", "-E", "-Eq"),
    "gunzip": ("-c",),
    "head": ("-n",),
    "mkdir": ("-p",),
    "mount": ("-t", "-o"),
    "mv": (),
    "readlink": ("-f",),
    "reboot": (),
    "rm": ("-f",),
    "sed": ("-n", "-e"),
    "sha256sum": (),
    "sleep": (),
    "sync": (),
    "tr": ("-d",),
    "udhcpc": ("-i", "-n", "-q", "-t"),
    "umount": (),
    "wc": ("-c",),
    "wget": ("-q", "-O", "-O-", "-T"),
}
FORBIDDEN = ("head -c", "iflag=", "oflag=", "conv=")


def parse_report(output):
    values = {}
    for line in output.splitlines():
        if "=" in line and line.split("=", 1)[0] in ("WRITE_RC", "STEP", "DETAIL", "PIPELINE_DETAIL", "VERIFY_RC"):
            key, value = line.split("=", 1)
            values[key] = value
    return values


def target_bmap(ranges, checksums):
    zeros = "0" * 64
    lines = "".join(
        '    <Range chksum="%s"> %d-%d </Range>\n' % (checksums[i], first, last)
        for i, (first, last) in enumerate(ranges)
    )
    count = sum(last - first + 1 for first, last in ranges)
    body = (
        '<?xml version="1.0" ?>\n'
        '<bmap version="2.0">\n'
        "  <ImageSize> %d </ImageSize>\n" % IMAGE_SIZE
        + "  <BlockSize> %d </BlockSize>\n" % BLOCK_SIZE
        + "  <BlocksCount> %d </BlocksCount>\n" % BLOCKS
        + "  <MappedBlocksCount> %d </MappedBlocksCount>\n" % count
        + "  <ChecksumType> sha256 </ChecksumType>\n"
        + "  <BmapFileChecksum> %s </BmapFileChecksum>\n" % zeros
        + "  <BlockMap>\n" + lines + "  </BlockMap>\n</bmap>\n"
    )
    digest = hashlib.sha256(body.encode()).hexdigest()
    return body.replace(zeros, digest, 1)


def driver_script(path, url, p1, work, verify_bmap=None, write_bmap=None):
    lines = [
        "#!/bin/sh",
        "set -u",
        'ALBOX_IMAGE_SIZE=%d' % IMAGE_SIZE,
        'export ALBOX_IMAGE_SIZE',
        'ALBOX_LIB=%s' % c2_shlex(str(LIB)),
        'ALBOX_COMMON_LIB=%s' % c2_shlex(str(COMMON_LIB)),
        '. "$ALBOX_LIB"',
        '. %s' % c2_shlex(str(WRITER)),
    ]
    if verify_bmap is None:
        lines += [
            'RANGES=%s' % c2_shlex(str(work / "write.ranges")),
            'bmap_ranges_file %s "$RANGES" || exit 1' % c2_shlex(str(write_bmap)),
            'write_p1 %s %s "$RANGES" %s' % (c2_shlex(url), c2_shlex(str(p1)), c2_shlex(str(work))),
            'printf "WRITE_RC=%s\\n" "$?"',
            'printf "PIPELINE_DETAIL=%%s\\n" "$(pipeline_detail %s)"' % c2_shlex(str(work)),
        ]
    else:
        lines += [
            'RANGES=%s' % c2_shlex(str(work / "verify.ranges")),
            'bmap_ranges_file %s "$RANGES" || exit 1' % c2_shlex(str(verify_bmap)),
            'verify_p1 %s "$RANGES" %s' % (c2_shlex(str(p1)), c2_shlex(str(work))),
            'printf "VERIFY_RC=%s\\n" "$?"',
        ]
    lines += [
        '[ ! -f %s ] || printf "STEP=%%s\\n" "$(cat %s)"' % (c2_shlex(str(work / "write.step")), c2_shlex(str(work / "write.step"))),
        '[ ! -f %s ] || printf "DETAIL=%%s\\n" "$(cat %s)"' % (c2_shlex(str(work / "write.detail")), c2_shlex(str(work / "write.detail"))),
        "exit 0",
    ]
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o755)


def c2_shlex(value):
    return "'" + value.replace("'", "'\\''") + "'"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        return


class TargetBusyBoxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qemu = shutil.which("qemu-aarch64") or shutil.which("qemu-aarch64-static")
        cls.aarch64_gcc = shutil.which("aarch64-linux-gnu-gcc")
        missing = []
        if not cls.qemu:
            missing.append("qemu-aarch64")
        if not cls.aarch64_gcc:
            missing.append("aarch64-linux-gnu-gcc")
        if not INITRAMFS.is_file():
            missing.append("built initramfs %s" % INITRAMFS)
        if missing:
            message = "missing target prerequisites: %s" % ", ".join(missing)
            if os.environ.get("ALBOX_REQUIRE_TARGET_BUSYBOX") == "1":
                raise AssertionError(message)
            raise unittest.SkipTest(message)

        shutil.rmtree(SCRATCH, ignore_errors=True)
        SCRATCH.mkdir(parents=True)
        cls.root = SCRATCH / "root"
        cls.root.mkdir()
        with gzip.open(INITRAMFS, "rb") as source:
            archive = source.read()
        extract = subprocess.run(
            ["cpio", "-idmu", "--quiet", "--no-absolute-filenames",
             "bin/*", "sbin/*", "usr/*", "lib/*", "etc/*"],
            input=archive, cwd=cls.root, capture_output=True,
        )
        assert extract.returncode == 0, extract.stderr.decode(errors="replace")
        listing = subprocess.run(["cpio", "-it"], input=archive, capture_output=True, check=True)
        entries = set(listing.stdout.decode(errors="replace").splitlines())

        def resolve(command):
            for directory in ("bin", "sbin", "usr/bin", "usr/sbin"):
                name = "%s/%s" % (directory, command)
                if name not in entries:
                    continue
                path = cls.root / name
                target = os.readlink(path) if path.is_symlink() else ""
                if target.endswith("busybox.nosuid"):
                    return cls.root / "bin/busybox.nosuid", command
                if target.startswith("/"):
                    return cls.root / target.lstrip("/"), None
                return path.resolve(), None
            raise AssertionError("packaged command missing from cpio: %s" % command)

        cls.stream_bin = SCRATCH / "albox-flash-stream"
        subprocess.run(
            [cls.aarch64_gcc, "-O2", "-static", "-Wall", "-Wextra", "-Werror",
             str(STREAM_SRC), "-o", str(cls.stream_bin)],
            check=True,
        )
        cls.command_map = {command: resolve(command) for command in COMMANDS}
        cls.wrappers = SCRATCH / "bin"
        cls.wrappers.mkdir()
        stream_wrapper = cls.wrappers / "albox-flash-stream"
        stream_wrapper.write_text(
            "#!/bin/sh\n"
            '[ "${T575_FAIL_STREAM:-0}" = 1 ] && exit 1\n'
            '[ "${T575_FAIL_WRITER:-0}" = 0 ] || exit 1\n'
            "exec %s -L %s %s \"$@\"\n" % (cls.qemu, cls.root, cls.stream_bin)
        )
        stream_wrapper.chmod(0o755)
        for command, (executable, applet) in cls.command_map.items():
            body = ["#!/bin/sh"]
            if command == "dd":
                body.append('[ "${T575_FAIL_DD:-0}" = 1 ] && exit 1')
                body.append("ulimit -f %d" % (IMAGE_SIZE // 512))
            if command == "wc":
                body.append('[ "${T575_FAIL_WC:-0}" = 1 ] && exit 1')
            if command == "sync":
                body.append('[ "${T575_FAIL_WRITER_SYNC:-0}" = 1 ] && exit 1')
            if command == "blockdev":
                body.append('[ "$1" = --flushbufs ] || exec %s -L %s %s %s "$@"' % (
                    cls.qemu, cls.root, executable, applet or ""))
                body.append('[ "${T575_FAIL_FLUSH:-0}" = 0 ] || exit 1')
                body.append("exit 0")
            if command == "wget":
                body.append('if [ "${T575_THROTTLE:-0}" = 1 ]; then')
                body.append("  %s -L %s %s %s \"$@\" | /usr/bin/python3 %s \"$T575_THROTTLE_LOG\"" % (
                    cls.qemu, cls.root, executable, applet or "", SCRATCH / "throttle.py"))
                body.append("  exit 0")
                body.append("fi")
            if command == "gunzip":
                body.append('if [ "${T575_PARTIAL_DD:-0}" = 1 ]; then')
                body.append("  %s -L %s %s %s \"$@\" | /usr/bin/python3 %s \"$T575_THROTTLE_LOG\"" % (
                    cls.qemu, cls.root, executable, applet or "", SCRATCH / "throttle.py"))
                body.append("  exit 0")
                body.append("fi")
            args = "%s -L %s %s" % (cls.qemu, cls.root, executable)
            if applet:
                args += " " + applet
            body.append("exec %s \"$@\"" % args)
            wrapper = cls.wrappers / command
            wrapper.write_text("\n".join(body) + "\n")
            wrapper.chmod(0o755)

        (SCRATCH / "throttle.py").write_text(
            "#!/usr/bin/env python3\n"
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGPIPE, signal.SIG_IGN)\n"
            "delivered = 0\n"
            "with open(sys.argv[1], 'w') as log:\n"
            "    while True:\n"
            "        chunk = sys.stdin.buffer.read(1024 if delivered < 65536 else 1 << 20)\n"
            "        if not chunk:\n"
            "            break\n"
            "        view = memoryview(chunk)\n"
            "        while view:\n"
            "            try:\n"
            "                view = view[os.write(1, view):]\n"
            "            except BrokenPipeError:\n"
            "                log.write(str(delivered))\n"
            "                sys.exit(0)\n"
            "        delivered += len(chunk)\n"
            "        if delivered <= 65536:\n"
            "            time.sleep(0.01)\n"
            "    log.write(str(delivered))\n"
        )

        cls.image = SCRATCH / "image.bin"
        with open(cls.image, "wb") as target:
            target.truncate(IMAGE_SIZE)
        with open(cls.image, "r+b") as target:
            for first, data in MARKERS:
                target.seek(first * BLOCK_SIZE)
                target.write(data)
        cls.image_hash = c2.sha256_file(cls.image)
        sums = [c2.sha256_range(cls.image, first, last) for first, last in RANGES]
        bmap = target_bmap(RANGES, sums)
        cls.bad_bmap = target_bmap(RANGES, ["b" * 64] + sums[1:])
        cls.serve_root = SCRATCH / "serve"
        cls.serve_root.mkdir()
        (cls.serve_root / BMAP_NAME).write_text(bmap)
        with gzip.open(cls.serve_root / FULL_NAME, "wb") as out:
            with open(cls.image, "rb") as source:
                for chunk in iter(lambda: source.read(1 << 20), b""):
                    out.write(chunk)
        truncated_name = "truncated-%s.rootfs.gz" % STAMP
        with gzip.open(cls.serve_root / truncated_name, "wb") as out:
            with open(cls.image, "rb") as source:
                out.write(source.read(100 * BLOCK_SIZE))
        overlong_name = "overlong-%s.rootfs.gz" % STAMP
        with gzip.open(cls.serve_root / overlong_name, "wb") as out:
            with open(cls.image, "rb") as source:
                for chunk in iter(lambda: source.read(1 << 20), b""):
                    out.write(chunk)
            out.write(b"OVERLONG-BYTES")
        tiny_name = "tiny-%s.rootfs.gz" % STAMP
        (cls.serve_root / tiny_name).write_bytes(b"probe-bytes\n")
        with gzip.open(SCRATCH / "probe-tiny.gz", "wb") as out:
            out.write(b"x" * BLOCK_SIZE)
        cls.server = QuietServer(("127.0.0.1", 0), functools_handler(cls.serve_root))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = "http://127.0.0.1:%d/" % cls.server.server_address[1]
        cls.urls = {
            "full": cls.base_url + FULL_NAME,
            "truncated": cls.base_url + truncated_name,
            "overlong": cls.base_url + overlong_name,
            "tiny": cls.base_url + tiny_name,
        }

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "server"):
            cls.server.shutdown()
        shutil.rmtree(SCRATCH, ignore_errors=True)

    def make_case(self, name, stream="full", throttle=False, partial_dd=False, fail_writer=False, fail_stream=False, fail_sync=False, fail_flush=False, progress_interval=None):
        case = SCRATCH / name
        shutil.rmtree(case, ignore_errors=True)
        case.mkdir()
        self.addCleanup(shutil.rmtree, case, True)
        work = case / "work"
        work.mkdir()
        p1 = case / "p1.bin"
        with open(p1, "wb") as target:
            target.truncate(IMAGE_SIZE)
        with open(p1, "r+b") as target:
            target.seek(BLOCK_SIZE)
            target.write(b"GAP-BYTE")
        env = os.environ.copy()
        env.update({
            "PATH": "%s:/usr/bin:/bin" % self.wrappers,
            "ALBOX_LIB": str(LIB),
            "ALBOX_COMMON_LIB": str(COMMON_LIB),
            "ALBOX_WRITER": str(WRITER),
            "ALBOX_STREAM_HELPER": str(self.wrappers / "albox-flash-stream"),
            "T575_THROTTLE": "1" if throttle else "0",
            "T575_PARTIAL_DD": "1" if partial_dd else "0",
            "T575_FAIL_WRITER": "1" if fail_writer else "0",
            "T575_FAIL_STREAM": "1" if fail_stream else "0",
            "T575_THROTTLE_LOG": str(work / "throttled-bytes"),
            "T575_FAIL_WRITER_SYNC": "1" if fail_sync else "0",
            "T575_FAIL_FLUSH": "1" if fail_flush else "0",
        })
        if progress_interval is not None:
            env["ALBOX_PROGRESS_INTERVAL"] = str(progress_interval)
        driver = case / "driver.sh"
        driver_script(driver, self.urls[stream], p1, work, write_bmap=self.serve_root / BMAP_NAME)
        return {
            "case": case, "p1": p1, "work": work, "driver": driver,
            "env": env, "url": self.urls[stream],
        }

    def run_target(self, fixture, driver=None, timeout=120):
        proc = subprocess.Popen(
            [self.qemu, "-L", str(self.root), str(self.root / "bin/busybox.nosuid"),
             "sh", str(driver or fixture["driver"])],
            cwd=self.root, env=fixture["env"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
            raise AssertionError(
                "target qemu timed out after %ds\n%s" % (timeout, stdout + stderr)
            )
        result = subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
        return result, stdout + stderr

    def assert_p1_mapped(self, fixture):
        p1 = fixture["p1"]
        self.assertGreaterEqual(p1.stat().st_size, (RANGES[-1][1] + 1) * BLOCK_SIZE)
        for first, last in RANGES:
            self.assertEqual(c2.sha256_range(p1, first, last), c2.sha256_range(self.image, first, last))
        with open(p1, "rb") as source:
            source.seek(BLOCK_SIZE)
            self.assertEqual(source.read(len(b"GAP-BYTE")), b"GAP-BYTE")

    def test_probed_target_options(self):
        tiny = SCRATCH / "probe-tiny"
        tiny_bytes = b"A" * (BLOCK_SIZE - 1) + b"\n" + b"B" * (BLOCK_SIZE - 1) + b"\n"
        tiny.write_bytes(tiny_bytes)
        dd_out = SCRATCH / "dd-probe-out"
        dd_skip_out = SCRATCH / "dd-skip-out"
        mkdir_dir = SCRATCH / "probe-dir/sub"
        cp_out = SCRATCH / "probe-cp"
        mv_out = SCRATCH / "probe-mv"
        cases = (
            ("dd", "if= of= bs=4096 count=1", ["dd", "if=%s" % tiny, "of=%s" % dd_out, "bs=4096", "count=1"], None),
            ("dd", "if= of= bs=4096 skip=1", ["dd", "if=%s" % tiny, "of=%s" % dd_skip_out, "bs=4096", "skip=1"], None),
            ("wc", "-c", ["wc", "-c", str(tiny)], (str(len(tiny_bytes)),)),
            ("sha256sum", "(no option)", ["sha256sum", str(tiny)], (hashlib.sha256(tiny_bytes).hexdigest(),)),
            ("gunzip", "-c", ["gunzip", "-c", str(SCRATCH / "probe-tiny.gz")], ("x" * 16,)),
            ("wget", "-q -O- -T", ["wget", "-q", "-T", "5", "-O-", self.urls["tiny"]], ("probe-bytes",)),
            ("sync", "(no option)", ["sync"], None),
            ("grep", "-c", ["grep", "-c", "^A", str(tiny)], ("1",)),
            ("grep", "-q", ["grep", "-q", "^A", str(tiny)], None),
            ("grep", "-E", ["grep", "-E", "^A", str(tiny)], ("A",)),
            ("grep", "-Eq", ["grep", "-Eq", "^A", str(tiny)], None),
            ("sed", "-n -e", ["sed", "-n", "-e", "1p", str(tiny)], ("A",)),
            ("awk", "-v", ["awk", "-v", "x=1", "{print x}"], ("1",)),
            ("tr", "-d", ["tr", "-d", "x"], None),
            ("blkid", "-p -s -o", ["blkid", "--help"], ("-p", "-s", "-o")),
            ("blockdev", "--flushbufs --getsize64", ["blockdev", "--help"], ("--flushbufs", "--getsize64")),
            ("mount", "-t -o", ["mount", "-t", "ext4", "-o", "ro,noload", "/dev/null", str(SCRATCH / "no-mountpoint")], ("No such file or directory",)),
            ("umount", "(no option)", ["umount", "--help"], ("Usage:",)),
            ("udhcpc", "-i -n -q -t", ["udhcpc", "--help"], ("-i", "-n", "-fbqRB", "-t")),
            ("cmp", "-s", ["cmp", "-s", str(tiny), str(tiny)], None),
            ("readlink", "-f", ["readlink", "-f", str(tiny)], (str(tiny),)),
            ("head", "-n", ["head", "-n", "1", str(tiny)], ("A",)),
            ("mkdir", "-p", ["mkdir", "-p", str(mkdir_dir)], None),
            ("cat", "(no option)", ["cat", str(SCRATCH / "probe-tiny")], ("A",)),
            ("cp", "(no option)", ["cp", str(tiny), str(cp_out)], None),
            ("mv", "(no option)", ["mv", str(cp_out), str(mv_out)], None),
            ("rm", "-f", ["rm", "-f", str(mv_out)], None),
            ("sleep", "(no option)", ["sleep", "0"], None),
            ("reboot", "(no option)", ["reboot", "--help"], ("Usage:",)),
        )
        unsupported = []
        for command, options, argv, expected_tokens in cases:
            executable, applet = self.command_map[command]
            args = [self.qemu, "-L", str(self.root), str(executable)]
            if applet:
                args.append(applet)
            result = subprocess.run(args + argv[1:], cwd=self.root, input="xxx\n",
                                    capture_output=True, text=True, timeout=30)
            combined = result.stdout + result.stderr
            print("TARGET %-10s %-28s rc=%s %s" % (
                command, options, result.returncode,
                combined.splitlines()[0][:80] if combined else ""))
            if command == "mount":
                if result.returncode == 0 or "unrecognized option" in combined or "Usage:" in combined:
                    unsupported.append((command, options, "rc=%s %s" % (result.returncode, combined.strip())))
                elif expected_tokens:
                    for token in expected_tokens:
                        if token not in combined:
                            unsupported.append((command, options, "missing %r in output" % token))
            elif result.returncode != 0:
                unsupported.append((command, options, "rc=%s" % result.returncode))
            elif expected_tokens:
                for token in expected_tokens:
                    if token not in combined:
                        unsupported.append((command, options, "missing %r in output" % token))
        self.assertEqual(unsupported, [], "unsupported target options: %s" % unsupported)
        self.assertEqual(dd_out.read_bytes(), tiny_bytes[:BLOCK_SIZE], "small target dd count=1 output mismatch")
        self.assertEqual(dd_skip_out.read_bytes(), tiny_bytes[BLOCK_SIZE:], "small target dd skip=1 output mismatch")
        head_c = subprocess.run(
            [self.qemu, "-L", str(self.root), str(self.root / "bin/busybox.nosuid"),
             "head", "-c", "2", str(tiny)], cwd=self.root, capture_output=True, text=True, timeout=30)
        print("TARGET head -c (rejected as expected): rc=%s %s" % (
            head_c.returncode, head_c.stderr.splitlines()[0] if head_c.stderr else "no diagnostic"))
        self.assertNotEqual(head_c.returncode, 0)

    def test_target_overlay_root_gate(self):
        case = SCRATCH / "overlay-gate"
        shutil.rmtree(case, ignore_errors=True)
        case.mkdir()
        self.addCleanup(shutil.rmtree, case, True)
        case.joinpath("mounts").write_text(
            "overlay / overlay rw,relatime,lowerdir=/mnt/albox-lower,"
            "upperdir=/data/overlay/root/single/upper 0 0\n"
        )
        conf = case / "extlinux.conf"
        conf.write_text(c2.UNARMED)
        stage = case / "extlinux.conf.new"
        stage.write_text("UNOWNED-STAGE\n")
        env = os.environ.copy()
        env.update({
            "PATH": "%s:%s" % (self.wrappers, os.environ.get("PATH", "")),
            "ALBOX_LIB": str(LIB),
            "ALBOX_COMMON_LIB": str(COMMON_LIB),
            "ALBOX_PROC": str(case),
            "ALBOX_EXTLINUX": str(conf),
            "ALBOX_TMP": str(case / "work"),
        })
        for args in (("--status",), (self.urls["full"],)):
            result = subprocess.run(
                [self.qemu, "-L", str(self.root), str(self.root / "bin/busybox.nosuid"),
                 "sh", str(ALBOX_FLASH), *args],
                cwd=self.root, env=env, capture_output=True, text=True, timeout=30,
            )
            output = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn("overlay root is not supported", output, output)
        self.assertEqual(conf.read_text(), c2.UNARMED)
        self.assertEqual(stage.read_text(), "UNOWNED-STAGE\n")
        self.assertFalse((case / "work").exists())
        self.assertFalse((case / "extlinux.conf.bak").exists())
        print("PASS target overlay gate: qemu BusyBox refuses before work, backup or stage")

    def test_static_option_guard_rejects_target_unsupported_forms(self):
        for name, text in (
            ("writer", WRITER.read_text()), ("init", INIT.read_text()),
            ("lib", LIB.read_text()), ("common-lib", COMMON_LIB.read_text()),
        ):
            for forbidden in FORBIDDEN:
                self.assertNotIn(forbidden, text, "%s contains %s" % (name, forbidden))
        declared = set(OPTION_TABLE)
        for name, text in (
            ("writer", WRITER.read_text()), ("init", INIT.read_text()),
            ("lib", LIB.read_text()), ("common-lib", COMMON_LIB.read_text()),
        ):
            for number, line in enumerate(text.splitlines(), 1):
                stripped = re.sub(r"'[^']*'|\"[^\"]*\"", "", line)
                stripped = re.sub(r"#.*$", "", stripped).strip()
                if not stripped:
                    continue
                for segment in re.split(r"\s*(?:\|\||&&|\||;|\$\(|\)|\{|\}|`)\s*", stripped):
                    match = re.match(r"^(?:if|elif|while|then|else)?\s*!?\s*(\w+)\s+(.*)$", segment.strip())
                    if not match or match.group(1) not in declared:
                        continue
                    command, rest = match.groups()
                    for token in rest.split():
                        if token in ("]]", "]"):
                            break
                        if token.startswith("-"):
                            self.assertIn(
                                token, OPTION_TABLE[command],
                                "%s:%d %s %s is not in the probed target table" % (name, number, command, token),
                            )
                        elif command == "dd" and "=" in token:
                            self.assertIn(
                                token.split("=", 1)[0] + "=", OPTION_TABLE[command],
                                "%s:%d %s %s is not in the probed target table" % (name, number, command, token),
                            )
        print("PASS static guard: writer/init/lib use only probed target options")

    def test_target_writer_success_is_byte_exact(self):
        fixture = self.make_case("target-success")
        result, output = self.run_target(fixture)
        report = parse_report(output)
        self.assertEqual(result.returncode, 0, output)
        self.assertEqual(report.get("WRITE_RC"), "0", output)
        self.assertNotIn("head: unrecognized option", output, output)
        self.assertIn("stream_bytes=%d" % IMAGE_SIZE, report.get("PIPELINE_DETAIL", ""), output)
        self.assert_p1_mapped(fixture)
        print("PASS target BusyBox success: byte-exact p1 stream_bytes=%d" % IMAGE_SIZE)

    def test_target_fragmented_stream_succeeds(self):
        fixture = self.make_case("target-fragmented", throttle=True)
        result, output = self.run_target(fixture)
        report = parse_report(output)
        self.assertEqual(result.returncode, 0, output)
        self.assertEqual(report.get("WRITE_RC"), "0", output)
        self.assert_p1_mapped(fixture)
        print("PASS target fragmented full stream: byte-exact p1 WRITE_RC=0")

    def test_target_short_and_overlong_streams_fail_closed(self):
        short = self.make_case("target-short", stream="truncated")
        result, output = self.run_target(short)
        report = parse_report(output)
        self.assertEqual(report.get("WRITE_RC"), "1", output)
        self.assertEqual(report.get("STEP"), "writer", output)
        self.assertNotIn("WRITE_RC=0", output, output)
        self.assertEqual(c2.sha256_range(short["p1"], 128, 128),
                         hashlib.sha256(bytes(BLOCK_SIZE)).hexdigest())

        overlong = self.make_case("target-overlong", stream="overlong")
        result, output = self.run_target(overlong)
        report = parse_report(output)
        self.assertNotEqual(report.get("WRITE_RC"), "0", output)
        self.assertEqual(report.get("STEP"), "writer", output)
        self.assertIn("stream_bytes=%d" % IMAGE_SIZE, report.get("DETAIL", ""), output)
        self.assertIn("overlong stream", output, output)
        self.assertGreaterEqual(overlong["p1"].stat().st_size, (RANGES[-1][1] + 1) * BLOCK_SIZE)
        self.assertEqual(c2.sha256_range(overlong["p1"], 0, 0),
                         hashlib.sha256(b"BOOT-BLOCK" + bytes(BLOCK_SIZE - len(b"BOOT-BLOCK"))).hexdigest())
        print("PASS target truncated/overlong streams fail closed with mapped p1 preserved")

    def test_target_stream_counter_and_writer_failure_fail_closed(self):
        partial = self.make_case("target-partial-stream", partial_dd=True)
        result, output = self.run_target(partial)
        report = parse_report(output)
        self.assertEqual(result.returncode, 0, output)
        self.assertEqual(report.get("WRITE_RC"), "0", output)
        self.assertIn("stream_bytes=%d" % IMAGE_SIZE, report.get("PIPELINE_DETAIL", ""), output)
        mapped_bytes = len(RANGES) * BLOCK_SIZE
        self.assertIn("mapped_bytes=%d" % mapped_bytes, report.get("PIPELINE_DETAIL", ""), output)
        self.assertIn("copied=%d" % mapped_bytes, report.get("PIPELINE_DETAIL", ""), output)
        self.assert_p1_mapped(partial)

        failed_stream = self.make_case("target-stream-fail", fail_stream=True)
        _, output = self.run_target(failed_stream)
        report = parse_report(output)
        self.assertEqual(report.get("WRITE_RC"), "1", output)
        self.assertEqual(report.get("STEP"), "writer", output)
        self.assertIn("writer=1", report.get("DETAIL", ""), output)

        failed = self.make_case("target-writer-fail", fail_writer=True)
        _, output = self.run_target(failed)
        report = parse_report(output)
        self.assertEqual(report.get("WRITE_RC"), "1", output)
        self.assertEqual(report.get("STEP"), "writer", output)
        self.assertIn("copied=unknown", report.get("DETAIL", ""), output)
        print("PASS target stream counter proves mapped bytes and writer failures fail closed")

    def test_target_progress_cadence(self):
        fixture = self.make_case("target-progress", partial_dd=True, progress_interval="0.15")
        result, output = self.run_target(fixture)
        report = parse_report(output)
        self.assertEqual(result.returncode, 0, output)
        self.assertEqual(report.get("WRITE_RC"), "0", output)
        self.assert_p1_mapped(fixture)
        matches = re.findall(
            r"^WRITE: progress (\d+)/(\d+) \((\d+)%\) elapsed=(\d+\.\d+)s$",
            output,
            re.MULTILINE,
        )
        self.assertGreaterEqual(len(matches), 3, "expected >=3 progress lines, got:\n%s" % output)
        prev_bytes = -1
        prev_elapsed = -1.0
        for b_str, t_str, pct_str, elapsed_str in matches:
            b, t, pct, elapsed = int(b_str), int(t_str), int(pct_str), float(elapsed_str)
            self.assertEqual(t, IMAGE_SIZE, output)
            self.assertGreater(b, prev_bytes, output)
            self.assertGreaterEqual(elapsed, prev_elapsed, output)
            self.assertGreaterEqual(pct, 0)
            self.assertLessEqual(pct, 100)
            prev_bytes = b
            prev_elapsed = elapsed
        final_b, final_t, final_pct, final_elapsed = matches[-1]
        self.assertEqual(int(final_b), IMAGE_SIZE, output)
        self.assertEqual(int(final_pct), 100, output)
        print("PASS target progress %d lines final=%s elapsed=%ss" % (len(matches), final_b, final_elapsed))

    def test_target_pipeline_speedup_over_tee(self):
        import time

        bench = SCRATCH / "bench16m"
        shutil.rmtree(bench, ignore_errors=True)
        bench.mkdir()
        self.addCleanup(shutil.rmtree, bench, True)
        raw = bench / "16m.bin"
        raw.write_bytes(os.urandom(4096) * 4096)
        gz = bench / "16m.bin.gz"
        with gzip.open(gz, "wb", compresslevel=1) as out:
            out.write(raw.read_bytes())
        fifo = bench / "stream.fifo"
        os.mkfifo(fifo)
        target = bench / "target.bin"
        with open(target, "wb") as target_file:
            target_file.truncate(16 * 1024 * 1024)
        ranges_path = bench / "ranges"
        with open(ranges_path, "w") as ranges_file:
            for first, last in RANGES:
                ranges_file.write("%d %d %s\n" % (
                    first, last, c2.sha256_range(raw, first, last)))
        bb = self.root / "bin/busybox.nosuid"
        q = "%s -L %s %s" % (self.qemu, self.root, bb)
        h = "%s -L %s %s" % (self.qemu, self.root, self.stream_bin)
        size_16m = 16 * 1024 * 1024

        def timed(cmd):
            t0 = time.monotonic()
            res = subprocess.run(cmd, shell=True, cwd=self.root, capture_output=True, text=True, timeout=180)
            dt = time.monotonic() - t0
            self.assertEqual(res.returncode, 0, res.stderr)
            return dt

        t_gunzip = timed("%s gunzip -c < %s > /dev/null" % (q, gz))
        t_tee = timed("(%s wc -c < %s > %s/wc.out) & pid=$!; %s tee %s < %s > /dev/null; wait $pid" % (q, fifo, bench, q, fifo, raw))
        t_stream = timed("ALBOX_IMAGE_SIZE=%d %s %s/legacy.bytes < %s > /dev/null" % (size_16m, h, bench, raw))
        mapped = len(RANGES) * BLOCK_SIZE
        t_writer = timed("ALBOX_IMAGE_SIZE=%d ALBOX_MAPPED_BLOCKS=%d %s %s/mapped.bytes %s %s %s/written.bytes < %s > /dev/null" % (
            size_16m, len(RANGES), h, bench, ranges_path, target, bench, raw))
        t_dd = timed("%s dd of=/dev/null bs=4096 < %s 2>/dev/null" % (q, raw))
        t_old = timed("(%s wc -c < %s > %s/wc.out) & pid=$!; %s gunzip -c < %s | %s tee %s | %s dd of=/dev/null bs=4096 2>/dev/null; wait $pid" % (q, fifo, bench, q, gz, q, fifo, q))
        t_new = timed("%s gunzip -c < %s | ALBOX_IMAGE_SIZE=%d ALBOX_MAPPED_BLOCKS=%d %s %s/mapped.bytes %s %s %s/written.bytes > /dev/null" % (
            q, gz, size_16m, len(RANGES), h, bench, ranges_path, target, bench))
        self.assertEqual((bench / "written.bytes").read_text().strip(), str(mapped))
        ratio = t_old / t_new
        print("BENCH 16MiB gunzip=%.3fs tee+wc=%.3fs stream=%.3fs mapped-writer=%.3fs dd=%.3fs old=%.3fs new=%.3fs" % (
            t_gunzip, t_tee, t_stream, t_writer, t_dd, t_old, t_new))
        self.assertGreaterEqual(ratio, 10.0, "expected >=10x speedup, got %.2fx" % ratio)
        print("PASS pipeline speedup >=10x: old=%.3fs new=%.3fs ratio=%.1fx" % (t_old, t_new, ratio))

    def test_target_sync_and_flush_failures_fail_closed(self):
        sync = self.make_case("target-sync-fail", fail_sync=True)
        _, output = self.run_target(sync)
        report = parse_report(output)
        self.assertEqual(report.get("WRITE_RC"), "1", output)
        self.assertEqual(report.get("STEP"), "sync", output)
        self.assert_p1_mapped(sync)

        flush = self.make_case("target-flush-fail", fail_flush=True)
        _, output = self.run_target(flush)
        report = parse_report(output)
        self.assertEqual(report.get("WRITE_RC"), "1", output)
        self.assertEqual(report.get("STEP"), "flushbufs", output)
        self.assert_p1_mapped(flush)
        print("PASS target sync and flushbufs faults end H3 with no WRITE-OK")

    def test_target_corrupt_range_halts_verification(self):
        fixture = self.make_case("target-range")
        result, output = self.run_target(fixture)
        self.assertEqual(parse_report(output).get("WRITE_RC"), "0", output)
        self.assert_p1_mapped(fixture)
        bmap = fixture["work"] / "bad.bmap"
        bmap.write_text(self.bad_bmap)
        driver = fixture["case"] / "verify.sh"
        driver_script(driver, fixture["url"], fixture["p1"], fixture["work"], verify_bmap=bmap)
        _, output = self.run_target(fixture, driver=driver)
        report = parse_report(output)
        self.assertEqual(report.get("VERIFY_RC"), "1", output)
        self.assertEqual(report.get("STEP"), "range", output)
        self.assert_p1_mapped(fixture)
        print("PASS target verify_p1 rejects a corrupt range with H3 step=range")


def functools_handler(directory):
    import functools
    return functools.partial(QuietHandler, directory=str(directory))


if __name__ == "__main__":
    unittest.main()
