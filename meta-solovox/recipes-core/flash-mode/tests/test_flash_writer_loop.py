#!/usr/bin/env python3
"""Real loop-device proof for the Solovox flash-mode p1 writer.

Builds a disposable WIC-layout disk with an armed ext4 p1 and a sentinel p2,
then runs the initramfs init inside a privileged container (mount needs CAP_SYS_ADMIN).
The loop node is partitioned by the kernel and the CID seam maps it to mmcblk0p1.
"""

import argparse
import functools
import hashlib
import http.server
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[4]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
import test_flash_mode as c2  # noqa: E402

FILES = ROOT / "meta-solovox/recipes-core/flash-mode/files"
INIT = FILES / "init"
LIB = FILES / "albox-flash-lib.sh"
WRITER = FILES / "albox-flash-writer.sh"
STREAM_SRC = FILES / "albox-flash-stream.c"
SCRATCH = ROOT / "tmp/flash-loop-proof"
CONTAINER = "solovox-yocto-host:scarthgap"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        return

CID = "1234567890abcdef1234567890abcdef"
STALE_UUID = "11111111-2222-4333-8444-555555555555"
MIB = 1024 * 1024
P1_START = MIB
P1_SIZE = 1024 * MIB
P2_START = P1_START + P1_SIZE
P2_SIZE = 256 * MIB
DISK_SIZE = P2_START + P2_SIZE

RUNNER = """#!/bin/sh
set -u
DISK=@DISK@
SCENARIO=@SCENARIO@
LOOP=@LOOP@
ROOTFS=@ROOTFS@
URL=@URL@
CHECKSUM=@CHECKSUM@
LABEL=@LABEL@
CONF=@CONF@
BAK=@BAK@
CASE=@CASE@
OUT=@OUT@
MOUNTED=0
cleanup() {
  [ "$MOUNTED" = 0 ] || umount "$CASE/mnt" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

mkdir -p "$CASE/dev" "$CASE/mnt" "$CASE/work" "$CASE/bin" "$CASE/proc" \\
  "$CASE/sys/block/mmcblk0/device" "$CASE/sys/block/mmcblk0/mmcblk0p1" \\
  "$CASE/sys/block/mmcblk0/mmcblk0p2" "$CASE/sys/class/net/eth0" "$CASE/sys/class/net/lo"
echo "LOOP=$LOOP"
make_node() {
  src=$1
  dst=$2
  major=$(stat -c %t "$src")
  minor=$(stat -c %T "$src")
  mknod "$dst" b "$major" "$minor"
}
make_node "$LOOP" /dev/mmcblk0
make_node "${LOOP}p1" /dev/mmcblk0p1
make_node "${LOOP}p2" /dev/mmcblk0p2
printf '%s\\n' "@CID@" > "$CASE/sys/block/mmcblk0/device/cid"

/usr/sbin/mkfs.ext4 -q -F -L "$LABEL" -U "@UUID@" "${LOOP}p1" || exit 1
mount -t ext4 -o rw "${LOOP}p1" "$CASE/mnt" || exit 1
MOUNTED=1
mkdir -p "$CASE/mnt/boot/extlinux"
cat "$CONF" > "$CASE/mnt/boot/extlinux/extlinux.conf"
cat "$BAK" > "$CASE/mnt/boot/extlinux/extlinux.conf.bak"
printf 'stale-p1\\n' > "$CASE/mnt/STALE"
umount "$CASE/mnt" || exit 1
MOUNTED=0

printf 'console=ttyS0,115200 flash_url=%s flash_bmap=%s flash_cid=%s\\n' \\
  "$URL" "$CHECKSUM" "@CID@" > "$CASE/proc/cmdline"
printf 'LABEL=rootfs / ext4 rw 0 0\\n' > "$CASE/proc/mounts"

cat > "$CASE/bin/mount" <<'WRAP'
#!/bin/sh
case "$*" in
  "-t proc "*|"-t sysfs "*|"-t devtmpfs "*|"-t tmpfs "*) exit 0 ;;
esac
args=
for arg in "$@"; do
  case "$arg" in
    *mmcblk0p1*) args="$args @LOOP@p1" ;;
    *mmcblk0p2*) args="$args @LOOP@p2" ;;
    *) args="$args $arg" ;;
  esac
done
exec /usr/bin/mount $args
WRAP
chmod 0755 "$CASE/bin/mount"

cat > "$CASE/bin/udhcpc" <<'WRAP'
#!/bin/sh
exit 0
WRAP
cat > "$CASE/bin/reboot" <<'WRAP'
#!/bin/sh
exit 0
WRAP
chmod 0755 "$CASE/bin/udhcpc" "$CASE/bin/reboot"

cat > "$CASE/bin/blkid" <<'WRAP'
#!/bin/sh
key=
want_key=0
for arg in "$@"; do
  if [ "$want_key" = 1 ]; then key=$arg; want_key=0; continue; fi
  [ "$arg" = -s ] && want_key=1
done
target="@LOOP@p1"
case "$*" in
  *mmcblk0p2*) target="@LOOP@p2" ;;
esac
case "$key" in
  PARTUUID)
    case "$*" in
      "-s PARTUUID -o value /dev/mmcblk0p1") printf '%s\\n' "@PARTUUID@" ;;
    esac
    exit 0
    ;;
  LABEL|UUID)
    exec /usr/sbin/blkid -p -s "$key" -o value "$target"
    ;;
esac
exit 0
WRAP
chmod 0755 "$CASE/bin/blkid"

cat > "$CASE/bin/blockdev" <<'WRAP'
#!/bin/sh
args=
for arg in "$@"; do
  case "$arg" in
    *mmcblk0p1*) args="$args @LOOP@p1" ;;
    *mmcblk0p2*) args="$args @LOOP@p2" ;;
    *) args="$args $arg" ;;
  esac
done
exec /usr/sbin/blockdev $args
WRAP
chmod 0755 "$CASE/bin/blockdev"

cat > "$CASE/bin/dd" <<'WRAP'
#!/bin/sh
args=
for arg in "$@"; do
  case "$arg" in
    if=/dev/mmcblk0p1|of=/dev/mmcblk0p1) args="$args ${arg%%=*}=@LOOP@p1" ;;
    if=/dev/mmcblk0p2|of=/dev/mmcblk0p2) args="$args ${arg%%=*}=@LOOP@p2" ;;
    *) args="$args $arg" ;;
  esac
done
exec /bin/dd $args
WRAP
chmod 0755 "$CASE/bin/dd"

sha256_range() {
  dd if="$1" bs=1M skip=$2 count=$3 status=none 2>/dev/null | sha256sum | awk '{print $1}'
}
sha256_device() {
  dd if="$1" bs=4M status=none 2>/dev/null | sha256sum | awk '{print $1}'
}
MBR_BEFORE=$(sha256_range "$DISK" 0 1)
P2_BEFORE=$(sha256_range "$DISK" 1025 256)
P1_BEFORE=$(sha256_device "${LOOP}p1")

PATH="$CASE/bin:$PATH" ALBOX_LIB="@LIB@" ALBOX_WRITER="@WRITER@" \\
ALBOX_IMAGE_SIZE="@IMAGE_SIZE@" ALBOX_STREAM_HELPER="@STREAM_HELPER@" \\
ALBOX_SYSFS="$CASE/sys" ALBOX_PROC="$CASE/proc" ALBOX_DEV=/dev \\
ALBOX_MOUNTS="$CASE/proc/mounts" ALBOX_CMDLINE="$CASE/proc/cmdline" \\
ALBOX_P1_MNT="$CASE/mnt" ALBOX_TMP="$CASE/work" ALBOX_TEST=1 \\
/bin/sh "@INIT@" > "$OUT" 2>&1
RC=$?
echo "RC=$RC"
cat "$OUT"

MBR_AFTER=$(sha256_range "$DISK" 0 1)
P2_AFTER=$(sha256_range "$DISK" 1025 256)
P1_AFTER=$(sha256_device "${LOOP}p1")
P1_EXPECTED=$(gunzip -c "$ROOTFS" | sha256sum | awk '{print $1}')
echo "MBR_BEFORE=$MBR_BEFORE"
echo "MBR_AFTER=$MBR_AFTER"
echo "P2_BEFORE=$P2_BEFORE"
echo "P2_AFTER=$P2_AFTER"
echo "P1_BEFORE=$P1_BEFORE"
echo "P1_AFTER=$P1_AFTER"
echo "P1_EXPECTED=$P1_EXPECTED"
[ "$MBR_BEFORE" = "$MBR_AFTER" ] && [ "$P2_BEFORE" = "$P2_AFTER" ] \\
  && echo "PRESERVED mbr=$MBR_AFTER p2=$P2_AFTER" || echo "PRESERVED=no"
[ "$P1_AFTER" = "$P1_EXPECTED" ] && echo "P1_MATCH=yes" || echo "P1_MATCH=no"
[ "$P1_BEFORE" = "$P1_AFTER" ] && echo "P1_UNCHANGED=yes" || echo "P1_UNCHANGED=no"
if mount -t ext4 -o ro "${LOOP}p1" "$CASE/mnt" >/dev/null 2>&1; then
  MOUNTED=1
  cmp -s "$CASE/mnt/boot/extlinux/extlinux.conf" "$CASE/mnt/boot/extlinux/extlinux.conf.bak" \\
    && echo "CONFIG_RESTORED=yes" || echo "CONFIG_RESTORED=no"
  umount "$CASE/mnt" || exit 1
  MOUNTED=0
fi
P1_UUID=$(blkid -p -s UUID -o value "${LOOP}p1" 2>/dev/null | tr 'A-Z' 'a-z')
echo "P1_UUID=$P1_UUID"
rm -f /dev/mmcblk0 /dev/mmcblk0p1 /dev/mmcblk0p2
for item in "$CASE"/*; do
  [ "$item" = "$CASE/disk.img" ] || rm -rf "$item"
done
exit 0
"""


def recompute_bmap_checksum(text):
    zeros = "0" * 64
    stripped = re.sub(r"(<BmapFileChecksum>\s*)[0-9a-fA-F]+", lambda m: m.group(1) + zeros, text)
    digest = hashlib.sha256(stripped.encode()).hexdigest()
    return re.sub(r"(<BmapFileChecksum>\s*)[0-9a-fA-F]+", lambda m: m.group(1) + digest, text)


def corrupt_first_range(text):
    return recompute_bmap_checksum(
        re.sub(r'(<Range chksum=")[0-9a-fA-F]{64}(">)', lambda m: m.group(1) + "0" * 64 + m.group(2), text, count=1)
    )


def make_disk(path, wic):
    with open(path, "wb") as target:
        target.truncate(DISK_SIZE)
    with open(wic, "rb") as source, open(path, "r+b") as target:
        target.write(source.read(P1_START))
        source.seek(P2_START)
        target.seek(P2_START)
        remaining = P2_SIZE
        while remaining:
            chunk = source.read(min(MIB, remaining))
            if not chunk:
                raise RuntimeError("short WIC p2")
            remaining -= len(chunk)
            target.write(chunk)
        target.seek(P2_START + 4096)
        target.write(b"SENTINEL-P2")


def runner_for(case, args, loop, served, url, checksum, label, conf, bak, stream_helper):
    values = {
        "@DISK@": str(case / "disk.img"),
        "@SCENARIO@": args.scenario,
        "@LOOP@": loop,
        "@ROOTFS@": str(served / args.rootfs.name),
        "@URL@": url,
        "@CHECKSUM@": checksum,
        "@LABEL@": label,
        "@CONF@": str(conf),
        "@BAK@": str(bak),
        "@CASE@": str(case),
        "@OUT@": str(case / "init.out"),
        "@INIT@": str(INIT),
        "@LIB@": str(LIB),
        "@WRITER@": str(WRITER),
        "@STREAM_HELPER@": str(stream_helper),
        "@IMAGE_SIZE@": str(P1_SIZE),
        "@CID@": CID,
        "@PARTUUID@": "abcd1234-01",
        "@UUID@": STALE_UUID,
    }
    script = RUNNER
    for key, value in values.items():
        script = script.replace(key, value)
    path = case / "run.sh"
    path.write_text(script)
    path.chmod(0o755)
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wic", required=True)
    parser.add_argument("--rootfs", required=True)
    parser.add_argument("--bmap", required=True)
    args = parser.parse_args()
    wic = pathlib.Path(args.wic).resolve()
    rootfs = pathlib.Path(args.rootfs).resolve()
    bmap_path = pathlib.Path(args.bmap).resolve()
    for path in (wic, rootfs, bmap_path):
        if not path.is_file():
            parser.error("missing artifact: %s" % path)
    stamp = re.search(r"-(\d{14})\.rootfs\.gz$", rootfs.name)
    if not stamp:
        parser.error("rootfs.gz name has no YYYYmmddHHMMSS stamp")
    args.rootfs = rootfs

    SCRATCH.mkdir(parents=True, exist_ok=True)
    stream_helper = SCRATCH / "albox-flash-stream"
    subprocess.run(
        ["gcc", "-O2", "-static", "-Wall", "-Wextra", "-Werror", str(STREAM_SRC), "-o", str(stream_helper)],
        check=True,
    )
    serve_root = SCRATCH / "serve"
    shutil.rmtree(serve_root, ignore_errors=True)
    serve_root.mkdir()
    handler = functools.partial(QuietHandler, directory=str(serve_root))
    server = QuietServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    real_bmap = bmap_path.read_text()
    real_checksum = real_bmap.split("<BmapFileChecksum> ")[1].split(" ")[0]
    corrupt_bmap = corrupt_first_range(real_bmap)
    corrupt_checksum = corrupt_bmap.split("<BmapFileChecksum> ")[1].split(" ")[0]

    scenarios = (
        ("success", real_bmap, real_checksum, "rootfs", 0, ("WRITE-OK", "REBOOT-REQUEST"), ("H1:", "R:", "H3:")),
        ("h1-guard", real_bmap, real_checksum, "data", 90, ("H1: wrong p1 LABEL",), ("REBOOT-REQUEST", "R:", "H3:")),
        ("checksum-mismatch", real_bmap, "1" * 64, "rootfs", 0, ("R: bmap-checksum-mismatch", "REBOOT-REQUEST"), ("WRITE-OK", "H3:")),
        ("truncated", real_bmap, real_checksum, "rootfs", 92, ("H3:", "flash the full wic"), ("REBOOT-REQUEST", "R:", "WRITE-OK")),
        ("corrupt-range", corrupt_bmap, corrupt_checksum, "rootfs", 92, ("H3: step=range", "flash the full wic"), ("REBOOT-REQUEST", "R:", "WRITE-OK")),
    )

    failed = []
    for name, bmap_text, checksum, label, expect_rc, markers, absent in scenarios:
        case = SCRATCH / name
        shutil.rmtree(case, ignore_errors=True)
        case.mkdir(parents=True)
        served = serve_root / name
        served.mkdir(parents=True)
        (served / rootfs.name).symlink_to(rootfs)
        (served / (rootfs.name.replace(".rootfs.gz", ".rootfs.bmap"))).write_text(bmap_text)
        if name == "truncated":
            with open(rootfs, "rb") as source, open(served / "truncated.gz", "wb") as target:
                target.write(source.read(MIB))
            (served / rootfs.name).unlink()
            (served / rootfs.name).write_bytes((served / "truncated.gz").read_bytes())
        url = "http://127.0.0.1:%d/%s/%s" % (port, name, rootfs.name)
        make_disk(case / "disk.img", wic)
        args.scenario = name
        conf = case / "extlinux.conf"
        bak = case / "extlinux.conf.bak"
        conf.write_text(c2.armed_config(cid=CID, checksum=checksum, url=url))
        bak.write_text(c2.UNARMED)
        disk = case / "disk.img"
        setup = subprocess.run(
            ["/usr/sbin/losetup", "-fP", "--show", str(disk)],
            capture_output=True, text=True, check=True,
        )
        loop = setup.stdout.strip()
        for _ in range(50):
            if pathlib.Path(loop + "p1").exists() and pathlib.Path(loop + "p2").exists():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("loop partitions were not scanned: " + loop)
        script = runner_for(case, args, loop, served, url, checksum, label, conf, bak, stream_helper)
        output = ""
        try:
            result = subprocess.run(
                ["docker", "run", "--rm", "--privileged", "--user", "0", "--network", "host",
                 "--device", loop, "--device", loop + "p1", "--device", loop + "p2",
                 "-v", "%s:%s" % (ROOT, ROOT),
                 "-w", str(ROOT), CONTAINER, "/bin/sh", str(script)],
                capture_output=True, text=True, timeout=900,
            )
            output = result.stdout + result.stderr
        finally:
            detach = subprocess.run(["/usr/sbin/losetup", "-d", loop], capture_output=True, text=True)
            if detach.returncode == 0:
                output += "DETACHED=%s-ok\n" % loop
            else:
                output += "DETACH_FAILED=%s:%s\n" % (loop, detach.stderr.strip())
            disk.unlink(missing_ok=True)
        print(output, end="")
        values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        problems = []
        if result.returncode != 0:
            problems.append("container exit %d" % result.returncode)
        if values.get("RC") != str(expect_rc):
            problems.append("init RC=%s expected %d" % (values.get("RC"), expect_rc))
        for marker in markers:
            if marker not in output:
                problems.append("missing marker %r" % marker)
        for marker in absent:
            if marker in output:
                problems.append("unexpected marker %r" % marker)
        if not any(line.startswith("PRESERVED mbr=") for line in output.splitlines()):
            problems.append("MBR/SPL or p2 changed")
        if not output.count("DETACHED=") or "DETACH_FAILED" in output:
            problems.append("loop not detached")
        if name == "success" and values.get("P1_MATCH") != "yes":
            problems.append("p1 differs from decompressed rootfs")
        if name == "h1-guard" and values.get("P1_UNCHANGED") != "yes":
            problems.append("H1 changed p1")
        if name == "checksum-mismatch" and values.get("CONFIG_RESTORED") != "yes":
            problems.append("R did not restore extlinux.conf from .bak")
        if name in ("truncated", "corrupt-range") and values.get("P1_UNCHANGED") == "yes":
            problems.append("writer did not start before failure")
        if problems:
            failed.append((name, problems))
            print("FAIL %s: %s" % (name, "; ".join(problems)))
        else:
            print("PASS loop %s: rc=%s, MBR/SPL+p2 preserved, loop detached" % (name, values.get("RC")))
    server.shutdown()
    if failed:
        for name, problems in failed:
            print("FAIL %s: %s" % (name, "; ".join(problems)))
        return 1
    print("PASS all real-loop outcomes: scanned p1, ro,noload preflight, byte comparisons, detach")
    return 0


if __name__ == "__main__":
    sys.exit(main())
