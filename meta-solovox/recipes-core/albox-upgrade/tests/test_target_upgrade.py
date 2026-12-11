#!/usr/bin/env python3
"""Run the real duo updater with packaged target BusyBox commands under qemu."""

import functools
import gzip
import hashlib
import http.server
import os
import pathlib
import re
import shutil
import signal
import subprocess
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[4]
FILES = ROOT / "meta-solovox/recipes-core/albox-upgrade/files"
COMMON = ROOT / "meta-solovox/recipes-core/albox-common-writer/files"
UPGRADE = FILES / "albox-upgrade"
LIB = COMMON / "albox-writer-lib.sh"
STREAM_SRC = COMMON / "albox-flash-stream.c"
INITRAMFS = ROOT / "tmp/deploy/images/solovox-z8pro/albox-flash-initramfs-solovox-z8pro.cpio.gz"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T586-target-upgrade")

IMAGE_SIZE = 4 * 1024 * 1024
BLOCK = 4096
RANGES = ((0, 0), (128, 128), (900, 900))
CID = "1234567890abcdef1234567890abcdef"
OTHER_CID = "fedcba0987654321fedcba0987654321"
BOOT_UUID = "b0070000-0000-4000-8000-000000000001"
A_UUID = "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90"
B_UUID = "b0000000-0000-4000-8000-000000000002"
DATA_UUID = "d0000000-0000-4000-8000-000000000004"
STAMP = "20261201020000"
PREV_STAMP = "20261101000000"
STALE_STAMP = "20261001000000"
BOOT_BYTES = 536870912
SLOT_BYTES = 2147483648
DATA_BYTES = 268435456
DATA_START_SECTOR = 2048 + (BOOT_BYTES + 2 * SLOT_BYTES) // 512
DATA_MIN_SECTORS = DATA_BYTES // 512
DISK_SECTORS = DATA_START_SECTOR + DATA_MIN_SECTORS
P3_START_SECTOR = DATA_START_SECTOR - (SLOT_BYTES // 512)
PART_GEOMETRY = {
    "mmcblk0p1": (2048, BOOT_BYTES // 512),
    "mmcblk0p2": (2048 + BOOT_BYTES // 512, SLOT_BYTES // 512),
    "mmcblk0p3": (P3_START_SECTOR, SLOT_BYTES // 512),
    "mmcblk0p4": (DATA_START_SECTOR, DATA_MIN_SECTORS),
}
GROWN_DISK_SECTORS = 67108864
COMMANDS = (
    "awk", "cat", "cmp", "cp", "dd", "df", "du", "find", "grep", "gunzip",
    "mkdir", "mv", "od", "readlink", "rm", "sed", "sha256sum", "stat",
    "sync", "tr", "wget",
)

SELECTOR = """DEFAULT bsp-{active}
TIMEOUT 30

LABEL bsp-A
  LINUX /boot/vmlinuz-6.18.53-ophub
  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
  APPEND root=PARTUUID=abcd1234-02 rw rootfstype=ext4 rootwait console=ttyS0,115200

LABEL bsp-B
  LINUX /boot/vmlinuz-6.18.53-ophub
  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
  APPEND root=PARTUUID=abcd1234-03 rw rootfstype=ext4 rootwait console=ttyS0,115200
"""


def selector_text(active, staged=False):
    text = SELECTOR.format(active=active)
    if not staged:
        return text
    prefix = "/slots/%s/%s/boot" % (active, PREV_STAMP)
    lines = []
    in_active = False
    for line in text.splitlines(keepends=True):
        if line.startswith("LABEL "):
            in_active = line.strip() == "LABEL bsp-%s" % active
        elif in_active and re.match(r"  (?:LINUX|FDT|INITRD) /boot/", line):
            line = line.replace(" /boot/", " " + prefix + "/")
        lines.append(line)
    return "".join(lines)


def inactive_selector(slot, initrd=True, append_mode="ro"):
    other = "B" if slot == "A" else "A"
    target_uuid = "abcd1234-0%s" % ("2" if slot == "A" else "3")
    other_uuid = "abcd1234-0%s" % ("3" if slot == "A" else "2")
    initrd_line = "  INITRD /boot/albox-mp-initramfs.cpio.gz\n" if initrd else ""
    return """DEFAULT bsp-%s
TIMEOUT 30

LABEL bsp-%s
  LINUX /boot/vmlinuz-6.18.53-ophub
  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
  APPEND root=PARTUUID=%s rw rootfstype=ext4 rootwait console=ttyS0,115200

LABEL bsp-%s
  LINUX /boot/vmlinuz-6.18.53-ophub
  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
%s  APPEND root=PARTUUID=%s %s rootfstype=ext4 rootwait console=ttyS0,115200
""" % (other, other, other_uuid, slot, initrd_line, target_uuid, append_mode)


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def block_bytes(first):
    return ("T586-BLOCK-%04d-" % first).encode().ljust(BLOCK, b"t")


def bmap_text(checksums):
    zeros = "0" * 64
    lines = "".join(
        '    <Range chksum="%s"> %d-%d </Range>\n' % (checksums[index], first, last)
        for index, (first, last) in enumerate(RANGES)
    )
    body = (
        '<?xml version="1.0" ?>\n'
        '<bmap version="2.0">\n'
        "  <ImageSize> %d </ImageSize>\n" % IMAGE_SIZE
        + "  <BlockSize> %d </BlockSize>\n" % BLOCK
        + "  <BlocksCount> %d </BlocksCount>\n" % (IMAGE_SIZE // BLOCK)
        + "  <MappedBlocksCount> %d </MappedBlocksCount>\n" % len(RANGES)
        + "  <ChecksumType> sha256 </ChecksumType>\n"
        + "  <BmapFileChecksum> %s </BmapFileChecksum>\n" % zeros
        + "  <BlockMap>\n" + lines + "  </BlockMap>\n</bmap>\n"
    )
    return body.replace(zeros, hashlib.sha256(body.encode()).hexdigest(), 1)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        return


class TargetUpgradeTest(unittest.TestCase):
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
        archive = gzip.open(INITRAMFS, "rb").read()
        extract = subprocess.run(
            ["cpio", "-idmu", "--quiet", "--no-absolute-filenames",
             "bin/*", "sbin/*", "usr/*", "lib/*"],
            input=archive, cwd=cls.root, capture_output=True,
        )
        assert extract.returncode == 0, extract.stderr.decode(errors="replace")
        entries = set(subprocess.run(
            ["cpio", "-it"], input=archive, capture_output=True, check=True
        ).stdout.decode(errors="replace").splitlines())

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
            raise AssertionError("packaged command missing from initramfs: %s" % command)

        cls.busybox = cls.root / "bin/busybox.nosuid"
        cls.stream_bin = SCRATCH / "albox-flash-stream"
        subprocess.run(
            [cls.aarch64_gcc, "-O2", "-static", "-Wall", "-Wextra", "-Werror",
             str(STREAM_SRC), "-o", str(cls.stream_bin)],
            check=True,
        )
        cls.wrappers = SCRATCH / "wrappers"
        cls.wrappers.mkdir()
        for command in COMMANDS:
            executable, applet = resolve(command)
            args = "%s -L %s %s" % (cls.qemu, cls.root, executable)
            if applet:
                args += " " + applet
            wrapper = cls.wrappers / command
            write(wrapper, "#!/bin/sh\nexec %s \"$@\"\n" % args)
            wrapper.chmod(0o755)

        payload = bytearray(IMAGE_SIZE)
        checksums = []
        for first, last in RANGES:
            data = block_bytes(first) * (last - first + 1)
            payload[first * BLOCK:(last + 1) * BLOCK] = data
            checksums.append(hashlib.sha256(data).hexdigest())
        cls.mapped_bytes = len(RANGES) * BLOCK
        cls.serve_root = SCRATCH / "serve"
        cls.serve_root.mkdir()
        with gzip.open(cls.serve_root / "image.gz", "wb") as out:
            out.write(payload)
        (cls.serve_root / "image.rootfs.bmap").write_text(bmap_text(checksums))
        cls.server = QuietServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(cls.serve_root)))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d/" % cls.server.server_address[1]
        cls.urls = {
            "A": base + "albox-image-simple-graphics-solovox-z8pro-duo-rootfs-A-%s.rootfs.gz" % STAMP,
            "B": base + "albox-image-simple-graphics-solovox-z8pro-duo-rootfs-B-%s.rootfs.gz" % STAMP,
            "single": base + "albox-image-simple-graphics-solovox-z8pro-single-%s.rootfs.gz" % STAMP,
        }
        for slot in ("A", "B"):
            (cls.serve_root / cls.urls[slot].rsplit("/", 1)[1]).write_bytes(
                (cls.serve_root / "image.gz").read_bytes()
            )
        (cls.serve_root / cls.urls["single"].rsplit("/", 1)[1]).write_bytes(
            (cls.serve_root / "image.gz").read_bytes()
        )
        for slot in ("A", "B"):
            name = cls.urls[slot].rsplit("/", 1)[1].replace(".rootfs.gz", ".rootfs.bmap")
            (cls.serve_root / name).write_text(bmap_text(checksums))

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "server"):
            cls.server.shutdown()
        shutil.rmtree(SCRATCH, ignore_errors=True)

    def make_case(self, name, active="A", url=None, fail_selector=False, late_mount=None, **options):
        case = SCRATCH / name
        shutil.rmtree(case, ignore_errors=True)
        for directory in (
            case / "bin", case / "work", case / "active/etc", case / "inactive/etc",
            case / "inactive/boot/dtbs/allwinner", case / "inactive/boot/extlinux", case / "p1/extlinux",
            case / "p1/boot/vmlinuz", case / "p1/boot/dtbs/allwinner",
            case / "sys/block/mmcblk0/device", case / "sys/block/mmcblk1/device",
            case / "sys/block/mmcblk1boot0/device", case / "sys/block/mmcblk1boot1/device",
            case / "sys/block/mmcblk0/mmcblk0p1", case / "sys/block/mmcblk0/mmcblk0p2",
            case / "sys/block/mmcblk0/mmcblk0p3", case / "sys/block/mmcblk0/mmcblk0p4",
            case / "dev",
        ):
            directory.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, case, ignore_errors=True)

        inactive = "B" if active == "A" else "A"
        root_part = "2" if active == "A" else "3"
        inactive_part = "3" if active == "A" else "2"
        with open(case / "dev/mmcblk0", "wb") as disk:
            disk.truncate(8192)
            disk.seek(440)
            disk.write(bytes((0x34, 0x12, 0xCD, 0xAB)))
        for part in ("p1", "p2", "p3", "p4"):
            with open(case / ("dev/mmcblk0" + part), "wb") as target:
                target.truncate(8192)
        for path, content in (
            (case / "sys/block/mmcblk0/device/cid", CID + "\n"),
            (case / "sys/block/mmcblk1/device/cid", OTHER_CID + "\n"),
            (case / "active/etc/albox-rootfs-layout", "duo\n"),
            (case / "active/etc/albox-build", STAMP + "\n"),
            (case / "inactive/etc/albox-rootfs-layout", "duo\n"),
            (case / "inactive/etc/albox-build", STAMP + "\n"),
            (case / "inactive/etc/fstab", "/dev/root / ext4 ro 0 1\n"),
            (case / "inactive/boot/vmlinuz-6.18.53-ophub", "kernel-%s\n" % inactive),
            (case / "inactive/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "dtb-%s\n" % inactive),
            (case / "inactive/boot/albox-mp-initramfs.cpio.gz", "initramfs-%s\n" % inactive),
            (case / "inactive/boot/albox-slot-boot.env",
             "albox_kernel=/boot/vmlinuz-6.18.53-ophub\n"
             "albox_fdt=/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n"
             + ("" if options.get("no_initrd") else "albox_initrd=/boot/albox-mp-initramfs.cpio.gz\n")
             + "albox_bootargs_tail=console=ttyS0,115200 rootwait\n"),
            (case / "p1/boot.scr", "boot-scr\n"),
            (case / "p1/albox-slot", "albox_slot=%s\n" % active),
            (case / "p1/boot/vmlinuz-6.18.53-ophub", "kernel-%s\n" % active),
            (case / "p1/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "dtb-%s\n" % active),
            (case / "proc/mounts", "LABEL=rootfs / ext4 rw 0 0\n"),
        ):
            write(path, content)

        lower = case / "lower"
        if options.get("overlay"):
            lower.mkdir(parents=True, exist_ok=True)
            (lower / "etc").mkdir(parents=True, exist_ok=True)
            lower_id = options.get("lower_id", "duo-" + "a" * 64)
            write(lower / "etc/albox-mp-lower-id", lower_id + "\n")
            write(case / "inactive/etc/albox-mp-lower-id", options.get("inactive_lower_id", "duo-" + "a" * 64) + "\n")
            write(case / "proc/cmdline", "root=PARTUUID=abcd1234-0%s rw console=ttyS0,115200\n" % root_part)
            lower_opts = options.get("lower_opts", "ro,noload,relatime")
            super_opts = options.get("lower_super_opts", "ro,data=ordered")
            root_lowerdir = options.get("root_lowerdir", "/oldroot")
            mountinfo = (
                "36 25 0:31 / / rw,relatime - overlay overlay rw,lowerdir=%s,upperdir=/data/overlay/upper,"
                "workdir=/data/overlay/work,uuid=on\n" % root_lowerdir
            )
            if options.get("foreign_lower_mount"):
                mountinfo += "39 25 0:34 / /unrelated ro,noload - ext4 /dev/mmcblk0p4 ro\n"
            if not options.get("no_lower"):
                mountinfo += "37 25 0:32 / %s %s - ext4 /dev/mmcblk0p%s %s\n" % (
                    lower, lower_opts, options.get("lower_part", root_part), super_opts)
                if options.get("duplicate_lower"):
                    mountinfo += "38 25 0:33 / %s %s - ext4 /dev/mmcblk0p4 %s\n" % (
                        lower, lower_opts, super_opts)
            write(case / "proc/self/mountinfo", mountinfo)

        if options.get("staged_active"):
            active_boot = case / ("p1/slots/%s/%s/boot" % (active, PREV_STAMP))
            write(active_boot / "vmlinuz-6.18.53-ophub", "kernel-active-staged\n")
            write(active_boot / "dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "dtb-active-staged\n")
        if options.get("stale_inactive"):
            stale_boot = case / ("p1/slots/%s/%s/boot" % (inactive, STALE_STAMP))
            write(stale_boot / "vmlinuz-6.18.53-ophub", "kernel-stale\n")
            write(stale_boot / "dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "dtb-stale\n")

        geometry = {name: tuple(values) for name, values in PART_GEOMETRY.items()}
        disk_sectors = options.get("disk_sectors", DISK_SECTORS)
        if options.get("grown_data"):
            disk_sectors = GROWN_DISK_SECTORS
            geometry["mmcblk0p4"] = (DATA_START_SECTOR, GROWN_DISK_SECTORS - DATA_START_SECTOR)
        for name, key in (("data_start", 0), ("data_sectors", 1)):
            if name in options:
                start, size = geometry["mmcblk0p4"]
                values = [start, size]
                values[key] = options[name]
                geometry["mmcblk0p4"] = tuple(values)
        if "p3_sectors" in options:
            start, _ = geometry["mmcblk0p3"]
            geometry["mmcblk0p3"] = (start, options["p3_sectors"])
        if options.get("missing_data"):
            shutil.rmtree(case / "sys/block/mmcblk0/mmcblk0p4")
        write(case / "sys/block/mmcblk0/size", "%d\n" % disk_sectors)
        for name, (start, size) in geometry.items():
            directory = case / "sys/block/mmcblk0" / name
            if not directory.is_dir():
                continue
            write(directory / "start", "%d\n" % start)
            write(directory / "size", "%d\n" % size)

        wrappers = {
            "findmnt": """#!/bin/sh
printf 'findmnt %s\\n' "$*" >> "$ALBOX_TRACE"
[ "$*" = "-no SOURCE /" ] || exit 1
if [ "${T586_ROOT_OVERLAY:-0}" = 1 ]; then
  printf 'overlay\\n'
else
  printf '/dev/mmcblk0p%s\\n' "$T586_ROOT_PART"
fi
""",
            "blkid": """#!/bin/sh
printf 'blkid %s\\n' "$*" >> "$ALBOX_TRACE"
target=
want_key=0
for arg in "$@"; do
  [ "$want_key" = 0 ] || { key=$arg; want_key=0; continue; }
  [ "$arg" = -s ] && want_key=1
  case "$arg" in *mmcblk*p[1-4]) target=${arg##*/} ;; esac
done
case "$key:$target" in
  TYPE:mmcblk0p1|TYPE:mmcblk0p2|TYPE:mmcblk0p3) printf 'ext4\\n' ;;
  TYPE:mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf 'ext4\\n' ;;
  PARTUUID:mmcblk0p1) printf 'abcd1234-01\\n' ;;
  PARTUUID:mmcblk0p2) printf 'abcd1234-02\\n' ;;
  PARTUUID:mmcblk0p3) printf 'abcd1234-03\\n' ;;
  PARTUUID:mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf 'abcd1234-04\\n' ;;
  LABEL:mmcblk0p1) printf 'boot\\n' ;;
  LABEL:mmcblk0p2) printf 'rootfs-A\\n' ;;
  LABEL:mmcblk0p3) printf 'rootfs-B\\n' ;;
  LABEL:mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf '%s\\n' "${T586_P4_LABEL:-data}" ;;
  UUID:mmcblk0p1) printf '%s\\n' "$T586_BOOT_UUID" ;;
  UUID:mmcblk0p2) printf '%s\\n' "$T586_A_UUID" ;;
  UUID:mmcblk0p3) printf '%s\\n' "$T586_B_UUID" ;;
  UUID:mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf '%s\\n' "$T586_DATA_UUID" ;;
esac
exit 0
""",
            "tune2fs": """#!/bin/sh
printf 'tune2fs %s\\n' "$*" >> "$ALBOX_TRACE"
exit 0
""",
            "blockdev": """#!/bin/sh
printf 'blockdev %s\\n' "$*" >> "$ALBOX_TRACE"
[ "$1" != --getsize64 ] || case "$*" in
  *mmcblk0p1) printf '%s\\n' "$T586_BOOT_SIZE" ;;
  *mmcblk0p2|*mmcblk0p3) printf '%s\\n' "$T586_SLOT_SIZE" ;;
  *mmcblk0p4)
    [ "${T586_MISSING_P4:-0}" = 1 ] && exit 1
    printf '%s\\n' "$T586_DATA_SIZE"
    ;;
  *) printf '%s\\n' "$T586_SLOT_SIZE" ;;
esac
exit 0
""",
            "mount": """#!/bin/sh
printf 'mount %s\\n' "$*" >> "$ALBOX_TRACE"
options=
src=
dst=
while [ "$#" -gt 0 ]; do
  case "$1" in
    -t) shift 2 ;;
    -o) options=$2; shift 2 ;;
    -*) shift ;;
    *)
      if [ -z "$src" ]; then src=$1; else dst=$1; fi
      shift
      ;;
  esac
done
case ",$options," in
  *",rw,"*)
    printf '/dev/mmcblk0p1 %s ext4 rw 0 0\\n' "$ALBOX_P1_MNT" >> "$ALBOX_MOUNTS"
    ;;
  *",ro,"*)
    while read -r mounted_source mounted_point mounted_type mounted_options rest; do
      [ "$mounted_source" = "$src" ] || continue
      case ",${mounted_options}," in
        *,rw,*)
          printf 'mount: mounting %s on %s failed: Resource busy\\n' "$src" "$dst" >&2
          exit 32
          ;;
      esac
    done < "$ALBOX_MOUNTS"
    if [ "$dst" = "$ALBOX_INACTIVE_MNT" ]; then
      printf '%s %s ext4 %s 0 0\\n' "$ALBOX_DEV/mmcblk0p$T586_INACTIVE_PART" "$ALBOX_INACTIVE_MNT" "$options" >> "$ALBOX_MOUNTS"
      [ -z "${T586_LATE_MOUNT:-}" ] || printf '%s /mnt/late ext4 ro 0 0\\n' "$T586_LATE_MOUNT" >> "$ALBOX_MOUNTS"
      [ -z "${T586_MOUNT_LINES:-}" ] || printf '%s\\n' "$T586_MOUNT_LINES" >> "$ALBOX_MOUNTS"
    fi
    ;;
esac
exit 0
""",
            "umount": """#!/bin/sh
printf 'umount %s\\n' "$*" >> "$ALBOX_TRACE"
for target in "$@"; do
  case "$target" in
    */*) grep -v " $target " "$ALBOX_MOUNTS" > "$ALBOX_MOUNTS.new" && mv "$ALBOX_MOUNTS.new" "$ALBOX_MOUNTS" ;;
  esac
done
exit 0
""",
            "reboot": """#!/bin/sh
printf 'reboot %s\\n' "$*" >> "$ALBOX_TRACE"
exit 0
""",
            "albox-flash-stream": """#!/bin/sh
printf 'target-writer %%s\\n' "$*" >> "$ALBOX_TRACE"
exec %s -L %s %s "$@"
""" % (self.qemu, self.root, self.stream_bin),
            "mv": """#!/bin/sh
printf 'mv %%s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T586_FAIL_SELECTOR_MV:-0}" = 0 ] || case "$*" in
  *albox-slot*) exit 1 ;;
esac
exec %s -L %s %s mv "$@"
""" % (self.qemu, self.root, self.busybox),
        }
        for name, body in wrappers.items():
            wrapper = case / "bin" / name
            write(wrapper, body)
            wrapper.chmod(0o755)

        env = os.environ.copy()
        env.update({
            "PATH": "%s:%s:/usr/bin:/bin" % (case / "bin", self.wrappers),
            "ALBOX_TRACE": str(case / "trace"),
            "ALBOX_LIB": str(LIB),
            "ALBOX_STREAM_HELPER": str(case / "bin/albox-flash-stream"),
            "ALBOX_SYSFS": str(case / "sys"),
            "ALBOX_PROC": str(case / "proc"),
            "ALBOX_MOUNTINFO": str(case / "proc/self/mountinfo"),
            "ALBOX_LOWER_MNT": str(lower),
            "T586_ROOT_OVERLAY": "1" if options.get("overlay") else "0",
            "ALBOX_DEV": str(case / "dev"),
            "ALBOX_MOUNTS": str(case / "proc/mounts"),
            "ALBOX_ACTIVE_ETC": str(case / "active/etc"),
            "ALBOX_LAYOUT_FILE": str(case / "active/etc/albox-rootfs-layout"),
            "ALBOX_INACTIVE_MNT": str(case / "inactive"),
            "ALBOX_P1_MNT": str(case / "p1"),
            "ALBOX_TMP": str(case / "work"),
            "ALBOX_IMAGE_SIZE": str(IMAGE_SIZE),
            "ALBOX_SLOT_SIZE_FILE": str(case / "no-slot-size"),
            "ALBOX_PROGRESS_INTERVAL": "0.1",
            "T586_ROOT_PART": root_part,
            "T586_INACTIVE_PART": inactive_part,
            "T586_BOOT_UUID": BOOT_UUID,
            "T586_A_UUID": A_UUID,
            "T586_B_UUID": B_UUID,
            "T586_DATA_UUID": DATA_UUID,
            "T586_BOOT_SIZE": str(options.get("boot_size", BOOT_BYTES)),
            "T586_SLOT_SIZE": str(SLOT_BYTES),
            "T586_DATA_SIZE": str(options.get(
                "data_size",
                (GROWN_DISK_SECTORS - DATA_START_SECTOR) * 512 if options.get("grown_data") else DATA_BYTES,
            )),
            "T586_LATE_MOUNT": late_mount or "",
            "T586_MOUNT_LINES": "",
            "T586_FAIL_SELECTOR_MV": "1" if fail_selector else "0",
            "T586_P4_LABEL": options.get("p4_label", "data"),
            "T586_MISSING_P4": "1" if options.get("missing_data") else "0",
        })
        return {
            "case": case, "env": env, "active": active, "inactive": inactive,
            "url": url or self.urls[inactive], "selector": case / "p1/albox-slot",
            "active_dev": case / ("dev/mmcblk0p" + root_part),
            "data_dev": case / "dev/mmcblk0p4",
        }

    def run_upgrade(self, fixture, *args, timeout=120):
        proc = subprocess.Popen(
            [self.qemu, "-L", str(self.root), str(self.busybox), "sh", str(UPGRADE), fixture["url"], *args],
            cwd=str(self.root), env=fixture["env"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
            raise AssertionError("target upgrade timed out: %s" % (stdout + stderr))
        return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)

    def trace(self, fixture):
        path = fixture["case"] / "trace"
        return path.read_text().splitlines() if path.exists() else []

    def state(self, fixture):
        state = {
            "selector": fixture["selector"].read_bytes(),
            "active": fixture["active_dev"].read_bytes(),
            "data": fixture["data_dev"].read_bytes(),
        }
        lower_id = fixture["case"] / "lower/etc/albox-mp-lower-id"
        if lower_id.exists():
            state["lower_id"] = lower_id.read_bytes()
        return state

    def test_target_busybox_upgrade_selects_inactive_slot(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("target-upgrade-" + active, active=active)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertIn("REBOOT-REQUEST", output)
                selector = fixture["selector"].read_text()
                self.assertEqual(selector, "albox_slot=%s\n" % fixture["inactive"], output)
                self.assertFalse(any("stage" in line or "cp " in line or "prune" in line for line in self.trace(fixture)))
                lines = "\n".join(self.trace(fixture))
                self.assertIn("target-writer ", lines)
                self.assertIn("findmnt -no SOURCE /", lines)
                self.assertIn("reboot ", lines)
                self.assertEqual(self.state(fixture)["active"], before["active"])
                self.assertEqual(self.state(fixture)["data"], before["data"])
        print("TARGET-UPGRADE A->B/B->A: qemu BusyBox, compiled writer, albox-slot inactive, reboot after success")

    def test_target_busybox_new_image_selector_drives_initrd_transition(self):
        for active in ("A", "B"):
            for initrd in (True, False):
                with self.subTest(active=active, initrd=initrd):
                    fixture = self.make_case("target-selector-%s-%s" % (active, initrd), active=active, no_initrd=(not initrd))
                    result = self.run_upgrade(fixture)
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 0, output)
                    self.assertIn("UPGRADE-OK active=%s selected=%s" % (
                        active, fixture["inactive"]), output)
                    self.assertEqual(fixture["selector"].read_text(), "albox_slot=%s\n" % fixture["inactive"])
        print("TARGET-UPGRADE new-image selector drives INITRD/APPEND under qemu BusyBox")

    def test_target_busybox_rejects_wrong_layout_payload_and_slot(self):
        scenarios = (
            ("unsafe-url", {"url": "http://127.0.0.1:8080/../evil.rootfs.gz"}, "unsafe HTTP URL"),
            ("legacy-p1-128", {"boot_size": 128 * 1024 * 1024}, "full bmaptool reflash"),
        )
        for name, options, message in scenarios:
            with self.subTest(name=name):
                fixture = self.make_case("target-refuse-" + name, **options)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertRegex(output, message)
                self.assertNotIn("target-writer ", "\n".join(self.trace(fixture)))
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertEqual(self.state(fixture), before)
        print("TARGET-UPGRADE refusals: wrong layout and slot rejected before writer under qemu")

    def test_target_busybox_selection_fault_leaves_selector_and_protected_bytes(self):
        fixture = self.make_case("target-select-fault", fail_selector=True)
        before = self.state(fixture)
        result = self.run_upgrade(fixture)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("selector rename failed", output)
        self.assertNotIn("REBOOT-REQUEST", output)
        self.assertNotIn("UPGRADE-OK", output)
        self.assertEqual(self.state(fixture), before)
        print("TARGET-UPGRADE selection fault: qemu BusyBox leaves selector, active slot and p4 unchanged")

    def test_target_busybox_inactive_ro_mount_stages_consistent_boot_assets(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("target-ro-stage-" + active, active=active)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertNotIn("staged boot asset differs", output)
                inactive_dev = "%s/mmcblk0p%s" % (
                    fixture["env"]["ALBOX_DEV"], "2" if fixture["inactive"] == "A" else "3")
                self.assertIn("mount -t ext4 -o ro %s %s" % (
                    inactive_dev, fixture["env"]["ALBOX_INACTIVE_MNT"]), "\n".join(self.trace(fixture)))
                self.assertEqual(fixture["selector"].read_text(), "albox_slot=%s\n" % fixture["inactive"])
                self.assertEqual(self.state(fixture)["active"], before["active"])
                self.assertEqual(self.state(fixture)["data"], before["data"])
        print("TARGET-UPGRADE ro inactive mount validates boot assets without staging under qemu BusyBox")

    def test_target_busybox_final_preflight_sees_own_mount_and_external_mount(self):
        fixture = self.make_case("target-late-mount", late_mount="PARTUUID=abcd1234-03")
        before = self.state(fixture)
        result = self.run_upgrade(fixture)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("inactive slot is mounted", output)
        self.assertNotIn("REBOOT-REQUEST", output)
        self.assertEqual(self.state(fixture), before)
        self.assertIn("mount -t ext4 -o ro ", "\n".join(self.trace(fixture)))
        mounts = (fixture["case"] / "proc/mounts").read_text()
        self.assertIn("PARTUUID=abcd1234-03", mounts)
        print("TARGET-UPGRADE preflight: owned ro mount allowed, late external mount rejected")

    def test_target_busybox_rejects_foreign_same_basename_source_at_inactive_path(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("target-foreign-basename-" + active, active=active)
                inactive = fixture["case"] / ("dev/mmcblk0p%s" % ("3" if active == "A" else "2"))
                foreign = fixture["case"] / "foreign" / inactive.name
                write(foreign, b"FOREIGN-DEVICE")
                self.assertEqual(foreign.name, inactive.name)
                self.assertNotEqual(os.path.realpath(foreign), os.path.realpath(inactive))
                fixture["env"]["T586_MOUNT_LINES"] = "%s %s ext4 ro,noload 0 0" % (
                    foreign, fixture["env"]["ALBOX_INACTIVE_MNT"])
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("inactive slot is mounted", output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertEqual(self.state(fixture), before)
        print("TARGET-UPGRADE foreign same-basename ro,noload source rejected for A and B under qemu")

    def assert_no_cid_noise(self, output):
        self.assertNotIn("can't open", output)
        self.assertNotIn("cannot open", output)

    def test_target_busybox_cid_discovery_ignores_boot_devices_without_cid(self):
        fixture = self.make_case("target-boot-cid")
        result = self.run_upgrade(fixture, "--test")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("TEST active=", output)
        self.assert_no_cid_noise(output)
        self.assertNotIn("target-writer ", "\n".join(self.trace(fixture)))
        print("TARGET-UPGRADE CID discovery: mmcblk1boot0/1 without cid print no open errors")

    def test_target_busybox_status_and_test_when_p1_mounted_rw_elsewhere(self):
        fixture = self.make_case("target-p1-rw-status")
        boot_mnt = fixture["case"] / "boot"
        write(boot_mnt / "boot.scr", "boot-scr\n")
        write(boot_mnt / "albox-slot", "albox_slot=A\n")
        fixture["env"]["ALBOX_BOOT_MOUNT_ROOT"] = str(boot_mnt)
        p1 = "%s/mmcblk0p1" % fixture["env"]["ALBOX_DEV"]
        line = "%s %s ext4 rw,relatime 0 0\n" % (p1, boot_mnt)
        with open(fixture["env"]["ALBOX_MOUNTS"], "a") as mounts:
            mounts.write(line)

        url = fixture["url"]
        fixture["url"] = ""
        result = self.run_upgrade(fixture, "--status")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("state=selected-A", output)
        self.assertNotIn("Resource busy", output)
        self.assertNotIn("p1 mount failed", output)
        trace = "\n".join(self.trace(fixture))
        self.assertNotIn("mount -t ext4 -o ro,noload %s" % p1, trace)
        self.assertNotIn("umount %s" % boot_mnt, trace)
        self.assertIn(line, (fixture["case"] / "proc/mounts").read_text())
        print("TARGET-UPGRADE p1 rw mounted elsewhere: --status reuses %s under qemu" % boot_mnt)

        fixture["url"] = url
        test_result = self.run_upgrade(fixture, "--test")
        test_output = test_result.stdout + test_result.stderr
        self.assertEqual(test_result.returncode, 0, test_output)
        self.assertIn("TEST active=A inactive=B", test_output)
        self.assertNotIn("Resource busy", test_output)
        self.assertIn(line, (fixture["case"] / "proc/mounts").read_text())
        print("TARGET-UPGRADE p1 rw mounted elsewhere: --test does not mount p1 under qemu")

    def test_target_busybox_grown_data_test_and_upgrade(self):
        fixture = self.make_case("target-grown-test", grown_data=True)
        result = self.run_upgrade(fixture, "--test")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("TEST active=%s inactive=%s" % (fixture["active"], fixture["inactive"]), output)
        self.assert_no_cid_noise(output)
        self.assertNotIn("target-writer ", "\n".join(self.trace(fixture)))
        print("TARGET-UPGRADE grown p4 --test: accepted, no writer call")

        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("target-grown-%s" % active, active=active, grown_data=True)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertIn("REBOOT-REQUEST", output)
                self.assertEqual(
                    fixture["selector"].read_text(),
                    "albox_slot=%s\n" % fixture["inactive"],
                    output,
                )
                self.assertEqual(self.state(fixture)["active"], before["active"])
                self.assertEqual(self.state(fixture)["data"], before["data"])
                self.assertIn("target-writer ", "\n".join(self.trace(fixture)))
                self.assert_no_cid_noise(output)
                print("TARGET-UPGRADE grown p4 live %s->%s: data untouched, selector switched" % (
                    active, fixture["inactive"]))

    def test_target_busybox_grown_data_refusals_happen_before_write(self):
        overrun_sectors = GROWN_DISK_SECTORS - DATA_START_SECTOR + 8
        scenarios = (
            ("moved-start", {"data_start": DATA_START_SECTOR + 512}, "data start mismatch"),
            ("undersize", {"data_sectors": DATA_MIN_SECTORS - 1, "data_size": DATA_BYTES - 512}, "size too small"),
            ("overrun", {"data_sectors": overrun_sectors, "data_size": overrun_sectors * 512}, "data partition exceeds disk"),
            ("p3-overlap", {"p3_sectors": DATA_START_SECTOR - P3_START_SECTOR + 1}, "data partition overlaps rootfs-B"),
            ("missing-p4", {"missing_data": 1}, "cannot read size"),
        )
        for name, options, message in scenarios:
            with self.subTest(name=name):
                fixture = self.make_case("target-grown-refuse-" + name, grown_data=True, **options)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(message, output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertNotIn("target-writer ", "\n".join(self.trace(fixture)))
                self.assertEqual(self.state(fixture), before)
                self.assert_no_cid_noise(output)
                print("TARGET-UPGRADE grown p4 refusal %s: %s, no write or selector change" % (name, message))

    def test_target_busybox_pre_flip_fault_leaves_p1_unchanged(self):
        fixture = self.make_case("target-pre-flip-fault", active="A")
        p1_before = {
            str(p.relative_to(fixture["case"] / "p1")): p.read_bytes()
            for p in sorted((fixture["case"] / "p1").rglob("*")) if p.is_file()
        }
        (fixture["case"] / "inactive/boot/albox-slot-boot.env").unlink()
        result = self.run_upgrade(fixture)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("inactive boot metadata is missing", output)
        p1_after = {
            str(p.relative_to(fixture["case"] / "p1")): p.read_bytes()
            for p in sorted((fixture["case"] / "p1").rglob("*")) if p.is_file()
        }
        self.assertEqual(p1_before, p1_after)
        print("TARGET-UPGRADE pre-flip fault leaves all p1 files byte-identical under BusyBox")

    def test_target_busybox_legacy_p1_refused_before_write(self):
        fixture = self.make_case("target-legacy-p1", active="A")
        (fixture["case"] / "p1/boot.scr").unlink()
        (fixture["case"] / "p1/albox-slot").unlink()
        write(fixture["case"] / "p1/extlinux/extlinux.conf", selector_text("A"))
        fixture["selector"] = fixture["case"] / "p1/extlinux/extlinux.conf"
        before = self.state(fixture)
        result = self.run_upgrade(fixture)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("full-card reflash", output)
        self.assertEqual(self.state(fixture), before)
        self.assertFalse(any("target-writer" in line for line in self.trace(fixture)))
        print("TARGET-UPGRADE legacy p1 refused before write under BusyBox")

    def _install_wget_trace_wrapper(self, fixture):
        wget_wrapper = fixture["case"] / "bin" / "wget"
        wget_wrapper.write_text(
            "#!/bin/sh\n"
            "printf 'wget %%s\\n' \"$*\" >> \"$ALBOX_TRACE\"\n"
            "exec \"%s\" \"$@\"\n" % (self.wrappers / "wget")
        )
        wget_wrapper.chmod(0o755)

    def test_target_busybox_stale_selector_refused_before_write(self):
        control = self.make_case("target-stale-selector-control", active="A")
        self._install_wget_trace_wrapper(control)
        control_result = self.run_upgrade(control, "--test")
        control_output = control_result.stdout + control_result.stderr
        self.assertEqual(control_result.returncode, 0, control_output)
        self.assertTrue(any(line.startswith("wget ") for line in self.trace(control)))

        for active in ("A", "B"):
            with self.subTest(active=active):
                stale = "B" if active == "A" else "A"
                fixture = self.make_case("target-stale-selector-" + active, active=active)
                self._install_wget_trace_wrapper(fixture)
                write(fixture["selector"], "albox_slot=%s\n" % stale)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(
                    "p1 selector (%s) does not match active slot (%s)" % (stale, active),
                    output,
                )
                self.assertEqual(self.state(fixture), before)
                self.assertFalse(
                    any(
                        "target-writer " in line
                        or "wget " in line
                        or ("mv " in line and "albox-slot" in line)
                        or "reboot " in line
                        for line in self.trace(fixture)
                    )
                )
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
        print("TARGET-UPGRADE stale selector A/B: no fetch, write, rename or reboot under BusyBox")

    def test_target_busybox_invalid_metadata_refused_before_flip(self):
        scenarios = (
            (
                "missing-tail",
                "albox_kernel=/boot/vmlinuz-6.18.53-ophub\n"
                "albox_fdt=/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n",
            ),
            (
                "duplicate-key",
                "albox_kernel=/boot/vmlinuz-6.18.53-ophub\n"
                "albox_kernel=/boot/vmlinuz-6.18.53-ophub\n"
                "albox_fdt=/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n"
                "albox_bootargs_tail=console=ttyS0,115200\n",
            ),
            (
                "duplicate-tail",
                "albox_kernel=/boot/vmlinuz-6.18.53-ophub\n"
                "albox_fdt=/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n"
                "albox_bootargs_tail=console=ttyS0,115200\n"
                "albox_bootargs_tail=console=ttyS0,115200\n",
            ),
        )
        for active in ("A", "B"):
            for name, env_content in scenarios:
                with self.subTest(active=active, name=name):
                    fixture = self.make_case("target-invalid-meta-%s-%s" % (active, name), active=active)
                    write(fixture["case"] / "inactive/boot/albox-slot-boot.env", env_content)
                    before = self.state(fixture)
                    result = self.run_upgrade(fixture)
                    output = result.stdout + result.stderr
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertIn("invalid inactive /boot/albox-slot-boot.env", output)
                    self.assertEqual(self.state(fixture), before)
                    self.assertFalse(
                        any(
                            ("mv " in line and "albox-slot" in line) or "reboot " in line
                            for line in self.trace(fixture)
                        )
                    )
                    self.assertNotIn("UPGRADE-OK", output)
                    self.assertNotIn("REBOOT-REQUEST", output)
        print("TARGET-UPGRADE duplicate-key and missing-tail: refused before selector flip under BusyBox")

    def test_target_busybox_overlay_root_grown_p4(self):
        for active in ("A", "B"):
            with self.subTest(active=active, case="test"):
                fixture = self.make_case("target-overlay-test-" + active, active=active, grown_data=True, overlay=True)
                result = self.run_upgrade(fixture, "--test")
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("TEST active=%s inactive=%s" % (active, fixture["inactive"]), output)
                self.assertNotIn("target-writer ", "\n".join(self.trace(fixture)))
            with self.subTest(active=active, case="live"):
                fixture = self.make_case("target-overlay-live-" + active, active=active, grown_data=True, overlay=True)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertIn("REBOOT-REQUEST", output)
                self.assertEqual(
                    fixture["selector"].read_text(),
                    "albox_slot=%s\n" % fixture["inactive"],
                    output,
                )
                after = self.state(fixture)
                self.assertNotEqual(after["selector"], before["selector"])
                for key in ("active", "data", "lower_id"):
                    self.assertEqual(after[key], before[key])
                trace = "\n".join(self.trace(fixture))
                self.assertIn("findmnt -no SOURCE /", trace)
                self.assertIn("target-writer ", trace)
            with self.subTest(active=active, case="init-lowerdir"):
                fixture = self.make_case(
                    "target-overlay-init-lowerdir-" + active, active=active,
                    grown_data=True, overlay=True, root_lowerdir="/oldroot",
                )
                result = self.run_upgrade(fixture, "--test")
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("TEST active=%s inactive=%s" % (active, fixture["inactive"]), output)

        overrun_sectors = GROWN_DISK_SECTORS - DATA_START_SECTOR + 8
        scenarios = (
            ("lower-source", {"lower_part": "4"}, "root is not a duo slot"),
            ("lower-rw", {"lower_opts": "rw,noatime"}, "MP overlay has no read-only ext4 lower mount"),
            ("lower-duplicate", {"duplicate_lower": True}, "MP overlay has 2 read-only ext4 lower mounts"),
            ("root-lower-unrelated", {"root_lowerdir": "/unrelated"},
             "MP overlay root is not bound to the verified lower mount"),
            ("root-lower-foreign-device", {"root_lowerdir": "/unrelated", "foreign_lower_mount": True},
             "MP overlay root is not bound to the verified lower mount"),
            ("lower-id", {"lower_id": "B-" + "c" * 64}, "MP lower ID is not slot-neutral duo-<digest>"),
            ("data-start", {"data_start": DATA_START_SECTOR + 512}, "data start mismatch"),
            ("data-size", {"data_sectors": DATA_MIN_SECTORS - 1, "data_size": DATA_BYTES - 512}, "size too small"),
            ("data-overrun", {"data_sectors": overrun_sectors, "data_size": overrun_sectors * 512},
             "data partition exceeds disk"),
        )
        for name, options, message in scenarios:
            with self.subTest(name=name):
                fixture = self.make_case("target-overlay-refuse-" + name, grown_data=True, overlay=True, **options)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertRegex(output, message)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertNotIn("target-writer ", "\n".join(self.trace(fixture)))
                self.assertEqual(self.state(fixture), before)
        print("TARGET-UPGRADE overlay A->B/B->A grown p4; wrong lower and bad p4 refuse under BusyBox")


if __name__ == "__main__":
    unittest.main()
