#!/usr/bin/env python3
"""Real loop-device proof for the duo online inactive-slot updater.

Builds disposable MBR disks with four real ext4 partitions, serves synthetic
2 GiB slot payloads, and runs the live updater inside a privileged container.
"""

import argparse
import functools
import gzip
import hashlib
import http.server
import os
import pathlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "meta-solovox/tests"))
from loop_dev_helper import ensure_loop_device
FLASH_TESTS = ROOT / "meta-solovox/recipes-core/flash-mode/tests"
sys.path.insert(0, str(FLASH_TESTS))
import test_flash_writer_loop as c2  # noqa: E402

FILES = ROOT / "meta-solovox/recipes-core/albox-upgrade/files"
COMMON = ROOT / "meta-solovox/recipes-core/albox-common-writer/files"
UPGRADE = FILES / "albox-upgrade"
STREAM_SRC = COMMON / "albox-flash-stream.c"
SCRATCH = ROOT / "tmp/upgrade-loop-proof"
CONTAINER = "solovox-yocto-host:scarthgap"
DOCKER = ROOT / "scripts/yocto-docker.sh"

MIB = 1024 * 1024
SLOT_BYTES = 2147483648
BOOT_BYTES = 512 * MIB
DATA_BYTES = 256 * MIB
PART_STARTS = (MIB, 513 * MIB, 2561 * MIB, 4609 * MIB)
DISK_SIZE = 4865 * MIB
GROWN_DATA_BYTES = 512 * MIB
GROWN_DISK_SIZE = PART_STARTS[3] + GROWN_DATA_BYTES
UNDERSIZE_DATA_BYTES = 128 * MIB
LEGACY_BOOT_BYTES = 128 * MIB
LEGACY_PART_STARTS = (MIB, 129 * MIB, 2177 * MIB, 4225 * MIB)
LEGACY_DISK_SIZE = 4481 * MIB
PRE_T608_REV = "e8ebf39"
UNRECLAIMABLE_FILLER_BYTES = 410 * MIB
SPL_START = 8192
CID = "1234567890abcdef1234567890abcdef"
STAMP = "20261202030000"
UUIDS = {
    "A": "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90",
    "B": "b0000000-0000-4000-8000-000000000002",
}
BOOT_UUID = "b0070000-0000-4000-8000-000000000001"
DATA_UUID = "d0000000-0000-4000-8000-000000000004"
GAP_FIRST = 100000
GAP_COUNT = 256


def privileged_reexec():
    if os.environ.get("ALBOX_LOOP_REEXEC") == "1" or os.access("/dev/loop-control", os.W_OK):
        return None
    script = pathlib.Path(__file__).resolve()
    command = [
        "docker", "run", "--rm", "--privileged", "--user", "0", "--network", "host",
        "-v", "%s:%s" % (ROOT, ROOT),
        "-v", "/usr/bin/bmaptool:/usr/bin/bmaptool:ro",
        "-v", "/usr/lib/python3/dist-packages/bmaptool:/usr/lib/python3/dist-packages/bmaptool:ro",
        "-w", str(ROOT), "-e", "ALBOX_LOOP_REEXEC=1",
        "-e", "GIT_CONFIG_COUNT=1", "-e", "GIT_CONFIG_KEY_0=safe.directory",
        "-e", "GIT_CONFIG_VALUE_0=*",
        CONTAINER, "python3", "-B", str(script), *sys.argv[1:],
    ]
    return subprocess.run(command)


def run_scenario(command):
    if os.environ.get("ALBOX_LOOP_REEXEC") == "1":
        return subprocess.run(command[command.index("/bin/sh"):], capture_output=True, text=True, timeout=900)
    return subprocess.run(command, capture_output=True, text=True, timeout=900)


def loop_partition_nodes(loop):
    if os.environ.get("ALBOX_LOOP_REEXEC") != "1":
        return []
    name = pathlib.Path(loop).name
    created = []
    for part in range(1, 5):
        sysfs = pathlib.Path("/sys/class/block/%s/%sp%d/dev" % (name, name, part))
        for _ in range(100):
            if sysfs.is_file():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("loop partition was not scanned: %s" % sysfs)
        major, minor = (int(value) for value in sysfs.read_text().split(":"))
        node = pathlib.Path("/dev/%sp%d" % (name, part))
        if node.exists():
            continue
        os.mknod(node, stat.S_IFBLK | 0o660, os.makedev(major, minor))
        created.append(node)
    return created


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        return


RUNNER = """#!/bin/sh
set -u
awk '$3 == "devtmpfs" { found=1 } END { exit found }' /proc/mounts || { echo "ABORT: host devtmpfs mounted" >&2; exit 99; }
CASE=@CASE@
LOOP=@LOOP@
DISK=@DISK@
URL=@URL@
PAYLOAD=@PAYLOAD@
CALLS=@CALLS@
UPGRADE=@UPGRADE@
ACTIVE_PART=@ACTIVE_PART@
ACTIVE_SLOT=@ACTIVE_SLOT@
INACTIVE_SLOT=@INACTIVE_SLOT@
STAMP=@STAMP@
CID=@CID@
BOOT_UUID=@BOOT_UUID@
DATA_UUID=@DATA_UUID@
A_UUID=@A_UUID@
B_UUID=@B_UUID@
WORK=@WORK@
EXTRA_ARG=@EXTRA_ARG@
SHORT_MODE=@SHORT_MODE@
EXPECT_REFUSE=@EXPECT_REFUSE@
REFUSE_PATTERN="@REFUSE_PATTERN@"
DATA_MIB=@DATA_MIB@
OVERLAY=@OVERLAY@
LOWER_MNT=@LOWER_MNT@
LOWER_ID=@LOWER_ID@
LOWER_PART=@LOWER_PART@
SELECTED_PARTUUID=@SELECTED_PARTUUID@
ROOT_LOWERDIR=@ROOT_LOWERDIR@
FOREIGN_LOWER=@FOREIGN_LOWER@
export LOOP
cleanup() {
  umount "$CASE/active" >/dev/null 2>&1 || true
  umount "$CASE/inactive" >/dev/null 2>&1 || true
  umount "$CASE/p1" >/dev/null 2>&1 || true
  umount "$CASE/boot" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

mkdir -p "$CASE/bin" "$CASE/work" "$CASE/active" "$CASE/inactive" "$CASE/p1" "$CASE/boot" "$CASE/verify" "$CASE/proc" \\
  "$CASE/sys/block/mmcblk0/device" "$CASE/sys/block/mmcblk0/mmcblk0p1" \\
  "$CASE/sys/block/mmcblk0/mmcblk0p2" "$CASE/sys/block/mmcblk0/mmcblk0p3" \\
  "$CASE/sys/block/mmcblk0/mmcblk0p4" "$CASE/sys/block/mmcblk1/device" \\
  "$CASE/sys/block/mmcblk1boot0/device" "$CASE/sys/block/mmcblk1boot1/device"
rm -f /dev/mmcblk0 /dev/mmcblk0p1 /dev/mmcblk0p2 /dev/mmcblk0p3 /dev/mmcblk0p4
ln -s "$LOOP" /dev/mmcblk0
for part in 1 2 3 4; do ln -s "${LOOP}p$part" "/dev/mmcblk0p$part"; done
printf '%s\\n' "$CID" > "$CASE/sys/block/mmcblk0/device/cid"
printf '%s\\n' "@OTHER_CID@" > "$CASE/sys/block/mmcblk1/device/cid"
SYSLOOP=/sys/class/block/${LOOP##*/}
[ -r "$SYSLOOP/size" ] || exit 1
cp "$SYSLOOP/size" "$CASE/sys/block/mmcblk0/size"
for part in 1 2 3 4; do
  partname=${LOOP##*/}p$part
  src="$SYSLOOP/$partname"
  [ -r "$src/start" ] || src="/sys/class/block/$partname"
  [ -r "$src/start" ] && [ -r "$src/size" ] || exit 1
  cp "$src/start" "$CASE/sys/block/mmcblk0/mmcblk0p$part/start"
  cp "$src/size" "$CASE/sys/block/mmcblk0/mmcblk0p$part/size"
done
: > "$CALLS"

if [ "$OVERLAY" = 1 ]; then
  mkdir -p "$LOWER_MNT/etc" "$CASE/proc/self"
  printf '%s\\n' "$LOWER_ID" > "$LOWER_MNT/etc/albox-mp-lower-id"
  printf '36 25 0:31 / / rw,relatime - overlay overlay rw,lowerdir=%s,upperdir=/data/overlay/upper,workdir=/data/overlay/work,uuid=on\\n' "$ROOT_LOWERDIR" > "$CASE/proc/self/mountinfo"
  if [ "$FOREIGN_LOWER" = 1 ]; then
    printf '39 25 0:34 / /unrelated ro,noload - ext4 /dev/mmcblk0p4 ro\\n' >> "$CASE/proc/self/mountinfo"
  fi
  printf '37 25 0:32 / %s ro,noload,relatime - ext4 /dev/mmcblk0p%s ro,data=ordered\\n' \\
    "$LOWER_MNT" "$LOWER_PART" >> "$CASE/proc/self/mountinfo"
  printf 'root=PARTUUID=%s rw console=ttyS0,115200\\n' "$SELECTED_PARTUUID" > "$CASE/proc/cmdline"
fi

cat > "$CASE/bin/findmnt" <<'WRAP'
#!/bin/sh
[ "$*" = "-no SOURCE /" ] || exit 1
if [ "@OVERLAY@" = 1 ]; then
  printf 'overlay\\n'
else
  printf '/dev/mmcblk0p@ACTIVE_PART@\\n'
fi
WRAP

cat > "$CASE/bin/dd" <<'WRAP'
#!/bin/sh
printf 'DD %s\\n' "$*" >> "@CALLS@"
args=
for arg in "$@"; do
  case "$arg" in
    if=/dev/mmcblk0|of=/dev/mmcblk0) args="$args ${arg%%=*}=@LOOP@" ;;
    if=/dev/mmcblk0p[1-4]|of=/dev/mmcblk0p[1-4])
      part=${arg##*mmcblk0p}
      args="$args ${arg%%=*}=${LOOP}p$part"
      ;;
    *) args="$args $arg" ;;
  esac
done
exec /bin/dd $args
WRAP

cat > "$CASE/bin/blkid" <<'WRAP'
#!/bin/sh
args=
for arg in "$@"; do
  case "$arg" in
    /dev/mmcblk0p[1-4])
      part=${arg##*mmcblk0p}
      args="$args ${LOOP}p$part"
      ;;
    *) args="$args $arg" ;;
  esac
done
exec /usr/sbin/blkid $args
WRAP

cat > "$CASE/bin/blockdev" <<'WRAP'
#!/bin/sh
args=
for arg in "$@"; do
  case "$arg" in
    /dev/mmcblk0p[1-4])
      part=${arg##*mmcblk0p}
      args="$args ${LOOP}p$part"
      ;;
    *) args="$args $arg" ;;
  esac
done
exec /usr/sbin/blockdev $args
WRAP

cat > "$CASE/bin/mount" <<'WRAP'
#!/bin/sh
printf 'MOUNT %s\\n' "$*" >> "@CALLS@"
args=
for arg in "$@"; do
  case "$arg" in
    /dev/mmcblk0p[1-4])
      part=${arg##*mmcblk0p}
      args="$args ${LOOP}p$part"
      ;;
    *) args="$args $arg" ;;
  esac
done
exec /usr/bin/mount $args
WRAP

cat > "$CASE/bin/reboot" <<'WRAP'
#!/bin/sh
printf 'REBOOT %s\\n' "$*" >> "@CALLS@"
exit 0
WRAP

cat > "$CASE/bin/mv" <<'WRAP'
#!/bin/sh
printf 'MV %s\\n' "$*" >> "@CALLS@"
if [ "${T586_LOOP_FAIL_SELECTOR:-0}" = 1 ]; then
  case "$*" in
    *extlinux.conf*) printf 'MVFAIL %s\\n' "$*" >> "@CALLS@"; exit 1 ;;
  esac
fi
exec /bin/mv "$@"
WRAP

cat > "$CASE/bin/albox-flash-stream" <<'WRAP'
#!/bin/sh
printf 'WRITER %s\\n' "$*" >> "@CALLS@"
@STREAM_HELPER@ "$@"
rc=$?
if [ "$#" -ge 4 ] && [ -r "$4" ]; then
  printf 'MAPPED_BYTES=%s\\n' "$(cat "$4")" >> "@CALLS@"
fi
exit $rc
WRAP
for wrapper in "$CASE"/bin/*; do chmod 0755 "$wrapper"; done

mount -t ext4 -o ro /dev/mmcblk0p@ACTIVE_PART@ "$CASE/active" || exit 1
mount -t ext4 -o ro /dev/mmcblk0p1 "$CASE/p1" || exit 1
ACTIVE_REFS=$(awk -v label="bsp-@ACTIVE_SLOT@" '$1 == "LABEL" { inside = ($2 == label) } inside && ($1 == "LINUX" || $1 == "FDT" || $1 == "INITRD") { print $2 }' "$CASE/p1/extlinux/extlinux.conf")
ACTIVE_REF=$(printf '%s\\n' "$ACTIVE_REFS" | head -1)
case "$ACTIVE_REF" in /boot/*) ACTIVE_TREE=/boot ;; */boot/*) ACTIVE_TREE=${ACTIVE_REF%%/boot/*}/boot ;; *) exit 1 ;; esac
ACTIVE_BOOT_BEFORE=$(find "$CASE/p1$ACTIVE_TREE" -type f -exec sha256sum {} \\; | sort | sha256sum | awk '{print $1}')
ACTIVE_ENTRY_BEFORE=$(awk -v label="bsp-@ACTIVE_SLOT@" '$1 == "LABEL" { inside = ($2 == label) } inside { print }' "$CASE/p1/extlinux/extlinux.conf" | sha256sum | awk '{print $1}')
P1_TREE_BEFORE=$(cd "$CASE/p1" && find . -print | sort | sha256sum | awk '{print $1}')
P1_FILES_BEFORE=$(cd "$CASE/p1" && find . -type f -exec sha256sum {} \\; | sort | sha256sum | awk '{print $1}')
umount "$CASE/p1" || exit 1
if [ "@EXTRA_ARG@" = "--status" ]; then
  mount -t ext4 -o rw "${LOOP}p1" "$CASE/boot" || exit 1
fi

sha256_range() {
  dd if="$DISK" bs=1M skip="$1" count="$2" status=none 2>/dev/null | sha256sum | awk '{print $1}'
}
MBR_BEFORE=$(sha256_range "$DISK" 0 1)
ACTIVE_BEFORE=$(sha256_range "$DISK" @ACTIVE_MIB@ 2048)
DATA_BEFORE=$(sha256_range "$DISK" @DATA_START_MIB@ @DATA_MIB@)

START=$(date +%s.%N)
UPGRADE_URL="$URL"
[ "@EXTRA_ARG@" = "--status" ] && UPGRADE_URL=
PATH="$CASE/bin:$PATH" ALBOX_LIB="@LIB@" ALBOX_STREAM_HELPER="$CASE/bin/albox-flash-stream" \\
  ALBOX_SYSFS="$CASE/sys" ALBOX_PROC="$CASE/proc" ALBOX_DEV=/dev ALBOX_MOUNTS=/proc/mounts \\
  ALBOX_LOWER_MNT="$LOWER_MNT" \\
  ALBOX_ACTIVE_ETC="$CASE/active/etc" ALBOX_LAYOUT_FILE="$CASE/active/etc/albox-rootfs-layout" \\
  ALBOX_INACTIVE_MNT="$CASE/inactive" ALBOX_P1_MNT="$CASE/p1" ALBOX_TMP="$WORK" \\
  ALBOX_IMAGE_SIZE="@SLOT_BYTES@" ALBOX_SLOT_SIZE_FILE="$CASE/no-slot-size" \\
  T586_LOOP_FAIL_SELECTOR="@FAIL_SELECTOR@" \\
  /bin/sh "$UPGRADE" $UPGRADE_URL @EXTRA_ARG@ > "$CASE/upgrade.out" 2>&1
RC=$?
END=$(date +%s.%N)
cat "$CASE/upgrade.out"
ELAPSED=$(awk -v a="$START" -v b="$END" 'BEGIN { printf "%.3f", b - a }')
MBPS=$(awk -v e="$ELAPSED" -v s="@SLOT_BYTES@" 'BEGIN { printf "%.1f", s / 1048576 / e }')
echo "RC=$RC"
echo "WRITE_SECONDS=$ELAPSED"
echo "MBPS=$MBPS"
umount "$CASE/active" || exit 1

if [ "@SHORT_MODE@" = 1 ]; then
  if [ "@EXPECT_REFUSE@" = 1 ]; then
    grep -Eq "$REFUSE_PATTERN" "$CASE/upgrade.out" && echo "REFUSAL_MATCH=yes" || echo "REFUSAL_MATCH=no"
  elif [ "@EXTRA_ARG@" = "--status" ]; then
    grep -q '^state=selected-bsp-@ACTIVE_SLOT@$' "$CASE/upgrade.out" && echo "STATUS_MATCH=yes" || echo "STATUS_MATCH=no"
    grep -Eq "^[^ ]+ $CASE/boot ext4 rw" /proc/mounts && echo "BOOT_STILL_MOUNTED=yes" || echo "BOOT_STILL_MOUNTED=no"
  else
    grep -q '^TEST active=' "$CASE/upgrade.out" && echo "TEST_MATCH=yes" || echo "TEST_MATCH=no"
  fi
  MBR_AFTER=$(sha256_range "$DISK" 0 1)
  ACTIVE_AFTER=$(sha256_range "$DISK" @ACTIVE_MIB@ 2048)
  DATA_AFTER=$(sha256_range "$DISK" @DATA_START_MIB@ @DATA_MIB@)
  [ "$MBR_BEFORE" = "$MBR_AFTER" ] && echo "MBR_SAME=yes" || echo "MBR_SAME=no"
  [ "$ACTIVE_BEFORE" = "$ACTIVE_AFTER" ] && echo "ACTIVE_SAME=yes" || echo "ACTIVE_SAME=no"
  [ "$DATA_BEFORE" = "$DATA_AFTER" ] && echo "DATA_SAME=yes" || echo "DATA_SAME=no"
  if [ "@EXTRA_ARG@" = "--status" ]; then
    P1_AFTER_MNT="$CASE/boot"
  else
    mount -t ext4 -o ro "${LOOP}p1" "$CASE/p1" || exit 1
    P1_AFTER_MNT="$CASE/p1"
  fi
  P1_TREE_AFTER=$(cd "$P1_AFTER_MNT" && find . -print | sort | sha256sum | awk '{print $1}')
  P1_FILES_AFTER=$(cd "$P1_AFTER_MNT" && find . -type f -exec sha256sum {} \\; | sort | sha256sum | awk '{print $1}')
  [ "$P1_TREE_BEFORE" = "$P1_TREE_AFTER" ] && [ "$P1_FILES_BEFORE" = "$P1_FILES_AFTER" ] && echo "P1_TREE_SAME=yes" || echo "P1_TREE_SAME=no"
  head -1 "$P1_AFTER_MNT/extlinux/extlinux.conf"
  grep -q '^DEFAULT bsp-@ACTIVE_SLOT@$' "$P1_AFTER_MNT/extlinux/extlinux.conf" && echo "SELECTOR_SAME=yes" || echo "SELECTOR_SAME=no"
  if [ "$P1_AFTER_MNT" = "$CASE/p1" ]; then umount "$CASE/p1" || exit 1; fi
  echo "CID_NOISE=$(grep -Eci 'can.t open|cannot open' "$CASE/upgrade.out" || true)"
  echo "REBOOT_CALLS=$(grep -c '^REBOOT ' "$CALLS" || true)"
  echo "WRITER_CALLS=$(grep -c '^WRITER ' "$CALLS" || true)"
  echo "MOUNT_RO_CALLS=$(grep -cE '^MOUNT -t ext4 -o ro(,noload)? ' "$CALLS" || true)"

  rm -f /dev/mmcblk0 /dev/mmcblk0p1 /dev/mmcblk0p2 /dev/mmcblk0p3 /dev/mmcblk0p4
  chmod -R a+rwX "$CASE" 2>/dev/null || true
  exit 0
fi

MAPPED_BYTES=$(grep '^MAPPED_BYTES=' "$CALLS" | tail -1 | cut -d= -f2)
echo "MAPPED_BYTES=${MAPPED_BYTES:-none}"
MAPPED_MATCH=yes
while read -r first last; do
  actual=$(dd if="${LOOP}p@INACTIVE_PART@" bs=4096 skip="$first" count=$((last - first + 1)) status=none 2>/dev/null | sha256sum | awk '{print $1}')
  expected=$(dd if="$PAYLOAD" bs=4096 skip="$first" count=$((last - first + 1)) status=none 2>/dev/null | sha256sum | awk '{print $1}')
  [ "$actual" = "$expected" ] || MAPPED_MATCH=no
done < "@RANGES_FILE@"
echo "MAPPED_MATCH=$MAPPED_MATCH"

AA_SHA=$(sha256sum "@AA_BLOCK@" | awk '{print $1}')
GAP_PRESERVED=yes
while read -r first; do
  actual=$(dd if="${LOOP}p@INACTIVE_PART@" bs=4096 skip="$first" count=1 status=none 2>/dev/null | sha256sum | awk '{print $1}')
  [ "$actual" = "$AA_SHA" ] || GAP_PRESERVED=no
done < "@GAP_FILE@"
echo "GAP_PRESERVED=$GAP_PRESERVED"

/usr/sbin/e2fsck -fn "${LOOP}p@INACTIVE_PART@" > "$CASE/fsck.out" 2>&1
echo "FSCK_RC=$?"
cat "$CASE/fsck.out"

mount -t ext4 -o ro "${LOOP}p@INACTIVE_PART@" "$CASE/inactive" || exit 1
cmp -s "@BOOT_SOURCE@/boot/vmlinuz-6.18.53-ophub" "$CASE/inactive/boot/vmlinuz-6.18.53-ophub"
echo "STAGED_SOURCE_MATCH=$?"

mount -t ext4 -o ro "${LOOP}p1" "$CASE/p1" || exit 1
head -1 "$CASE/p1/extlinux/extlinux.conf"
ACTIVE_BOOT_AFTER=$(find "$CASE/p1$ACTIVE_TREE" -type f -exec sha256sum {} \\; | sort | sha256sum | awk '{print $1}')
[ "$ACTIVE_BOOT_BEFORE" = "$ACTIVE_BOOT_AFTER" ] && echo "ACTIVE_BOOT_SAME=yes" || echo "ACTIVE_BOOT_SAME=no"
ACTIVE_ENTRY_AFTER=$(awk -v label="bsp-@ACTIVE_SLOT@" '$1 == "LABEL" { inside = ($2 == label) } inside { print }' "$CASE/p1/extlinux/extlinux.conf" | sha256sum | awk '{print $1}')
[ "$ACTIVE_ENTRY_BEFORE" = "$ACTIVE_ENTRY_AFTER" ] && echo "ACTIVE_ENTRY_SAME=yes" || echo "ACTIVE_ENTRY_SAME=no"
echo "LEAKED_TEMPS=$(find "$CASE/p1/slots" -name '.boot.*' -type d 2>/dev/null | wc -l)"
cmp -s "$CASE/p1/slots/@INACTIVE_SLOT@/@STAMP@/boot/vmlinuz-6.18.53-ophub" \\
  "$CASE/inactive/boot/vmlinuz-6.18.53-ophub"
echo "P1_STAGED_MATCH=$?"
umount "$CASE/p1" || exit 1
umount "$CASE/inactive" || exit 1

MBR_AFTER=$(sha256_range "$DISK" 0 1)
ACTIVE_AFTER=$(sha256_range "$DISK" @ACTIVE_MIB@ 2048)
DATA_AFTER=$(sha256_range "$DISK" @DATA_START_MIB@ @DATA_MIB@)
[ "$MBR_BEFORE" = "$MBR_AFTER" ] && echo "MBR_SAME=yes" || echo "MBR_SAME=no"
[ "$ACTIVE_BEFORE" = "$ACTIVE_AFTER" ] && echo "ACTIVE_SAME=yes" || echo "ACTIVE_SAME=no"
[ "$DATA_BEFORE" = "$DATA_AFTER" ] && echo "DATA_SAME=yes" || echo "DATA_SAME=no"
grep -c '^WRITE: progress @SLOT_BYTES@/@SLOT_BYTES@ (100%)' "$CASE/upgrade.out" | sed 's/^/FINAL_PROGRESS=/'
echo "CID_NOISE=$(grep -Eci 'can.t open|cannot open' "$CASE/upgrade.out" || true)"
echo "REBOOT_CALLS=$(grep -c '^REBOOT ' "$CALLS" || true)"
echo "WRITER_CALLS=$(grep -c '^WRITER ' "$CALLS" || true)"
rm -f /dev/mmcblk0 /dev/mmcblk0p1 /dev/mmcblk0p2 /dev/mmcblk0p3 /dev/mmcblk0p4
chmod -R a+rwX "$CASE" 2>/dev/null || true
awk '$3 == "devtmpfs" { found=1 } END { exit found }' /proc/mounts || { echo "ABORT: host devtmpfs mounted" >&2; exit 99; }
exit 0
"""


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def prepare_case(case):
    for directory in (
        case / "bin", case / "work", case / "active", case / "inactive",
        case / "p1", case / "verify", case / "sys/block/mmcblk0/device",
        case / "sys/block/mmcblk0/mmcblk0p1", case / "sys/block/mmcblk0/mmcblk0p2",
        case / "sys/block/mmcblk0/mmcblk0p3", case / "sys/block/mmcblk0/mmcblk0p4",
        case / "sys/block/mmcblk1/device",
    ):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o777)


def bmap_ranges(path):
    ranges = []
    for node in ET.parse(path).getroot().find("BlockMap"):
        text = node.text.strip()
        first, last = (int(value) for value in text.split("-")) if "-" in text else (int(text), int(text))
        ranges.append((first, last))
    return ranges


def ext4_cat(image, name):
    result = subprocess.run(
        [str(DOCKER), "debugfs", "-R", "cat /%s" % name, str(image)],
        capture_output=True, check=True,
    )
    return result.stdout


def deployed_payload(slot, directory, rootfs, bmap):
    slot_dir = directory / ("slot-" + slot)
    slot_dir.mkdir(parents=True, exist_ok=True)
    plain = pathlib.Path(str(rootfs).replace(".rootfs.gz", ".rootfs"))
    if not plain.is_file():
        plain = slot_dir / ("deployed-" + rootfs.name[:-3])
        with gzip.open(rootfs, "rb") as source, open(plain, "wb") as target:
            shutil.copyfileobj(source, target, 1 << 20)
        print("DEPLOYED payload: decompressed %s -> %s" % (rootfs.name, plain.name))
    ranges = bmap_ranges(bmap)
    metadata = c2.metadata_blocks(plain)
    uncovered = [block for block in sorted(metadata)
                 if not any(first <= block <= last for first, last in ranges)]
    print("METADATA_COVERAGE slot=%s blocks=%d uncovered=%d" % (slot, len(metadata), len(uncovered)))
    if uncovered:
        raise RuntimeError("ext4 metadata outside bmap ranges for %s: %s" % (slot, uncovered[:10]))
    stage = slot_dir / "stage"
    for source, target in (
        ("boot/vmlinuz-6.18.53-ophub", "boot/vmlinuz-6.18.53-ophub"),
        ("boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb",
         "boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb"),
        ("boot/albox-mp-initramfs.cpio.gz", "boot/albox-mp-initramfs.cpio.gz"),
        ("boot/extlinux/extlinux.conf", "boot/extlinux/extlinux.conf"),
    ):
        path = stage / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(ext4_cat(plain, source))
    return {"payload": plain, "compressed": rootfs, "bmap": bmap, "ranges": ranges, "stage": stage}


def payload_name(slot):
    return "solovox-albox-image-simple-graphics-duo-rootfs-%s-%s.rootfs" % (slot, STAMP)


def selector_text(slot, initrd=True, append_mode="ro"):
    other = "B" if slot == "A" else "A"
    partuuid = "02" if slot == "A" else "03"
    other_uuid = "03" if slot == "A" else "02"
    initrd_line = "  INITRD /boot/albox-mp-initramfs.cpio.gz\n" if initrd else ""
    return """DEFAULT bsp-%s
TIMEOUT 30

LABEL bsp-%s
  LINUX /boot/vmlinuz-6.18.53-ophub
  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
  APPEND root=PARTUUID=abcd1234-%s rw

LABEL bsp-%s
  LINUX /boot/vmlinuz-6.18.53-ophub
  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
%s  APPEND root=PARTUUID=abcd1234-%s %s
""" % (other, other, other_uuid, slot, initrd_line, partuuid, append_mode)


def slot_payload(slot, directory):
    slot_dir = directory / ("slot-" + slot)
    stage = slot_dir / "stage"
    name = payload_name(slot)
    payload = slot_dir / name
    part = "02" if slot == "A" else "03"
    for path, content in (
        (stage / "etc/albox-rootfs-layout", "duo\n"),
        (stage / "etc/albox-build", STAMP + "\n"),
        (stage / "etc/fstab", "PARTUUID=abcd1234-%s / ext4 ro,noatime 0 1\n" % part),
        (stage / "boot/vmlinuz-6.18.53-ophub", ("kernel-%s-%s\n" % (slot, STAMP)).encode() + b"K" * (42 * MIB)),
        (stage / "boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb", ("dtb-%s-%s\n" % (slot, STAMP)).encode() + b"D" * (3 * MIB)),
        (stage / "boot/albox-mp-initramfs.cpio.gz", ("initramfs-%s-%s\n" % (slot, STAMP)).encode() + b"I" * (2 * MIB)),
        (stage / "boot/extlinux/extlinux.conf", selector_text(slot)),
    ):
        write(path, content)
    subprocess.run(["truncate", "-s", str(SLOT_BYTES), str(payload)], check=True)
    subprocess.run(
        ["/usr/sbin/mkfs.ext4", "-q", "-F", "-L", "rootfs-" + slot, "-U", UUIDS[slot],
         "-d", str(stage), str(payload)],
        check=True,
    )
    metadata = c2.metadata_blocks(payload)
    bmap = slot_dir / (name + ".bmap")
    subprocess.run(["bmaptool", "create", "-o", str(bmap), str(payload)], check=True)
    ranges = bmap_ranges(bmap)
    uncovered = [block for block in sorted(metadata)
                 if not any(first <= block <= last for first, last in ranges)]
    print("METADATA_COVERAGE slot=%s blocks=%d uncovered=%d" % (slot, len(metadata), len(uncovered)))
    if uncovered:
        raise RuntimeError("ext4 metadata outside bmap ranges for %s: %s" % (slot, uncovered[:10]))
    compressed = slot_dir / (name + ".gz")
    with open(payload, "rb") as source, gzip.open(compressed, "wb", compresslevel=1) as out:
        shutil.copyfileobj(source, out, 1 << 20)
    return {"payload": payload, "compressed": compressed, "bmap": bmap, "ranges": ranges, "stage": stage}


def small_fs(path, size, label, uuid, files):
    stage = path.parent / (path.name + ".stage")
    shutil.rmtree(stage, ignore_errors=True)
    for name, content in files.items():
        write(stage / name, content)
    subprocess.run(["truncate", "-s", str(size), str(path)], check=True)
    subprocess.run(
        ["/usr/sbin/mkfs.ext4", "-q", "-F", "-L", label, "-U", uuid, "-d", str(stage), str(path)],
        check=True,
    )


def write_partition(disk, offset, image):
    with open(image, "rb") as source, open(disk, "r+b") as target:
        target.seek(offset)
        shutil.copyfileobj(source, target, 1 << 20)


def make_disk(path, active, slots, work, data_bytes=DATA_BYTES, disk_size=DISK_SIZE,
              data_start=None, data_label="data", preloaded=False,
              unreclaimable=False, boot_bytes=BOOT_BYTES, part_starts=PART_STARTS):
    if data_start is None:
        data_start = part_starts[3]
    slot_dir = work / ("disk-" + active)
    slot_dir.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as target:
        target.truncate(disk_size)
        target.seek(440)
        target.write(bytes((0x34, 0x12, 0xCD, 0xAB)))
        target.seek(446)
        for index, start in enumerate(part_starts):
            size = boot_bytes if index == 0 else SLOT_BYTES if index in (1, 2) else data_bytes
            if index == 3:
                start = data_start
            target.write(bytes((0x80 if index == 0 else 0x00, 0xFE, 0xFF, 0xFF, 0x83, 0xFE, 0xFF, 0xFF)))
            target.write(struct.pack("<II", start // 512, size // 512))
        target.seek(510)
        target.write(b"\x55\xaa")
        target.seek(SPL_START)
        target.write(b"SPL-SENTINEL")

    boot = slot_dir / "boot.ext4"
    boot_files = {
        "extlinux/extlinux.conf": "DEFAULT bsp-%s\nTIMEOUT 30\n\nLABEL bsp-A\n  LINUX /boot/vmlinuz-6.18.53-ophub\n  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n  APPEND root=PARTUUID=abcd1234-02 rw\n\nLABEL bsp-B\n  LINUX /boot/vmlinuz-6.18.53-ophub\n  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n  APPEND root=PARTUUID=abcd1234-03 rw\n" % active,
        "boot/vmlinuz-6.18.53-ophub": b"initial-kernel\n" + b"K" * (42 * MIB),
        "boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb": b"initial-dtb\n" + b"D" * (3 * MIB),
    }
    if preloaded:
        inactive = "B" if active == "A" else "A"
        boot_files["slots/%s/old/boot/vmlinuz-6.18.53-ophub" % inactive] = b"old\n" + b"K" * (42 * MIB)
        boot_files["slots/%s/old/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb" % inactive] = b"old-dtb\n" + b"D" * (3 * MIB)
        boot_files["slots/%s/old/.boot.591/leak" % inactive] = b"L" * (4 * MIB)
    if unreclaimable:
        boot_files["unrelated/filler"] = b"F" * UNRECLAIMABLE_FILLER_BYTES
    small_fs(boot, boot_bytes, "boot", BOOT_UUID, boot_files)
    data = slot_dir / "data.ext4"
    small_fs(data, data_bytes, data_label, DATA_UUID, {"marker": "DATA-SENTINEL\n"})
    inactive = "B" if active == "A" else "A"
    write_partition(path, part_starts[0], boot)
    write_partition(path, part_starts[1], slots["A"]["payload"])
    write_partition(path, part_starts[2], slots["B"]["payload"])
    write_partition(path, data_start, data)

    mapped = set()
    for first, last in slots[inactive]["ranges"]:
        mapped.update(range(first, last + 1))
    gap_file = slot_dir / "gaps"
    with open(gap_file, "w") as out:
        for block in range(GAP_FIRST, GAP_FIRST + GAP_COUNT):
            if block not in mapped:
                out.write("%d\n" % block)
    aa_block = bytes((0xAA,)) * 4096
    inactive_start = part_starts[2] if inactive == "B" else part_starts[1]
    with open(path, "r+b") as target:
        for line in gap_file.read_text().splitlines():
            target.seek(inactive_start + int(line) * 4096)
            target.write(aa_block)
        target.truncate(disk_size)
    ranges_file = slot_dir / "ranges"
    ranges_file.write_text("".join("%d %d\n" % pair for pair in slots[inactive]["ranges"]))
    return {"ranges": ranges_file, "gaps": gap_file, "dir": slot_dir}


def runner_for(case, loop, disk, url, slot, active, gap_data, stream_helper, fail_selector,
                stamp=STAMP, data_mib=DATA_BYTES // MIB, extra_arg="", short_mode=False,
                expect_refuse=False, refuse_pattern="", upgrade=UPGRADE,
                part_starts=PART_STARTS, overlay=False, lower_part=None,
                selected_partuuid=None, lower_id=None, root_lowerdir=None,
                foreign_lower_mount=False):
    inactive = "B" if active == "A" else "A"
    active_part = "2" if active == "A" else "3"
    values = {
        "@CASE@": str(case),
        "@LOOP@": loop,
        "@DISK@": str(disk),
        "@URL@": url,
        "@PAYLOAD@": str(slot["payload"]),
        "@CALLS@": str(case / "calls"),
        "@UPGRADE@": str(upgrade),
        "@ACTIVE_PART@": "2" if active == "A" else "3",
        "@INACTIVE_PART@": "3" if active == "A" else "2",
        "@ACTIVE_MIB@": str(part_starts[1] // MIB if active == "A" else part_starts[2] // MIB),
        "@DATA_START_MIB@": str(part_starts[3] // MIB),
        "@ACTIVE_SLOT@": active,
        "@INACTIVE_SLOT@": inactive,
        "@STAMP@": stamp,
        "@CID@": CID,
        "@OTHER_CID@": "fedcba0987654321fedcba0987654321",
        "@BOOT_UUID@": BOOT_UUID,
        "@DATA_UUID@": DATA_UUID,
        "@A_UUID@": UUIDS["A"],
        "@B_UUID@": UUIDS["B"],
        "@WORK@": str(case / "work"),
        "@SLOT_BYTES@": str(SLOT_BYTES),
        "@RANGES_FILE@": str(gap_data["ranges"]),
        "@GAP_FILE@": str(gap_data["gaps"]),
        "@AA_BLOCK@": str(gap_data["dir"] / "aa.block"),
        "@BOOT_SOURCE@": str(slot["stage"]),
        "@STREAM_HELPER@": str(stream_helper),
        "@LIB@": str(COMMON / "albox-writer-lib.sh"),
        "@FAIL_SELECTOR@": "1" if fail_selector else "0",
        "@EXTRA_ARG@": extra_arg,
        "@SHORT_MODE@": "1" if short_mode else "0",
        "@EXPECT_REFUSE@": "1" if expect_refuse else "0",
        "@REFUSE_PATTERN@": refuse_pattern,
        "@DATA_MIB@": str(data_mib),
        "@OVERLAY@": "1" if overlay else "0",
        "@LOWER_MNT@": str(case / "lower"),
        "@LOWER_PART@": lower_part or active_part,
        "@SELECTED_PARTUUID@": selected_partuuid or ("abcd1234-0" + active_part),
        "@LOWER_ID@": lower_id or (active + "-" + ("a" if active == "A" else "b") * 64),
        "@ROOT_LOWERDIR@": root_lowerdir or "/oldroot",
        "@FOREIGN_LOWER@": "1" if foreign_lower_mount else "0",
    }
    (gap_data["dir"] / "aa.block").write_bytes(bytes((0xAA,)) * 4096)
    script = RUNNER
    for key, value in values.items():
        script = script.replace(key, value)
    path = case / ("run-legacy.sh" if part_starts != PART_STARTS else "run.sh")
    path.write_text(script)
    path.chmod(0o755)
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", action="store_true", help="build synthetic 2 GiB duo payloads locally")
    parser.add_argument("--wic")
    for slot in ("A", "B"):
        parser.add_argument("--rootfs-" + slot.lower())
        parser.add_argument("--bmap-" + slot.lower())
    args = parser.parse_args()
    reexec = privileged_reexec()
    if reexec is not None:
        return reexec.returncode
    if os.environ.get("ALBOX_LOOP_REEXEC") == "1":
        for line in Path("/proc/mounts").read_text().splitlines():
            fields = line.split()
            if len(fields) >= 3 and fields[2] == "devtmpfs":
                raise AssertionError(f"host devtmpfs mounted (main): {line}")
    if not args.fixture and not all(
        (args.wic, args.rootfs_a, args.bmap_a, args.rootfs_b, args.bmap_b)
    ):
        parser.error("--wic and all --rootfs-{a,b}/--bmap-{a,b} are required without --fixture")

    shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True)
    serve_root = SCRATCH / "serve"
    serve_root.mkdir()
    work = SCRATCH / "work"
    work.mkdir()
    slots = {}
    if args.fixture:
        stamp = STAMP
        for slot in ("A", "B"):
            slots[slot] = slot_payload(slot, serve_root)
    else:
        wic = pathlib.Path(args.wic).resolve()
        if not wic.is_file() or wic.stat().st_size != DISK_SIZE:
            parser.error("missing or wrong-size WIC: %s" % wic)
        stamps = set()
        for slot in ("A", "B"):
            rootfs = pathlib.Path(getattr(args, "rootfs_" + slot.lower())).resolve()
            bmap = pathlib.Path(getattr(args, "bmap_" + slot.lower())).resolve()
            for path in (rootfs, bmap):
                if not path.is_file():
                    parser.error("missing artifact: %s" % path)
            match = re.search(r"-(\d{14})\.rootfs\.gz$", rootfs.name)
            if not match:
                parser.error("rootfs.gz name has no YYYYmmddHHMMSS stamp: %s" % rootfs.name)
            stamps.add(match.group(1))
            slots[slot] = deployed_payload(slot, work, rootfs, bmap)
        if len(stamps) != 1:
            parser.error("A and B payload stamps differ: %s" % sorted(stamps))
        stamp = stamps.pop()
        print("DEPLOYED duo payloads: slots A/B, stamp=%s, WIC=%d bytes" % (stamp, wic.stat().st_size))
    for slot in ("A", "B"):
        for source in (slots[slot]["compressed"], slots[slot]["bmap"]):
            (serve_root / source.name).symlink_to(source)

    server = QuietServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(serve_root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    stream_helper = work / "albox-flash-stream"
    subprocess.run(
        ["gcc", "-O2", "-static", "-Wall", "-Wextra", "-Werror", str(STREAM_SRC), "-o", str(stream_helper)],
        check=True,
    )

    upgrade_markers_a = ("RC=0", "UPGRADE-OK active=A selected=B", "REBOOT-REQUEST",
                         "DEFAULT bsp-B", "MAPPED_MATCH=yes", "GAP_PRESERVED=yes",
                         "FSCK_RC=0", "STAGED_SOURCE_MATCH=0", "P1_STAGED_MATCH=0",
                         "MBR_SAME=yes", "ACTIVE_SAME=yes", "DATA_SAME=yes",
                         "FINAL_PROGRESS=1", "REBOOT_CALLS=1", "CID_NOISE=0")
    upgrade_markers_b = tuple(marker.replace("A selected=B", "B selected=A")
                              .replace("DEFAULT bsp-B", "DEFAULT bsp-A")
                              for marker in upgrade_markers_a)
    grown = {"data_bytes": GROWN_DATA_BYTES, "disk_size": GROWN_DISK_SIZE,
             "data_mib": GROWN_DATA_BYTES // MIB}
    refusal_markers = ("REFUSAL_MATCH=yes", "MBR_SAME=yes", "ACTIVE_SAME=yes", "DATA_SAME=yes",
                       "SELECTOR_SAME=yes", "CID_NOISE=0", "REBOOT_CALLS=0", "WRITER_CALLS=0")
    scenarios = (
        ("space-refuse", "A", False, 1,
         ("RC=1", "p1 boot space insufficient", "P1_TREE_SAME=yes", "SELECTOR_SAME=yes",
          "REBOOT_CALLS=0"), {"unreclaimable": True, "short_mode": True,
                               "expect_refuse": True, "refuse_pattern": "p1 boot space insufficient"}),
        ("space-prune", "A", False, 0, upgrade_markers_a +
         ("ACTIVE_BOOT_SAME=yes", "ACTIVE_ENTRY_SAME=yes", "LEAKED_TEMPS=0"), {"preloaded": True}),
        ("upgrade-a-to-b", "A", False, 0, upgrade_markers_a, {}),
        ("upgrade-b-to-a", "B", False, 0, upgrade_markers_b, {}),
        ("selector-fault", "A", True, 1, ("RC=1", "selector rename failed", "DEFAULT bsp-A",
                                         "MBR_SAME=yes", "ACTIVE_SAME=yes", "DATA_SAME=yes",
                                         "REBOOT_CALLS=0"), {}),
        ("status-p1-rw-mounted", "A", False, 0,
         ("RC=0", "STATUS_MATCH=yes", "BOOT_STILL_MOUNTED=yes", "MBR_SAME=yes",
          "ACTIVE_SAME=yes", "DATA_SAME=yes", "P1_TREE_SAME=yes", "SELECTOR_SAME=yes",
          "CID_NOISE=0", "REBOOT_CALLS=0", "WRITER_CALLS=0", "MOUNT_RO_CALLS=0"),
         {"extra_arg": "--status", "short_mode": True}),
        ("grown-data-test", "A", False, 0,
         ("RC=0", "TEST active=A inactive=B", "TEST_MATCH=yes", "MBR_SAME=yes", "ACTIVE_SAME=yes",
          "DATA_SAME=yes", "SELECTOR_SAME=yes", "CID_NOISE=0", "REBOOT_CALLS=0", "WRITER_CALLS=0"),
         dict(grown, extra_arg="--test", short_mode=True)),
        ("grown-upgrade-a-to-b", "A", False, 0, upgrade_markers_a + ("WRITER_CALLS=1",), grown),
        ("grown-refuse-moved-start", "A", False, 1, refusal_markers,
         dict(grown, data_start=PART_STARTS[3] + 512, short_mode=True, expect_refuse=True,
              refuse_pattern="data start mismatch|LABEL mismatch|PARTUUID mismatch")),
        ("grown-refuse-undersize", "A", False, 1, refusal_markers,
         {"data_bytes": UNDERSIZE_DATA_BYTES, "disk_size": PART_STARTS[3] + UNDERSIZE_DATA_BYTES,
          "data_mib": UNDERSIZE_DATA_BYTES // MIB, "short_mode": True, "expect_refuse": True,
          "refuse_pattern": "size too small"}),
        ("grown-refuse-wrong-label", "A", False, 1, refusal_markers,
         dict(grown, data_label="not-data", short_mode=True, expect_refuse=True,
              refuse_pattern="LABEL mismatch")),
        ("overlay-grown-test-a", "A", False, 0,
         ("RC=0", "TEST active=A inactive=B", "TEST_MATCH=yes", "MBR_SAME=yes", "ACTIVE_SAME=yes",
          "DATA_SAME=yes", "SELECTOR_SAME=yes", "CID_NOISE=0", "REBOOT_CALLS=0", "WRITER_CALLS=0"),
         dict(grown, overlay=True, extra_arg="--test", short_mode=True)),
        ("overlay-grown-test-b", "B", False, 0,
         ("RC=0", "TEST active=B inactive=A", "TEST_MATCH=yes", "MBR_SAME=yes", "ACTIVE_SAME=yes",
          "DATA_SAME=yes", "SELECTOR_SAME=yes", "CID_NOISE=0", "REBOOT_CALLS=0", "WRITER_CALLS=0"),
         dict(grown, overlay=True, extra_arg="--test", short_mode=True)),
        ("overlay-init-lowerdir-test", "A", False, 0,
         ("RC=0", "TEST active=A inactive=B", "TEST_MATCH=yes", "MBR_SAME=yes", "ACTIVE_SAME=yes",
          "DATA_SAME=yes", "SELECTOR_SAME=yes", "CID_NOISE=0", "REBOOT_CALLS=0", "WRITER_CALLS=0"),
         dict(grown, overlay=True, root_lowerdir="/oldroot", extra_arg="--test", short_mode=True)),
        ("overlay-grown-upgrade-a-to-b", "A", False, 0, upgrade_markers_a, dict(grown, overlay=True)),
        ("overlay-grown-upgrade-b-to-a", "B", False, 0, upgrade_markers_b, dict(grown, overlay=True)),
        ("overlay-refuse-lower-source", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, lower_part="4", short_mode=True, expect_refuse=True,
              refuse_pattern="root is not a duo slot")),
        ("overlay-refuse-root-lowerdir", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, root_lowerdir="/unrelated", short_mode=True,
              expect_refuse=True, refuse_pattern="MP overlay root is not bound to the verified lower mount")),
        ("overlay-refuse-root-lowerdir-foreign", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, root_lowerdir="/unrelated", foreign_lower_mount=True,
              short_mode=True, expect_refuse=True,
              refuse_pattern="MP overlay root is not bound to the verified lower mount")),
        ("overlay-refuse-lower-id", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, lower_id="B-" + "c" * 64, short_mode=True, expect_refuse=True,
              refuse_pattern="MP lower ID does not match slot A")),
        ("overlay-refuse-selector", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, selected_partuuid="abcd1234-03", short_mode=True,
              expect_refuse=True, refuse_pattern="root selector PARTUUID does not match MP lower")),
        ("overlay-refuse-data-start", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, data_start=PART_STARTS[3] + 512, short_mode=True,
              expect_refuse=True, refuse_pattern="data start mismatch|PARTUUID mismatch")),
        ("overlay-refuse-data-size", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, data_bytes=UNDERSIZE_DATA_BYTES,
              disk_size=PART_STARTS[3] + UNDERSIZE_DATA_BYTES,
              data_mib=UNDERSIZE_DATA_BYTES // MIB, short_mode=True, expect_refuse=True,
              refuse_pattern="size too small")),
        ("overlay-refuse-data-overrun", "A", False, 1, refusal_markers,
         dict(grown, overlay=True, data_bytes=GROWN_DATA_BYTES + 4096,
              data_mib=GROWN_DATA_BYTES // MIB, short_mode=True, expect_refuse=True,
              refuse_pattern="data partition exceeds disk|PARTUUID mismatch")),
    )
    failed = []
    for name, active, fail_selector, expect_rc, markers, opts in scenarios:
        if not args.fixture and opts.get("data_bytes", DATA_BYTES) != DATA_BYTES:
            print("SKIP loop %s: grown/undersized data requires --fixture" % name)
            continue
        case = SCRATCH / name
        case.mkdir(parents=True)
        case.chmod(0o777)
        prepare_case(case)
        disk = case / "disk.img"
        inactive = "B" if active == "A" else "A"
        url = "http://127.0.0.1:%d/%s" % (port, slots[inactive]["compressed"].name)
        gap_data = make_disk(
            disk, active, slots, work,
            data_bytes=opts.get("data_bytes", DATA_BYTES),
            disk_size=opts.get("disk_size", DISK_SIZE),
            data_start=opts.get("data_start", PART_STARTS[3]),
            data_label=opts.get("data_label", "data"),
            preloaded=opts.get("preloaded", False),
            unreclaimable=opts.get("unreclaimable", False),
        )
        if os.geteuid() == 0:
            ensure_loop_device()
        setup = subprocess.run(
            ["/usr/sbin/losetup", "-fP", "--show", str(disk)],
            capture_output=True, text=True, check=True,
        )
        loop = setup.stdout.strip()
        loop_nodes = loop_partition_nodes(loop)
        for _ in range(100):
            if all(pathlib.Path(loop + "p%s" % part).exists() for part in (1, 2, 3, 4)):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("loop partitions were not scanned: " + loop)
        container_name = "t586-upgrade-%s-%d" % (name, os.getpid())
        script = runner_for(
            case, loop, disk, url, slots[inactive], active, gap_data,
            stream_helper, fail_selector, stamp=stamp,
            data_mib=opts.get("data_mib", DATA_BYTES // MIB),
            extra_arg=opts.get("extra_arg", ""),
            short_mode=opts.get("short_mode", False),
            expect_refuse=opts.get("expect_refuse", False),
            refuse_pattern=opts.get("refuse_pattern", ""),
            overlay=opts.get("overlay", False),
            lower_part=opts.get("lower_part"),
            selected_partuuid=opts.get("selected_partuuid"),
            lower_id=opts.get("lower_id"),
            root_lowerdir=opts.get("root_lowerdir"),
            foreign_lower_mount=opts.get("foreign_lower_mount", False),
        )
        output = ""
        try:
            if name == "space-prune":
                legacy_disk = case / "legacy-disk.img"
                legacy_gap = make_disk(
                    legacy_disk, active, slots, work, disk_size=LEGACY_DISK_SIZE,
                    boot_bytes=LEGACY_BOOT_BYTES, part_starts=LEGACY_PART_STARTS,
                    preloaded=True,
                )
                if os.geteuid() == 0:
                    ensure_loop_device()
                legacy_setup = subprocess.run(
                    ["/usr/sbin/losetup", "-fP", "--show", str(legacy_disk)],
                    capture_output=True, text=True, check=True,
                )
                legacy_loop = legacy_setup.stdout.strip()
                legacy_nodes = loop_partition_nodes(legacy_loop)
                try:
                    for _ in range(100):
                        if all(pathlib.Path(legacy_loop + "p%s" % part).exists() for part in (1, 2, 3, 4)):
                            break
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("legacy loop partitions were not scanned: " + legacy_loop)
                    old_updater = SCRATCH / "pre-t608-albox-upgrade"
                    old_updater.write_bytes(subprocess.run(
                        ["git", "show", "%s:meta-solovox/recipes-core/albox-upgrade/files/albox-upgrade" % PRE_T608_REV],
                        check=True, capture_output=True).stdout)
                    legacy_script = runner_for(
                        case, legacy_loop, legacy_disk, url, slots[inactive], active, legacy_gap,
                        stream_helper, False, stamp=stamp, upgrade=old_updater,
                        part_starts=LEGACY_PART_STARTS,
                    )
                    red = run_scenario(
                        ["docker", "run", "--rm", "--privileged", "--user", "0", "--network", "host",
                         "--device", legacy_loop] +
                        [arg for part in (1, 2, 3, 4) for arg in ("--device", legacy_loop + "p%s" % part)] +
                        ["-v", "%s:%s" % (ROOT, ROOT), "-w", str(ROOT), CONTAINER,
                         "/bin/sh", str(legacy_script)])
                    red_output = red.stdout + red.stderr
                    print("RED pre-T608 updater on 128 MiB p1: " + " | ".join(
                        line for line in red_output.splitlines()
                        if "No space left" in line or "cannot copy inactive" in line
                        or line.startswith("RC=") or line.startswith("UPGRADE-OK")))
                    if ("No space left on device" not in red_output or "RC=1" not in red_output
                            or "UPGRADE-OK" in red_output):
                        failed.append((name + "-red", ["pre-T608 updater did not reproduce ENOSPC"]))
                finally:
                    subprocess.run(["/usr/sbin/losetup", "-d", legacy_loop], capture_output=True, text=True)
                    for node in legacy_nodes:
                        node.unlink(missing_ok=True)
                    legacy_disk.unlink(missing_ok=True)
            result = run_scenario(
                ["docker", "run", "--rm", "--name", container_name, "--privileged", "--user", "0",
                 "--network", "host", "--device", loop] +
                [arg for part in (1, 2, 3, 4) for arg in ("--device", loop + "p%s" % part)] +
                ["-v", "%s:%s" % (ROOT, ROOT), "-w", str(ROOT), CONTAINER,
                 "/bin/sh", str(script)])
            output = result.stdout + result.stderr
            if name == "space-prune" and result.returncode == 0 and "RC=0" in output:
                reverse_case = SCRATCH / "space-cycle-b-to-a"
                prepare_case(reverse_case)
                reverse_url = "http://127.0.0.1:%d/%s" % (port, slots["A"]["compressed"].name)
                reverse_script = runner_for(
                    reverse_case, loop, disk, reverse_url, slots["A"], "B", gap_data,
                    stream_helper, False, stamp=stamp)
                reverse = run_scenario(
                    ["docker", "run", "--rm", "--privileged", "--user", "0", "--network", "host",
                     "--device", loop] +
                    [arg for part in (1, 2, 3, 4) for arg in ("--device", loop + "p%s" % part)] +
                    ["-v", "%s:%s" % (ROOT, ROOT), "-w", str(ROOT), CONTAINER,
                     "/bin/sh", str(reverse_script)])
                reverse_output = reverse.stdout + reverse.stderr
                print("CYCLE B->A: " + " | ".join(line for line in reverse_output.splitlines()
                      if line.startswith(("RC=", "UPGRADE-OK", "DEFAULT", "ACTIVE_BOOT_SAME=", "ACTIVE_ENTRY_SAME=", "LEAKED_TEMPS="))))
                if reverse.returncode != 0 or not all(marker in reverse_output for marker in (
                    "RC=0", "UPGRADE-OK active=B selected=A", "DEFAULT bsp-A",
                    "ACTIVE_BOOT_SAME=yes", "ACTIVE_ENTRY_SAME=yes", "LEAKED_TEMPS=0")):
                    failed.append(("space-cycle-b-to-a", ["same-disk reverse upgrade failed"]))
                else:
                    print("PASS loop space-cycle-b-to-a: same 512 MiB p1, active boot unchanged")
        except subprocess.TimeoutExpired as error:
            if os.environ.get("ALBOX_LOOP_REEXEC") != "1":
                subprocess.run(["docker", "rm", "-f", container_name], capture_output=True)
            output = (error.stdout or b"").decode(errors="replace") + (error.stderr or b"").decode(errors="replace")
            result = subprocess.CompletedProcess([], 124, "", output)
        finally:
            detach = subprocess.run(["/usr/sbin/losetup", "-d", loop], capture_output=True, text=True)
            output += "DETACHED=%s\n" % (loop if detach.returncode == 0 else "failed:" + detach.stderr.strip())
            for node in loop_nodes:
                node.unlink(missing_ok=True)
            disk.unlink(missing_ok=True)
        print(output, end="")
        values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        problems = []
        if result.returncode != 0:
            problems.append("container exit %d" % result.returncode)
        if values.get("RC") != str(expect_rc):
            problems.append("updater RC=%s expected %d" % (values.get("RC"), expect_rc))
        for marker in markers:
            if marker not in output:
                problems.append("missing marker %r" % marker)
        if not values.get("DETACHED", "").startswith(loop):
            problems.append("loop not detached")
        if not opts.get("short_mode") and name != "selector-fault":
            expected_mapped = sum(last - first + 1 for first, last in slots[inactive]["ranges"]) * 4096
            if values.get("MAPPED_BYTES") != str(expected_mapped):
                problems.append("mapped bytes %s expected %d" % (values.get("MAPPED_BYTES"), expected_mapped))
            for key in ("WRITE_SECONDS", "MBPS"):
                if key not in values:
                    problems.append("%s missing" % key)
            print("LOOP %s: time=%ss throughput=%sMiB/s mapped=%s" % (
                name, values.get("WRITE_SECONDS"), values.get("MBPS"), values.get("MAPPED_BYTES")))
        else:
            if values.get("REBOOT_CALLS") != "0":
                problems.append("short/fault scenario rebooted")
        if problems:
            failed.append((name, problems))
            print("FAIL %s: %s" % (name, "; ".join(problems)))
        else:
            print("PASS loop %s: %d MiB data, real partitions, protected bytes unchanged, loop detached" % (
                name, opts.get("data_bytes", DATA_BYTES) // MIB))
    server.shutdown()
    for name, problems in failed:
        print("FAIL %s: %s" % (name, "; ".join(problems)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
