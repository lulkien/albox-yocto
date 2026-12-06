#!/usr/bin/env python3
"""Target-BusyBox-shaped loop tests for the duo online inactive-slot updater."""

import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[4]
FILES = ROOT / "meta-solovox/recipes-core/albox-upgrade/files"
COMMON = ROOT / "meta-solovox/recipes-core/albox-common-writer/files"
UPGRADE = pathlib.Path(os.environ.get("ALBOX_UPGRADE_UNDER_TEST", str(FILES / "albox-upgrade")))
LIB = COMMON / "albox-writer-lib.sh"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T586-upgrade")

SLOT_BYTES = 2147483648
BOOT_BYTES = 536870912
DATA_BYTES = 268435456
CID = "1234567890abcdef1234567890abcdef"
OTHER_CID = "fedcba0987654321fedcba0987654321"
BOOT_UUID = "b0070000-0000-4000-8000-000000000001"
A_UUID = "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90"
B_UUID = "b0000000-0000-4000-8000-000000000002"
DATA_UUID = "d0000000-0000-4000-8000-000000000004"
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
STAMP = "20261201001348"
BLOCK_DATA = b"UPGRADE-BLOCK" + bytes(4096 - len(b"UPGRADE-BLOCK"))
BLOCK_SHA = hashlib.sha256(BLOCK_DATA).hexdigest()
RANGES = ((0, 0), (8192, 8192))
URL_A = "http://127.0.0.1:8080/solovox/albox-image-graphics-solovox-z8pro-duo-rootfs-A-%s.rootfs.gz" % STAMP
URL_B = "http://127.0.0.1:8080/solovox/albox-image-graphics-solovox-z8pro-duo-rootfs-B-%s.rootfs.gz" % STAMP
URL_SINGLE = "http://127.0.0.1:8080/solovox/albox-image-graphics-solovox-z8pro-single-%s.rootfs.gz" % STAMP

SELECTOR = """DEFAULT bsp-A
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

def inactive_selector(slot, initrd=True, append_mode="ro", partuuid=None):
    other = "B" if slot == "A" else "A"
    target_uuid = partuuid or ("abcd1234-0%s" % ("2" if slot == "A" else "3"))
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


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bmap_text(ranges=RANGES, checksums=None):
    zeros = "0" * 64
    sums = checksums or [BLOCK_SHA] * len(ranges)
    lines = "".join(
        '    <Range chksum="%s"> %d-%d </Range>\n' % (sums[index], first, last)
        for index, (first, last) in enumerate(ranges)
    )
    body = (
        '<?xml version="1.0" ?>\n'
        '<bmap version="2.0">\n'
        "  <ImageSize> %d </ImageSize>\n" % SLOT_BYTES
        + "  <BlockSize> 4096 </BlockSize>\n"
        + "  <BlocksCount> %d </BlocksCount>\n" % (SLOT_BYTES // 4096)
        + "  <MappedBlocksCount> %d </MappedBlocksCount>\n" % sum(last - first + 1 for first, last in ranges)
        + "  <ChecksumType> sha256 </ChecksumType>\n"
        + "  <BmapFileChecksum> %s </BmapFileChecksum>\n" % zeros
        + "  <BlockMap>\n" + lines + "  </BlockMap>\n</bmap>\n"
    )
    return body.replace(zeros, hashlib.sha256(body.encode()).hexdigest(), 1)


STUBS = {
    "df": """#!/bin/sh
if [ -n "${T608_FREE_KIB:-}" ]; then
  printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n'
  printf 'fixture 100000 100000 %s 100%% %s\\n' "$T608_FREE_KIB" "$2"
else
  exec /bin/df "$@"
fi
""",
    "blkid": """#!/bin/sh
target=
for arg in "$@"; do
  case "$arg" in
    *mmcblk*p[1-4]) target=${arg##*/} ;;
  esac
done
case "$*" in
  *TYPE*)
    case "$target" in
      mmcblk0p1|mmcblk0p2|mmcblk0p3) printf 'ext4\\n' ;;
      mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf 'ext4\\n' ;;
    esac
    ;;
  *PARTUUID*)
    case "$target" in
      mmcblk0p1) printf '%s\\n' abcd1234-01 ;;
      mmcblk0p2) printf '%s\\n' abcd1234-02 ;;
      mmcblk0p3) printf '%s\\n' abcd1234-03 ;;
      mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf '%s\\n' abcd1234-04 ;;
    esac
    ;;
  *LABEL*)
    if [ -n "${T586_STATE_DIR:-}" ] && [ -f "$T586_STATE_DIR/$target.label" ]; then
      cat "$T586_STATE_DIR/$target.label"
    else
      case "$target" in
        mmcblk0p1) printf '%s\\n' boot ;;
        mmcblk0p2) printf '%s\\n' rootfs-A ;;
        mmcblk0p3) printf '%s\\n' "${T586_P3_LABEL:-rootfs-B}" ;;
        mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf '%s\\n' "${T586_P4_LABEL:-data}" ;;
      esac
    fi
    ;;
  *UUID*)
    if [ -n "${T586_STATE_DIR:-}" ] && [ -f "$T586_STATE_DIR/$target.uuid" ]; then
      cat "$T586_STATE_DIR/$target.uuid"
    else
      case "$target" in
        mmcblk0p1) printf '%s\\n' "$T586_BOOT_UUID" ;;
        mmcblk0p2) printf '%s\\n' "$T586_A_UUID" ;;
        mmcblk0p3) printf '%s\\n' "${T586_P3_UUID-$T586_B_UUID}" ;;
        mmcblk0p4) [ "${T586_MISSING_P4:-0}" = 1 ] || printf '%s\\n' "${T586_P4_UUID:-$T586_DATA_UUID}" ;;
      esac
    fi
    ;;
esac
exit 0
""",
    "tune2fs": """#!/bin/sh
[ -z "${T586_TRACE:-}" ] || printf 'tune2fs %s\\n' "$*" >> "$T586_TRACE"
if [ -n "${T586_STATE_DIR:-}" ]; then
  mkdir -p "$T586_STATE_DIR"
  label=; uuid=; dev=
  while [ $# -gt 0 ]; do
    case "$1" in
      -L) label=$2; shift 2 ;;
      -U) uuid=$2; shift 2 ;;
      -f) shift ;;
      *) dev=${1##*/}; shift ;;
    esac
  done
  [ -z "$label" ] || printf '%s\\n' "$label" > "$T586_STATE_DIR/$dev.label"
  if [ "$uuid" = random ]; then
    printf 'r0000000-0000-4000-8000-000000000001\\n' > "$T586_STATE_DIR/$dev.uuid"
  elif [ -n "$uuid" ]; then
    printf '%s\\n' "$uuid" > "$T586_STATE_DIR/$dev.uuid"
  fi
fi
exit 0
""",
    "blockdev": """#!/bin/sh
printf 'blockdev %s\\n' "$*" >> "$ALBOX_TRACE"
[ "$1" != --flushbufs ] || { [ "${T586_FAIL_FLUSH:-0}" = 0 ]; exit $?; }
for target in "$@"; do :; done
case "$target" in
  *mmcblk0p1) printf '%s\\n' "${T586_P1_SIZE:-536870912}" ;;
  *mmcblk0p2) printf '%s\\n' 2147483648 ;;
  *mmcblk0p3) printf '%s\\n' "${T586_P3_SIZE:-2147483648}" ;;
  *mmcblk0p4)
    [ "${T586_MISSING_P4:-0}" = 1 ] && exit 1
    printf '%s\\n' "${T586_P4_SIZE:-268435456}"
    ;;
  *) printf '%s\\n' "${T586_DISK_SIZE:-4698669056}" ;;
esac
""",
    "findmnt": """#!/bin/sh
printf 'findmnt %s\\n' "$*" >> "$ALBOX_TRACE"
[ "$*" = "-no SOURCE /" ] || exit 1
if [ "${T586_ROOT_OVERLAY:-0}" = 1 ]; then
  printf 'overlay\\n'
else
  printf '/dev/mmcblk0p%s\\n' "${T586_ROOT_PART:-2}"
fi
""",
    "wget": """#!/bin/sh
printf 'wget %s\\n' "$*" >> "$ALBOX_TRACE"
output=
url=
while [ "$#" -gt 0 ]; do
  case "$1" in
    -O) output=$2; shift 2 ;;
    -q) shift ;;
    *) url=$1; shift ;;
  esac
done
body=
case "$url" in
  *.rootfs.bmap) body=$T586_BMAP ;;
  *) body= ;;
esac
if [ -n "${T586_FLIP_LOWER_MOUNTINFO:-}" ]; then
  printf '37 25 0:32 / %s ro,noload - ext4 /dev/mmcblk0p4 ro\\n' "$ALBOX_LOWER_MNT" >> "$T586_FLIP_LOWER_MOUNTINFO"
fi
if [ -n "$output" ] && [ "$output" != - ]; then
  if [ -n "$body" ]; then cat "$body" > "$output"; else printf 'payload-stub\\n' > "$output"; fi
elif [ -n "$body" ]; then
  cat "$body"
else
  printf 'payload-stub\\n'
fi
""",
    "gunzip": """#!/bin/sh
printf 'gunzip %s\\n' "$*" >> "$ALBOX_TRACE"
cat > /dev/null
exit 0
""",
    "dd": """#!/bin/sh
printf 'dd %s\\n' "$*" >> "$ALBOX_TRACE"
case "$*" in
  *"skip=440 count=4"*)
    [ "${T586_FAIL_DISK_ID:-0}" = 0 ] || printf '\\000\\000\\000\\000'
    [ "${T586_FAIL_DISK_ID:-0}" = 1 ] || printf '\\064\\022\\315\\253'
    exit 0
    ;;
esac
exec /bin/dd "$@"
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
  *",rw,"*) [ "${T586_FAIL_P1_RW:-0}" = 0 ] || exit 1 ;;
  *",ro,"*)
    [ "${T586_FAIL_RO:-0}" = 0 ] || exit 1
    while read -r mounted_source mounted_point mounted_type mounted_options rest; do
      [ "$mounted_source" = "$src" ] || continue
      case ",${mounted_options}," in
        *,rw,*)
          printf 'mount: mounting %s on %s failed: Resource busy\\n' "$src" "$dst" >&2
          exit 32
          ;;
      esac
    done < "$ALBOX_MOUNTS"
    if [ "${T586_OWN_MOUNT:-0}" = 1 ]; then
      printf '%s %s ext4 %s 0 0\\n' \
        "$ALBOX_DEV/mmcblk0p${T586_INACTIVE_PART:-3}" "$ALBOX_INACTIVE_MNT" "$options" >> "$ALBOX_MOUNTS"
    fi
    if [ -n "${T586_LATE_MOUNT:-}" ]; then
      printf '%s /mnt/late ext4 ro 0 0\\n' "$T586_LATE_MOUNT" >> "$ALBOX_MOUNTS"
    fi
    if [ -n "${T586_MOUNT_LINES:-}" ]; then
      printf '%s\\n' "$T586_MOUNT_LINES" >> "$ALBOX_MOUNTS"
    fi
    ;;
esac
exit 0
""",
    "umount": """#!/bin/sh
printf 'umount %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T586_FAIL_UMOUNT:-0}" = 0 ] || exit 1
exit 0
""",
    "sync": """#!/bin/sh
printf 'sync %s\\n' "$*" >> "$ALBOX_TRACE"
if [ -n "${T586_FAIL_SYNC_CALL:-}" ]; then
  count=0
  [ -f "$T586_SYNC_COUNT" ] && read count < "$T586_SYNC_COUNT"
  count=$((count + 1))
  printf '%s\\n' "$count" > "$T586_SYNC_COUNT"
  [ "$count" -eq "$T586_FAIL_SYNC_CALL" ] && exit 1
fi
exit 0
""",
    "cp": """#!/bin/sh
printf 'cp %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T586_FAIL_STAGE_CP:-0}" = 0 ] || exit 1
exec /bin/cp "$@"
""",
    "stale-cp": """#!/bin/sh
printf 'cp %s\\n' "$*" >> "$ALBOX_TRACE"
src=
dst=
for arg in "$@"; do
  case "$arg" in
    -*) continue ;;
    *)
      if [ -z "$src" ]; then src=$arg; else dst=$arg; fi
      ;;
  esac
done
if grep -q " $ALBOX_INACTIVE_MNT ext4 .*noload" "$ALBOX_MOUNTS" && [ "$src" = "${ALBOX_INACTIVE_MNT}/boot/." ]; then
  mkdir -p "$dst/dtbs/allwinner"
  printf 'stale-kernel\\n' > "$dst/vmlinuz-6.18.53-ophub"
  printf 'stale-dtb\\n' > "$dst/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb"
  exit 0
fi
exec /bin/cp "$@"
""",
    "mv": """#!/bin/sh
printf 'mv %s\\n' "$*" >> "$ALBOX_TRACE"
if [ "${T586_FAIL_SELECTOR_MV:-0}" = 1 ]; then
  case "$*" in
    *extlinux.conf*) exit 1 ;;
  esac
fi
exec /bin/mv "$@"
""",
    "cmp": """#!/bin/sh
printf 'cmp %s\\n' "$*" >> "$ALBOX_TRACE"
if [ "${T586_FAIL_POST_CMP:-0}" = 1 ]; then
  case "$*" in
    *extlinux.conf*.new*) exit 1 ;;
  esac
fi
exec /usr/bin/cmp "$@"
""",
    "reboot": """#!/bin/sh
printf 'reboot %s\\n' "$*" >> "$ALBOX_TRACE"
exit 0
""",
}

WRITER_PY = """#!/usr/bin/env python3
import os
import pathlib
import sys

ranges, target, bytes_path, mapped_path, mode = sys.argv[1:]
data = %r
written = 0
with open(target, "r+b") as disk:
    for line in pathlib.Path(ranges).read_text().splitlines():
        if not line.strip():
            continue
        first = int(line.split()[0])
        disk.seek(first * 4096)
        disk.write(data if mode != "verify" or first != 8192 else b"WRONG-BLOCK" + bytes(4096 - 11))
        written += 4096
state_dir = os.environ.get("T586_STATE_DIR")
if state_dir and mode != "verify":
    sd = pathlib.Path(state_dir)
    sd.mkdir(parents=True, exist_ok=True)
    dev = pathlib.Path(target).name
    (sd / (dev + ".uuid")).write_text("p0000000-0000-4000-8000-000000000001\\n")
    (sd / (dev + ".label")).write_text("rootfs-duo\\n")
pathlib.Path(bytes_path).write_text("%%d\\n" %% %d)
pathlib.Path(mapped_path).write_text("%%d\\n" %% written)
"""

WRITER_SH = """#!/bin/sh
printf 'writer %s\\n' "$*" >> "$ALBOX_TRACE"
if [ "${T586_FAIL_WRITE:-0}" = 1 ]; then
  printf '%s\\n' @SLOT_BYTES@ > "$1"
  printf '0\\n' > "$4"
  exit 1
fi
exec /usr/bin/python3 @WRITER_PY@ "$2" "$3" "$1" "$4" "${T586_WRITER_MODE:-ok}"
"""


class UpgradeTest(unittest.TestCase):
    def test_staging_failure_removes_temp_and_next_run_sweeps_leak(self):
        fixture = self.make_case("staging-temp", fail_stage_cp=True)
        leaked = fixture["path"] / "p1/slots/B/old/.boot.591"
        write(leaked / "partial", "leaked\n")
        result = self.run_upgrade(fixture)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot copy inactive /boot", self.output(result))
        self.assertFalse(list((fixture["path"] / "p1/slots").rglob(".boot.*")))
        self.assertFalse((fixture["path"] / "p1/slots/B/old").exists())
        fixture["env"]["T586_FAIL_STAGE_CP"] = "0"
        result = self.run_upgrade(fixture)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertFalse(list((fixture["path"] / "p1/slots").rglob(".boot.*")))
        print("PASS staging temp: copy failure cleans temp, next run has no leak")

    def test_boot_space_refusal_and_unsafe_reclaim_leave_p1_unchanged(self):
        for name, mutate, expected in (
            ("space", lambda f: f["env"].update(T608_FREE_KIB="0"), "p1 boot space insufficient"),
            ("directive", lambda f: (f["path"] / "p1/extlinux/extlinux.conf").write_text(
                (f["path"] / "p1/extlinux/extlinux.conf").read_text().replace(
                    "  LINUX /boot/", "  FDTOVERLAYS /boot/overlay\n  LINUX /boot/", 1)),
             "unsafe active extlinux entry"),
            ("hardlink", lambda f: (f["path"] / "p1/boot/old-link").hardlink_to(
                f["path"] / "p1/boot/vmlinuz-6.18.53-ophub"), "hard-linked boot reclaim file"),
        ):
            with self.subTest(name=name):
                fixture = self.make_case("boot-" + name)
                if name == "hardlink":
                    # Make legacy boot reclaimable while preserving the active stage.
                    selector = fixture["path"] / "p1/extlinux/extlinux.conf"
                    selector.write_text(selector.read_text().replace(
                        "/boot/vmlinuz-6.18.53-ophub", "/slots/A/20261201000000/boot/vmlinuz-6.18.53-ophub", 1).replace(
                        "/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb",
                        "/slots/A/20261201000000/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", 1))
                    stage = fixture["path"] / "p1/slots/A/20261201000000/boot"
                    stage.mkdir(parents=True)
                    write(stage / "vmlinuz-6.18.53-ophub", "active\n")
                    write(stage / "dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "active-dtb\n")
                mutate(fixture)
                selector = (fixture["path"] / "p1/extlinux/extlinux.conf").read_bytes()
                result = self.run_upgrade(fixture)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, self.output(result))
                self.assertEqual((fixture["path"] / "p1/extlinux/extlinux.conf").read_bytes(), selector)
                self.assertFalse((fixture["path"] / "p1/slots/B").exists())
        print("PASS boot preflight: space, unknown directive, hard links preserve selector and p1")

    def test_missing_work_directory(self):
        fixture = self.make_case("missing-work-dir")
        work = fixture["path"] / "missing" / "nested"
        fixture["env"]["ALBOX_TMP"] = str(work)
        result = self.run_upgrade(fixture, "--test")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("TEST active=", result.stdout)
        self.assertTrue(work.is_dir())
        self.assertTrue(any(line.startswith("wget ") for line in self.trace(fixture)))

        blocked = fixture["path"] / "regular-file"
        blocked.write_text("sentinel")
        fixture["env"]["ALBOX_TMP"] = str(blocked / "nested")
        (fixture["path"] / "trace").write_text("")
        result = self.run_upgrade(fixture, "--test")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot create work directory", self.output(result))
        self.assertFalse(any(line.startswith("wget ") for line in self.trace(fixture)))
        print("PASS missing work dir: bmap fetch succeeds")

    def test_status_and_test_when_p1_mounted_rw_elsewhere(self):
        fixture = self.make_case("p1-rw-mount-status")
        boot_mnt = fixture["path"] / "boot"
        write(boot_mnt / "extlinux/extlinux.conf", SELECTOR)
        p1 = "%s/mmcblk0p1" % fixture["env"]["ALBOX_DEV"]
        line = "%s %s ext4 rw,relatime 0 0\n" % (p1, boot_mnt)
        with open(fixture["env"]["ALBOX_MOUNTS"], "a") as mounts:
            mounts.write(line)

        fixture["url"] = ""
        result = self.run_upgrade(fixture, "--status")
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("state=selected-bsp-A", output)
        self.assertNotIn("Resource busy", output)
        self.assertNotIn("p1 mount failed", output)
        trace = "\n".join(self.trace(fixture))
        self.assertNotIn("-o ro,noload %s %s" % (p1, fixture["env"]["ALBOX_P1_MNT"]), trace)
        self.assertNotIn("umount %s" % boot_mnt, trace)
        self.assertIn(line, (fixture["path"] / "proc/mounts").read_text())
        print("PASS p1 rw mounted elsewhere: --status reuses %s and leaves it mounted" % boot_mnt)

        fixture["url"] = URL_B
        test_result = self.run_upgrade(fixture, "--test")
        test_output = self.output(test_result)
        self.assertEqual(test_result.returncode, 0, test_output)
        self.assertIn("TEST active=A inactive=B", test_output)
        self.assertNotIn("Resource busy", test_output)
        self.assertIn(line, (fixture["path"] / "proc/mounts").read_text())
        print("PASS p1 rw mounted elsewhere: --test does not mount p1 and leaves it mounted")

    def make_case(self, name, active="A", url=None, **options):
        case = SCRATCH / name
        shutil.rmtree(case, ignore_errors=True)
        for directory in (
            case / "bin", case / "sys/block/mmcblk0/device",
            case / "sys/block/mmcblk1/device",
            case / "sys/block/mmcblk1boot0/device", case / "sys/block/mmcblk1boot1/device",
            case / "sys/block/mmcblk0/mmcblk0p1", case / "sys/block/mmcblk0/mmcblk0p2",
            case / "sys/block/mmcblk0/mmcblk0p3", case / "sys/block/mmcblk0/mmcblk0p4",
            case / "dev", case / "proc", case / "active/etc", case / "p1/extlinux",
            case / "p1/boot/vmlinuz", case / "p1/boot/dtbs/allwinner",
            case / "inactive/etc", case / "inactive/boot",
            case / "inactive/boot/dtbs/allwinner", case / "inactive/boot/extlinux", case / "work",
        ):
            directory.mkdir(parents=True, exist_ok=True)

        write(case / "sys/block/mmcblk0/device/cid", CID + "\n")
        write(case / "sys/block/mmcblk1/device/cid", (CID if options.get("duplicate_cid") else OTHER_CID) + "\n")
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
        for part in ("mmcblk0", "mmcblk0p1", "mmcblk0p2", "mmcblk0p3", "mmcblk0p4"):
            with open(case / "dev" / part, "wb") as target:
                target.truncate(4096)
                target.write(b"ACTIVE-SENTINEL" if part == "mmcblk0p2" else b"P4-SENTINEL" if part == "mmcblk0p4" else b"DEVICE-SENTINEL")
        with open(case / "dev/mmcblk0p3", "r+b") as target:
            target.seek(4096)
            target.write(b"INACTIVE-SENTINEL")

        root_part = "3" if active == "B" else "2"
        inactive_slot = "A" if active == "B" else "B"
        inactive_part = "2" if inactive_slot == "A" else "3"
        lower = case / "lower"
        if options.get("overlay"):
            lower.mkdir(parents=True, exist_ok=True)
            (lower / "etc").mkdir(parents=True, exist_ok=True)
            lower_id = options.get("lower_id", "duo-" + "a" * 64)
            if not options.get("lower_id_missing"):
                if options.get("lower_id_symlink"):
                    outside = case / "outside-lower-id"
                    write(outside, lower_id + "\n")
                    (lower / "etc/albox-mp-lower-id").symlink_to(str(outside))
                else:
                    write(lower / "etc/albox-mp-lower-id", lower_id + "\n")
            selection = options.get("cmdline_partuuid", "abcd1234-0" + root_part)
            write(case / "proc/cmdline", "root=PARTUUID=%s rw console=ttyS0,115200\n" % selection)
            root_opts = options.get("overlay_root_opts", "rw,relatime")
            root_lowerdir = options.get("root_lowerdir", "/oldroot")
            lower_source = options.get("lower_part", root_part)
            lower_opts = options.get("lower_opts", "ro,noload,relatime")
            super_opts = options.get("lower_super_opts", "ro,data=ordered")
            mountinfo = (
                "36 25 0:31 / / %s - overlay overlay rw,lowerdir=%s,upperdir=/data/overlay/upper,"
                "workdir=/data/overlay/work,uuid=on\n" % (root_opts, root_lowerdir)
            )
            if options.get("foreign_lower_mount"):
                mountinfo += "39 25 0:34 / /unrelated ro,noload - ext4 /dev/mmcblk0p4 ro\n"
            if not options.get("no_lower"):
                line = "37 25 0:32 / %s %s - ext4 /dev/mmcblk0p%s %s\n" % (
                    lower, lower_opts, lower_source, super_opts)
                mountinfo += line
                if options.get("duplicate_lower"):
                    mountinfo += "38 25 0:33 / %s %s - ext4 /dev/mmcblk0p4 %s\n" % (
                        lower, lower_opts, super_opts)
            write(case / "proc/self/mountinfo", mountinfo)
        if options.get("inactive_symlink"):
            link = case / "dev" / ("mmcblk0p%s" % inactive_part)
            canonical = case / "dev" / ("loop0p%s" % inactive_part)
            link.rename(canonical)
            link.symlink_to(canonical.name)
        write(case / "active/etc/albox-rootfs-layout", options.get("root_layout", "duo") + "\n")
        write(case / "active/etc/albox-build", STAMP + "\n")

        selector = SELECTOR.replace("DEFAULT bsp-A", "DEFAULT bsp-" + active)
        write(case / "p1/extlinux/extlinux.conf", selector)
        write(case / "p1/boot/vmlinuz-6.18.53-ophub", "kernel-%s\n" % active)
        write(case / "p1/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "dtb-%s\n" % active)
        write(case / "inactive/etc/albox-rootfs-layout", options.get("inactive_layout", "duo") + "\n")
        write(case / "inactive/etc/albox-build", options.get("inactive_stamp", STAMP) + "\n")
        fstab = options.get("inactive_fstab", "/dev/root / ext4 ro,noatime 0 1\n")
        write(case / "inactive/etc/fstab", fstab)
        if options.get("overlay"):
            write(case / "inactive/etc/albox-mp-lower-id", options.get("inactive_lower_id", "duo-" + "a" * 64) + "\n")
        write(case / "inactive/boot/vmlinuz-6.18.53-ophub", "kernel-%s\n" % inactive_slot)
        write(case / "inactive/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", "dtb-%s\n" % inactive_slot)
        selector_text = options.get("inactive_selector", inactive_selector(inactive_slot))
        write(case / "inactive/boot/extlinux/extlinux.conf", selector_text)
        if "INITRD /boot/albox-mp-initramfs.cpio.gz" in selector_text:
            write(case / "inactive/boot/albox-mp-initramfs.cpio.gz", "initramfs-%s\n" % inactive_slot)

        mounts = "LABEL=rootfs / ext4 rw 0 0\n"
        mounts += "".join(line + "\n" for line in options.get("mounts", []))
        mounts = mounts.replace("@ALBOX_DEV@", str(case / "dev"))
        write(case / "proc/mounts", mounts)
        write(case / "bmap.rootfs.bmap", bmap_text())
        for name, body in STUBS.items():
            stub = case / "bin" / name
            write(stub, body)
            stub.chmod(0o755)
        if options.get("stale_noload_copy"):
            stub = case / "bin/cp"
            write(stub, STUBS["stale-cp"])
            stub.chmod(0o755)
        writer_py = case / "bin/writer-stub.py"
        write(writer_py, WRITER_PY % (BLOCK_DATA, SLOT_BYTES))
        writer_py.chmod(0o755)
        writer = case / "bin/albox-flash-stream"
        write(writer, WRITER_SH.replace("@SLOT_BYTES@", str(SLOT_BYTES)).replace("@WRITER_PY@", str(writer_py)))
        writer.chmod(0o755)

        mount_lines = options.get("mount_lines", "").replace("@INACTIVE_MNT@", str(case / "inactive"))
        mount_lines = mount_lines.replace("@ALBOX_DEV@", str(case / "dev"))

        env = os.environ.copy()
        env.update({
            "PATH": "%s:/usr/bin:/bin" % str(case / "bin"),
            "ALBOX_TRACE": str(case / "trace"),
            "ALBOX_LIB": str(LIB),
            "ALBOX_COMMON_LIB": str(LIB),
            "ALBOX_STREAM_HELPER": str(writer),
            "ALBOX_SYSFS": str(case / "sys"),
            "ALBOX_PROC": str(case / "proc"),
            "ALBOX_DEV": str(case / "dev"),
            "ALBOX_MOUNTS": str(case / "proc/mounts"),
            "ALBOX_MOUNTINFO": str(case / "proc/self/mountinfo"),
            "ALBOX_LOWER_MNT": str(lower),
            "T586_ROOT_OVERLAY": "1" if options.get("overlay") else "0",
            "T586_FLIP_LOWER_MOUNTINFO": (
                str(case / "proc/self/mountinfo") if options.get("flip_lower_after_fetch") else ""
            ),
            "ALBOX_ACTIVE_ETC": str(case / "active/etc"),
            "ALBOX_LAYOUT_FILE": str(case / "active/etc/albox-rootfs-layout"),
            "ALBOX_INACTIVE_MNT": str(case / "inactive"),
            "ALBOX_P1_MNT": str(case / "p1"),
            "ALBOX_TMP": str(case / "work"),
            "ALBOX_IMAGE_SIZE": str(SLOT_BYTES),
            "ALBOX_SLOT_SIZE_FILE": str(case / "no-slot-size"),
            "T586_BMAP": str(case / "bmap.rootfs.bmap"),
            "T586_ROOT_PART": root_part,
            "T586_BOOT_UUID": BOOT_UUID,
            "T586_A_UUID": A_UUID,
            "T586_B_UUID": B_UUID,
            "T586_DATA_UUID": DATA_UUID,
            "T586_SYNC_COUNT": str(case / "sync-count"),
            "T586_WRITER_MODE": options.get("writer_mode", "ok"),
            "T586_FAIL_WRITE": "1" if options.get("fail_write") else "0",
            "T586_FAIL_FLUSH": "1" if options.get("fail_flush") else "0",
            "T586_FAIL_P1_RW": "1" if options.get("fail_p1_rw") else "0",
            "T586_FAIL_RO": "1" if options.get("fail_ro") else "0",
            "T586_FAIL_UMOUNT": "1" if options.get("fail_umount") else "0",
            "T586_FAIL_STAGE_CP": "1" if options.get("fail_stage_cp") else "0",
            "T586_FAIL_SELECTOR_MV": "1" if options.get("fail_selector_mv") else "0",
            "T586_FAIL_POST_CMP": "1" if options.get("fail_post_cmp") else "0",
            "T586_FAIL_SYNC_CALL": str(options.get("fail_sync_call", "")),
            "T586_FAIL_DISK_ID": "1" if options.get("fail_disk_id") else "0",
            "T586_OWN_MOUNT": "1" if options.get("own_mount") else "0",
            "T586_STALE_NOLOAD": "1" if options.get("stale_noload_copy") else "",
            "T586_INACTIVE_PART": "2" if inactive_slot == "A" else "3",
            "T586_LATE_MOUNT": options.get("late_mount", ""),
            "T586_MOUNT_LINES": mount_lines,
            "T586_P1_SIZE": str(options.get("p1_size", BOOT_BYTES)),
            "T586_P3_SIZE": str(options.get("p3_size", SLOT_BYTES)),
            "T586_P4_SIZE": str(options.get(
                "data_size",
                (GROWN_DISK_SECTORS - DATA_START_SECTOR) * 512 if options.get("grown_data") else DATA_BYTES,
            )),
            "T586_DISK_SIZE": str(disk_sectors * 512),
            "T586_P4_LABEL": options.get("p4_label", "data"),
            "T586_MISSING_P4": "1" if options.get("missing_data") else "0",
        })
        for key in ("p3_uuid", "p3_label"):
            if key in options:
                env["T586_" + key.upper()] = options[key]
        payload_url = url or (URL_B if active == "A" else URL_A)
        self.addCleanup(shutil.rmtree, case, ignore_errors=True)
        return {
            "path": case, "env": env, "url": payload_url, "active": active,
            "inactive": inactive_slot, "selector": case / "p1/extlinux/extlinux.conf",
            "active_dev": case / ("dev/mmcblk0p%s" % root_part),
            "data_dev": case / "dev/mmcblk0p4",
            "inactive_dev": case / ("dev/mmcblk0p%s" % ("3" if active == "A" else "2")),
        }

    def run_upgrade(self, fixture, *args):
        script = fixture.get("script", str(UPGRADE))
        return subprocess.run(
            ["/bin/sh", script, fixture["url"], *args],
            env=fixture["env"], cwd=str(fixture["path"]),
            capture_output=True, text=True, timeout=60,
        )

    def output(self, result):
        return result.stdout + result.stderr

    def trace(self, fixture):
        path = fixture["path"] / "trace"
        return path.read_text().splitlines() if path.exists() else []

    def state(self, fixture):
        state = {
            "selector": fixture["selector"].read_bytes(),
            "active": fixture["active_dev"].read_bytes(),
            "data": fixture["data_dev"].read_bytes(),
        }
        lower_id = fixture["path"] / "lower/etc/albox-mp-lower-id"
        if lower_id.exists():
            state["lower_id"] = lower_id.read_bytes()
        return state

    def selector_label(self, text, label):
        match = re.search(r"LABEL bsp-%s\n((?:  .*\n)+)" % label, text)
        self.assertIsNotNone(match, text)
        return match.group(1)

    def test_new_image_selector_drives_staged_entry_in_both_directions(self):
        for active in ("A", "B"):
            for profile in ("mp", "non-mp"):
                with self.subTest(active=active, profile=profile):
                    initrd = profile == "mp"
                    mode = "ro" if initrd else "rw"
                    inactive = "B" if active == "A" else "A"
                    selector = inactive_selector(inactive, initrd=initrd, append_mode=mode)
                    fixture = self.make_case(
                        "profile-%s-%s" % (active, profile), active=active,
                        inactive_selector=selector, overlay=initrd,
                    )
                    before = self.state(fixture)
                    result = self.run_upgrade(fixture)
                    output = self.output(result)
                    self.assertEqual(result.returncode, 0, output)
                    self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                    staged = self.selector_label(fixture["selector"].read_text(), fixture["inactive"])
                    if initrd:
                        self.assertIn("  INITRD /slots/%s/%s/boot/albox-mp-initramfs.cpio.gz" % (
                            fixture["inactive"], STAMP), staged)
                        self.assertIn("root=PARTUUID=abcd1234-0%s ro " % (
                            "2" if fixture["inactive"] == "A" else "3"), staged)
                    else:
                        self.assertNotIn("INITRD", staged)
                        self.assertIn("root=PARTUUID=abcd1234-0%s rw " % (
                            "2" if fixture["inactive"] == "A" else "3"), staged)
                    self.assertEqual(
                        self.selector_label(fixture["selector"].read_text(), active),
                        self.selector_label(SELECTOR.replace("DEFAULT bsp-A", "DEFAULT bsp-" + active), active),
                    )
                    self.assertEqual(self.state(fixture)["active"], before["active"])
                    self.assertEqual(self.state(fixture)["data"], before["data"])
        print("PASS MP<->non-MP: inactive entry, INITRD presence and APPEND mode follow the new image")

    def test_selector_transition_follows_new_image_both_ways(self):
        for active in ("A", "B"):
            for new_initrd in (True, False):
                with self.subTest(active=active, new_initrd=new_initrd):
                    inactive = "B" if active == "A" else "A"
                    selector = inactive_selector(
                        inactive, initrd=new_initrd, append_mode="ro" if new_initrd else "rw")
                    fixture = self.make_case(
                        "initrd-transition-%s-%s" % (active, new_initrd),
                        active=active, inactive_selector=selector,
                    )
                    before = self.state(fixture)
                    result = self.run_upgrade(fixture)
                    output = self.output(result)
                    self.assertEqual(result.returncode, 0, output)
                    staged = self.selector_label(fixture["selector"].read_text(), fixture["inactive"])
                    self.assertEqual("INITRD" in staged, new_initrd)
                    self.assertEqual(" ro rootfstype=ext4" in staged, new_initrd)
                    self.assertEqual(" rw rootfstype=ext4" in staged, not new_initrd)
                    self.assertEqual(self.state(fixture)["active"], before["active"])
                    self.assertEqual(self.state(fixture)["data"], before["data"])
        print("PASS INITRD add/remove: staged entry and APPEND mode switch with the new image")

    def test_invalid_new_image_selector_aborts_before_pruning_or_selection(self):
        scenarios = (
            ("missing-conf", lambda f: (f["path"] / "inactive/boot/extlinux/extlinux.conf").unlink(),
             "inactive selector is missing or not a readable regular file"),
            ("missing-label", lambda f: write(
                f["path"] / "inactive/boot/extlinux/extlinux.conf",
                re.sub(r"LABEL bsp-%s(?=\n  LINUX)" % f["inactive"], "LABEL bsp-X",
                       inactive_selector(f["inactive"]), count=1)),
             "unsafe inactive selector entry"),
            ("wrong-partuuid", lambda f: write(
                f["path"] / "inactive/boot/extlinux/extlinux.conf",
                inactive_selector(f["inactive"], partuuid="abcd1234-02" if f["inactive"] == "B" else "abcd1234-03")),
             "unsafe inactive selector entry"),
            ("missing-asset", lambda f: write(
                f["path"] / "inactive/boot/extlinux/extlinux.conf",
                inactive_selector(f["inactive"]).replace(
                    "LINUX /boot/vmlinuz-6.18.53-ophub", "LINUX /boot/missing-kernel")),
             "missing inactive boot asset"),
        )
        for active in ("A", "B"):
            for name, mutate, expected in scenarios:
                with self.subTest(active=active, name=name):
                    fixture = self.make_case("invalid-selector-%s-%s" % (active, name), active=active)
                    mutate(fixture)
                    before = self.state(fixture)
                    result = self.run_upgrade(fixture)
                    output = self.output(result)
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertIn(expected, output)
                    self.assertNotIn("UPGRADE-OK", output)
                    self.assertNotIn("REBOOT-REQUEST", output)
                    self.assertEqual(self.state(fixture), before)
                    self.assertFalse(list((fixture["path"] / "p1/slots").rglob(".boot.*")))
                    self.assertFalse((fixture["path"] / (
                        "p1/slots/%s/%s/boot" % (fixture["inactive"], STAMP))).exists())
        print("PASS invalid new-image selector: missing conf/label, wrong PARTUUID and missing asset abort without selection")

    def test_a_to_b_and_b_to_a_success(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("upgrade-success-" + active, active=active, own_mount=True)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertIn("REBOOT-REQUEST", output)
                selector = fixture["selector"].read_text()
                self.assertTrue(selector.startswith("DEFAULT bsp-%s\n" % fixture["inactive"]), selector)
                original = SELECTOR.replace("DEFAULT bsp-A", "DEFAULT bsp-" + active)
                self.assertEqual(self.selector_label(selector, active), self.selector_label(original, active))
                inactive = self.selector_label(selector, fixture["inactive"])
                prefix = "/slots/%s/%s/boot/" % (fixture["inactive"], STAMP)
                self.assertIn("  LINUX " + prefix, inactive)
                self.assertIn("  FDT " + prefix, inactive)
                self.assertIn("root=PARTUUID=abcd1234-0%s" % ("3" if fixture["inactive"] == "B" else "2"), inactive)
                for ref in re.findall(r"^\s*(?:LINUX|FDT)\s+(\S+)", inactive, re.MULTILINE):
                    staged = fixture["path"] / "p1" / ref.lstrip("/")
                    self.assertTrue(staged.is_file(), str(staged))
                    suffix = ref.split("/boot/", 1)[1]
                    self.assertEqual(staged.read_bytes(), (fixture["path"] / "inactive/boot" / suffix).read_bytes())
                self.assertEqual(self.state(fixture)["active"], before["active"])
                self.assertEqual(self.state(fixture)["data"], before["data"])
                self.assertIn("writer ", "\n".join(self.trace(fixture)))
                print("PASS live %s->%s: DEFAULT selects inactive, staged boot assets, reboot after success" % (active, fixture["inactive"]))

    def test_inactive_ro_mount_avoids_noload_stage_copy_mismatch(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case(
                    "stale-noload-" + active, active=active, own_mount=True,
                    stale_noload_copy=True,
                )
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertNotIn("staged boot asset differs", output)
                inactive = fixture["inactive"]
                stage = fixture["path"] / ("p1/slots/%s/%s/boot" % (inactive, STAMP))
                for suffix in ("vmlinuz-6.18.53-ophub", "dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb"):
                    self.assertEqual(
                        (stage / suffix).read_bytes(),
                        (fixture["path"] / "inactive/boot" / suffix).read_bytes(),
                    )
                self.assertIn(
                    "mount -t ext4 -o ro %s %s" % (
                        fixture["env"]["ALBOX_DEV"] + "/mmcblk0p%s" % ("2" if inactive == "A" else "3"),
                        fixture["env"]["ALBOX_INACTIVE_MNT"],
                    ),
                    "\n".join(self.trace(fixture)),
                )
                mounts = (fixture["path"] / "proc/mounts").read_text()
                self.assertIn("%s %s ext4 ro 0 0" % (
                    fixture["env"]["ALBOX_DEV"] + "/mmcblk0p%s" % ("2" if inactive == "A" else "3"),
                    fixture["env"]["ALBOX_INACTIVE_MNT"],
                ), mounts)
                self.assertEqual(self.state(fixture)["active"], before["active"])
                self.assertEqual(self.state(fixture)["data"], before["data"])
        print("PASS inactive ro mount: staged boot assets match source, no noload stale-copy mismatch")

        stale = self.make_case("stale-noload-source", own_mount=True, stale_noload_copy=True)
        source = FILES / "albox-upgrade"
        original = source.read_text()
        self.assertIn('mount -t ext4 -o ro "$INACTIVE" "$INACTIVE_MNT"', original)
        old_script = stale["path"] / "albox-upgrade-noload"
        write(old_script, original.replace(
            'mount -t ext4 -o ro "$INACTIVE" "$INACTIVE_MNT"',
            'mount -t ext4 -o ro,noload "$INACTIVE" "$INACTIVE_MNT"',
        ))
        old_script.chmod(0o755)
        stale["script"] = str(old_script)
        result = self.run_upgrade(stale)
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("staged boot asset differs: vmlinuz-6.18.53-ophub", output)
        self.assertNotIn("UPGRADE-OK", output)
        self.assertNotIn("REBOOT-REQUEST", output)
        print("PASS regression: ro,noload reproduces staged boot asset differs")

    def test_final_preflight_ignores_owned_mount_but_rejects_external_mount(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                inactive_part = "2" if active == "B" else "3"
                alias = "PARTUUID=abcd1234-0%s" % inactive_part
                fixture = self.make_case(
                    "late-mount-" + active, active=active, own_mount=True, late_mount=alias
                )
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("inactive slot is mounted", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertEqual(self.state(fixture), before)
                mounts = (fixture["path"] / "proc/mounts").read_text()
                self.assertIn("ext4 ro 0 0", mounts)
                self.assertIn(alias, mounts)
        print("PASS final preflight: own ro mount allowed, external alias rejected, selector unchanged")

    def test_final_preflight_rejects_wrong_source_and_rw_mounts_at_inactive_path(self):
        for active in ("A", "B"):
            inactive_part = "2" if active == "B" else "3"
            scenarios = (
                ("wrong-source", "/dev/mmcblk0p4", "ro,noload"),
                ("rw", "@ALBOX_DEV@/mmcblk0p%s" % inactive_part, "rw,noload"),
            )
            for name, source, option_text in scenarios:
                with self.subTest(active=active, name=name):
                    injected = "%s @INACTIVE_MNT@ ext4 %s 0 0" % (source, option_text)
                    fixture = self.make_case(
                        "path-mount-%s-%s" % (name, active),
                        active=active, own_mount=True, mount_lines=injected,
                    )
                    before = self.state(fixture)
                    result = self.run_upgrade(fixture)
                    output = self.output(result)
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertIn("inactive slot is mounted", output)
                    self.assertNotIn("REBOOT-REQUEST", output)
                    self.assertNotIn("UPGRADE-OK", output)
                    self.assertEqual(self.state(fixture), before)
                    mounts = (fixture["path"] / "proc/mounts").read_text()
                    expected_line = injected.replace("@INACTIVE_MNT@", str(fixture["path"] / "inactive"))
                    expected_line = expected_line.replace("@ALBOX_DEV@", str(fixture["path"] / "dev"))
                    self.assertIn(expected_line, mounts)
        print("PASS final preflight: wrong-source and rw mounts at inactive path rejected before selection")

    def test_final_preflight_rejects_foreign_same_basename_source_at_inactive_path(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("foreign-basename-" + active, active=active, own_mount=True)
                inactive = fixture["inactive_dev"]
                foreign = fixture["path"] / "foreign" / inactive.name
                write(foreign, b"FOREIGN-DEVICE")
                self.assertEqual(foreign.name, inactive.name)
                self.assertNotEqual(os.path.realpath(foreign), os.path.realpath(inactive))
                fixture["env"]["T586_MOUNT_LINES"] = "%s %s ext4 ro,noload 0 0" % (
                    foreign, fixture["env"]["ALBOX_INACTIVE_MNT"])
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("inactive slot is mounted", output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertEqual(self.state(fixture), before)
        print("PASS final preflight: foreign same-basename ro,noload source rejected for A and B")

    def test_external_canonical_mount_rejects_symlinked_inactive_device(self):
        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case(
                    "inactive-symlink-" + active, active=active, own_mount=True,
                    inactive_symlink=True,
                )
                inactive = fixture["inactive_dev"]
                canonical = fixture["path"] / "dev" / (
                    "loop0p%s" % ("2" if fixture["inactive"] == "A" else "3"))
                self.assertEqual(inactive.resolve(), canonical.resolve())
                fixture["env"]["T586_MOUNT_LINES"] = "%s /mnt/late ext4 ro 0 0" % canonical
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("inactive slot is mounted", output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertEqual(self.state(fixture), before)
        print("PASS final preflight: canonical external mount of symlinked inactive device rejected")

    def test_preflight_refusals_leave_active_selector_and_data_byte_identical(self):
        scenarios = (
            ("wrong-layout", {"root_layout": "single"}, "layout stamp is not duo"),
            ("unsafe-url", {"url": "http://127.0.0.1:8080/../evil.rootfs.gz"}, "unsafe HTTP URL"),
            ("duplicate-cid", {"duplicate_cid": 1}, "CID .* matched 2 mmc disks"),
            ("target-mounted", {"mounts": ["@ALBOX_DEV@/mmcblk0p3 /mnt/check ext4 ro 0 0"]}, "inactive slot is mounted"),
            ("alias-mounted", {"mounts": ["PARTUUID=abcd1234-03 /mnt/check ext4 ro 0 0"]}, "inactive slot is mounted"),
            ("disk-id", {"fail_disk_id": 1}, "disk ID mismatch"),
            ("p1-size", {"p1_size": BOOT_BYTES - 4096}, "boot partition size mismatch"),
            ("legacy-p1-128", {"p1_size": 128 * 1024 * 1024},
             r"boot partition size mismatch: .*actual=134217728 expected=536870912 .*full bmaptool reflash"),
            ("slot-size", {"p3_size": SLOT_BYTES - 4096}, "size mismatch"),
        )
        for name, options, message in scenarios:
            with self.subTest(name=name):
                fixture = self.make_case("refuse-" + name, **options)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertRegex(output, message)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertNotIn("writer ", "\n".join(self.trace(fixture)))
                self.assertEqual(self.state(fixture), before)
        print("PASS %d preflight refusals: no write, no selector/data/active change, no reboot" % len(scenarios))

    def test_failure_injections_before_selection_preserve_every_protected_byte(self):
        scenarios = (
            ("write", {"fail_write": 1}),
            ("verify", {"writer_mode": "verify"}),
            ("stage-mount", {"fail_p1_rw": 1}),
            ("stage-copy", {"fail_stage_cp": 1}),
            ("preselect-sync", {"fail_sync_call": 4}),
            ("preselect-rename", {"fail_selector_mv": 1}),
            ("post-write-stamp", {"inactive_stamp": "bad-stamp"}),
            ("post-write-layout", {"inactive_layout": "single"}),
            ("post-write-fstab", {"inactive_fstab": "PARTUUID=abcd1234-02 / ext4 ro 0 1\n"}),
        )
        for name, options in scenarios:
            with self.subTest(name=name):
                fixture = self.make_case("inject-" + name, **options)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertEqual(self.state(fixture), before)
        print("PASS %d write/verify/stage/preselection failures leave active slot, selector and p4 byte-identical" % len(scenarios))

    def test_post_rename_failure_never_reboots_or_guesses_rollback(self):
        fixture = self.make_case("post-rename", fail_post_cmp=1)
        before = self.state(fixture)
        result = self.run_upgrade(fixture)
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("selection may be armed", output)
        self.assertNotIn("REBOOT-REQUEST", output)
        self.assertNotIn("UPGRADE-OK", output)
        self.assertEqual(self.state(fixture)["active"], before["active"])
        self.assertEqual(self.state(fixture)["data"], before["data"])
        self.assertTrue(
            fixture["selector"].read_text().startswith("DEFAULT bsp-%s\n" % fixture["inactive"]),
            "post-rename failure must report an armed selector, not guess a rollback",
        )
        print("PASS post-rename read-back failure reports armed selector and never reboots")

    def test_albox_install_data_is_not_migrated_or_written(self):
        script = (ROOT / "meta-solovox/recipes-core/albox-upgrade/files/albox-upgrade").read_text()
        self.assertNotIn("albox-install", script)
        self.assertNotIn("/mnt/data/apps", script)
        self.assertNotIn("overlay migration", script)
        fixture = self.make_case("install-data-preserve")
        data_root = fixture["path"] / "data"
        (data_root / "apps/flutter-hello-sgc").mkdir(parents=True)
        (data_root / "apps/flutter-hello-sgc/app.toml").write_text("name = \"Flutter Hello\"\n")
        (data_root / "albox-install/info").mkdir(parents=True)
        (data_root / "albox-install/status").write_text("Package: flutter-hello-sgc\n")
        before = self.state(fixture)["data"]
        self.assertEqual(self.run_upgrade(fixture).returncode, 0)
        self.assertEqual(self.state(fixture)["data"], before)
        self.assertEqual((data_root / "apps/flutter-hello-sgc/app.toml").read_text(), "name = \"Flutter Hello\"\n")
        self.assertEqual((data_root / "albox-install/status").read_text(), "Package: flutter-hello-sgc\n")
        print("PASS albox-upgrade: user apps and database stay byte-identical on /mnt/data")

    def test_writer_target_is_inactive_slot_only(self):
        fixture = self.make_case("writer-target")
        result = self.run_upgrade(fixture)
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        lines = "\n".join(self.trace(fixture))
        self.assertIn(str(fixture["inactive_dev"]), lines)
        self.assertNotIn(str(fixture["active_dev"]) + " " + str(fixture["path"] / "work"), lines)
        mapped = [line for line in lines.splitlines() if line.startswith("writer ")]
        self.assertTrue(mapped, lines)
        self.assertGreaterEqual(fixture["inactive_dev"].stat().st_size, (RANGES[-1][1] + 1) * 4096)
        print("PASS writer targets only the CID-bound inactive partition")

    def assert_no_cid_noise(self, output):
        self.assertNotIn("can't open", output)
        self.assertNotIn("cannot open", output)

    def test_cid_discovery_ignores_boot_devices_without_cid(self):
        fixture = self.make_case("boot-cid")
        result = self.run_upgrade(fixture, "--test")
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("TEST active=", output)
        self.assert_no_cid_noise(output)
        self.assertNotIn("writer ", "\n".join(self.trace(fixture)))
        print("PASS CID discovery: mmcblk1boot0/1 without cid print no open errors")

    def test_grown_data_partition_test_and_live_upgrade(self):
        fixture = self.make_case("grown-data-test", grown_data=True)
        result = self.run_upgrade(fixture, "--test")
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("TEST active=%s inactive=%s" % (fixture["active"], fixture["inactive"]), output)
        self.assert_no_cid_noise(output)
        self.assertNotIn("writer ", "\n".join(self.trace(fixture)))
        print("PASS grown p4 --test: CID-bound layout accepted, no fetch or write")

        status_fixture = self.make_case("grown-data-status", grown_data=True)
        status_fixture["url"] = ""
        status_result = self.run_upgrade(status_fixture, "--status")
        status_output = self.output(status_result)
        self.assertEqual(status_result.returncode, 0, status_output)
        self.assertIn("state=selected-bsp-A", status_output)
        self.assert_no_cid_noise(status_output)
        print("PASS grown p4 --status: layout accepted, selector state readable")

        for active in ("A", "B"):
            with self.subTest(active=active):
                fixture = self.make_case("grown-data-upgrade-" + active, active=active, grown_data=True, own_mount=True)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertIn("REBOOT-REQUEST", output)
                self.assertTrue(
                    fixture["selector"].read_text().startswith("DEFAULT bsp-%s\n" % fixture["inactive"]),
                    output,
                )
                self.assertEqual(self.state(fixture)["active"], before["active"])
                self.assertEqual(self.state(fixture)["data"], before["data"])
                self.assertIn("writer ", "\n".join(self.trace(fixture)))
                self.assert_no_cid_noise(output)
                print("PASS grown p4 live %s->%s: full data partition untouched, selector switched" % (active, fixture["inactive"]))

    def test_grown_data_partition_refusals_leave_every_protected_byte(self):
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
                fixture = self.make_case("grown-refuse-" + name, grown_data=True, **options)
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(message, output)
                self.assertNotIn("UPGRADE-OK", output)
                self.assertNotIn("REBOOT-REQUEST", output)
                self.assertNotIn("writer ", "\n".join(self.trace(fixture)))
                self.assertEqual(self.state(fixture), before)
                self.assert_no_cid_noise(output)
                print("PASS grown p4 refusal %s: %s, no write or selector change" % (name, message))

    def test_overlay_root_grown_p4_and_wrong_lower_refusals(self):
        for active in ("A", "B"):
            with self.subTest(active=active, case="test"):
                fixture = self.make_case(
                    "overlay-grown-test-" + active, active=active, grown_data=True,
                    overlay=True, own_mount=True,
                )
                result = self.run_upgrade(fixture, "--test")
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("TEST active=%s inactive=%s" % (active, fixture["inactive"]), output)
                trace = "\n".join(self.trace(fixture))
                self.assertIn("findmnt -no SOURCE /", trace)
                self.assertNotIn("writer ", trace)
            with self.subTest(active=active, case="live"):
                fixture = self.make_case(
                    "overlay-grown-live-" + active, active=active, grown_data=True,
                    overlay=True, own_mount=True,
                )
                before = self.state(fixture)
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, fixture["inactive"]), output)
                self.assertIn("REBOOT-REQUEST", output)
                self.assertTrue(
                    fixture["selector"].read_text().startswith("DEFAULT bsp-%s\n" % fixture["inactive"]),
                    output,
                )
                after = self.state(fixture)
                self.assertNotEqual(after["selector"], before["selector"])
                for key in ("active", "data", "lower_id"):
                    self.assertEqual(after[key], before[key])
                self.assertIn("writer ", "\n".join(self.trace(fixture)))
            with self.subTest(active=active, case="init-lowerdir"):
                fixture = self.make_case(
                    "overlay-init-lowerdir-" + active, active=active, grown_data=True,
                    overlay=True, root_lowerdir="/oldroot",
                )
                result = self.run_upgrade(fixture, "--test")
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("TEST active=%s inactive=%s" % (active, fixture["inactive"]), output)

        wrong_lower = (
            ("source-p4", {"lower_part": "4"}, "root is not a duo slot"),
            ("mount-rw", {"lower_opts": "rw,noatime"}, "MP overlay has no read-only ext4 lower mount"),
            ("super-rw", {"lower_super_opts": "rw,data=ordered"}, "MP overlay has no read-only ext4 lower mount"),
            ("duplicate", {"duplicate_lower": True}, "MP overlay has 2 read-only ext4 lower mounts"),
            ("absent", {"no_lower": True}, "MP overlay has no read-only ext4 lower mount"),
            ("root-ro", {"overlay_root_opts": "ro,relatime"}, "MP overlay root is not a writable overlay"),
            ("root-lower-unrelated", {"root_lowerdir": "/unrelated"},
             "MP overlay root is not bound to the verified lower mount"),
            ("root-lower-foreign-device", {"root_lowerdir": "/unrelated", "foreign_lower_mount": True},
             "MP overlay root is not bound to the verified lower mount"),
            ("root-lower-empty", {"root_lowerdir": ""}, "MP overlay root has no unique lowerdir"),
            ("selector", {"cmdline_partuuid": "abcd1234-03"}, "root selector PARTUUID does not match MP lower"),
            ("missing-id", {"lower_id_missing": True}, "MP lower ID is missing or not a regular file"),
            ("symlinked-id", {"lower_id_symlink": True}, "MP lower ID is missing or not a regular file"),
            ("stale-id", {"lower_id": "B-" + "c" * 64}, "MP lower ID is not slot-neutral duo-<digest>"),
            ("short-id", {"lower_id": "A-" + "a" * 63}, "MP lower ID is not slot-neutral duo-<digest>"),
            ("duplicate-cid", {"duplicate_cid": True}, "CID .* matched 2 mmc disks"),
        )
        overrun_sectors = GROWN_DISK_SECTORS - DATA_START_SECTOR + 8
        bad_p4 = (
            ("moved-start", {"data_start": DATA_START_SECTOR + 512}, "data start mismatch"),
            ("undersize", {"data_sectors": DATA_MIN_SECTORS - 1, "data_size": DATA_BYTES - 512}, "size too small"),
            ("overrun", {"data_sectors": overrun_sectors, "data_size": overrun_sectors * 512}, "data partition exceeds disk"),
        )
        for group, scenarios in (("wrong-lower", wrong_lower), ("bad-p4", bad_p4)):
            for name, options, message in scenarios:
                with self.subTest(group=group, name=name):
                    fixture = self.make_case(
                        "overlay-%s-%s" % (group, name), grown_data=True, overlay=True, **options
                    )
                    before = self.state(fixture)
                    result = self.run_upgrade(fixture)
                    output = self.output(result)
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertRegex(output, message)
                    self.assertNotIn("UPGRADE-OK", output)
                    self.assertNotIn("REBOOT-REQUEST", output)
                    self.assertNotIn("writer ", "\n".join(self.trace(fixture)))
                    self.assertEqual(self.state(fixture), before)

        fixture = self.make_case(
            "overlay-flip-lower-after-fetch", grown_data=True, overlay=True,
            own_mount=True, flip_lower_after_fetch=True,
        )
        before = self.state(fixture)
        result = self.run_upgrade(fixture)
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("MP overlay has 2 read-only ext4 lower mounts", output)
        self.assertNotIn("UPGRADE-OK", output)
        self.assertNotIn("writer ", "\n".join(self.trace(fixture)))
        self.assertEqual(self.state(fixture), before)
        print("PASS overlay A->B/B->A grown p4 --test; wrong lower and bad p4 refuse before write")


    def test_slot_neutral_same_arbitrary_url_a_to_b_and_b_to_a(self):
        same_url = "http://127.0.0.1:8080/solovox/this-is-a-good-file-A.rootfs.gz"
        for active in ("A", "B"):
            for overlay in (False, True):
                fixture = self.make_case(
                    "slot-neutral-%s-%s" % (active, "mp" if overlay else "plain"),
                    active=active, overlay=overlay, url=same_url)
                state_dir = fixture["path"] / "blkid-state"
                fixture["env"]["T586_STATE_DIR"] = str(state_dir)
                inactive = "B" if active == "A" else "A"
                inactive_dev = "mmcblk0p3" if inactive == "B" else "mmcblk0p2"
                expected_label = "rootfs-" + inactive
                expected_uuid = B_UUID if inactive == "B" else A_UUID
                before_uuid = subprocess.check_output(
                    ["blkid", "-p", "-s", "UUID", "-o", "value", inactive_dev],
                    env=fixture["env"], text=True).strip()
                before_label = subprocess.check_output(
                    ["blkid", "-p", "-s", "LABEL", "-o", "value", inactive_dev],
                    env=fixture["env"], text=True).strip()
                self.assertEqual(before_uuid, expected_uuid)
                self.assertEqual(before_label, expected_label)
                self.assertNotEqual(before_uuid, "p0000000-0000-4000-8000-000000000001")
                self.assertNotEqual(before_label, "rootfs-duo")
                result = self.run_upgrade(fixture)
                output = self.output(result)
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("UPGRADE-OK active=%s selected=%s" % (active, inactive), output)
                self.assertNotIn("generating random UUID", output)
                after_uuid = subprocess.check_output(
                    ["blkid", "-p", "-s", "UUID", "-o", "value", inactive_dev],
                    env=fixture["env"], text=True).strip()
                after_label = subprocess.check_output(
                    ["blkid", "-p", "-s", "LABEL", "-o", "value", inactive_dev],
                    env=fixture["env"], text=True).strip()
                self.assertEqual(after_uuid, before_uuid)
                self.assertEqual(after_label, before_label)
        fallback = self.make_case("slot-neutral-fallback", active="A", url=same_url)
        fallback["env"]["T586_P3_UUID"] = ""
        fallback["env"]["T586_STATE_DIR"] = str(fallback["path"] / "blkid-state")
        fb_result = self.run_upgrade(fallback)
        fb_output = self.output(fb_result)
        self.assertEqual(fb_result.returncode, 0, fb_output)
        self.assertIn("generating random UUID", fb_output)
        fb_uuid = subprocess.check_output(
            ["blkid", "-p", "-s", "UUID", "-o", "value", "mmcblk0p3"],
            env=fallback["env"], text=True).strip()
        fb_label = subprocess.check_output(
            ["blkid", "-p", "-s", "LABEL", "-o", "value", "mmcblk0p3"],
            env=fallback["env"], text=True).strip()
        self.assertEqual(fb_uuid, "r0000000-0000-4000-8000-000000000001")
        self.assertEqual(fb_label, "rootfs-B")
        for name, overrides, expected in (
            ("non-duo-layout", {"inactive_layout": "single"}, "inactive layout stamp is not duo"),
            ("bad-build-stamp", {"inactive_stamp": "bad-stamp"}, "inactive /etc/albox-build is missing or invalid"),
            ("slot-pinned-fstab", {"inactive_fstab": "PARTUUID=abcd1234-02 / ext4 ro 0 1\n"}, "inactive fstab line 1 is not /dev/root / ext4"),
            ("bad-mp-lower-id", {"overlay": True, "inactive_lower_id": "A-" + "a" * 64}, "inactive MP lower ID is not slot-neutral"),
        ):
            fixture = self.make_case("slot-neutral-refuse-" + name, active="A", url=same_url, **overrides)
            result = self.run_upgrade(fixture)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(expected, self.output(result))
        print("PASS slot-neutral duo upgrade: same arbitrary-name URL A->B and B->A, inactive UUID/label preserved, content checks enforced")


if __name__ == "__main__":
    unittest.main()
