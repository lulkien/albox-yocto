import gzip
import hashlib
import os
import pathlib
import pty
import re
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[4]
FILES = ROOT / "meta-solovox/recipes-core/flash-mode/files"
COMMON = ROOT / "meta-solovox/recipes-core/albox-common-writer/files"
ALBOX_FLASH = FILES / "albox-flash"
INIT = FILES / "init"
LIB = FILES / "albox-flash-lib.sh"
COMMON_LIB = COMMON / "albox-writer-lib.sh"
WRITER = FILES / "albox-flash-writer.sh"
STREAM_SRC = COMMON / "albox-flash-stream.c"
EXTLINUX = ROOT / "meta-solovox/recipes-kernel/linux/files/extlinux.conf"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T561")
INITRAMFS = ROOT / "tmp/deploy/images/solovox-z8pro/albox-flash-initramfs-solovox-z8pro.cpio.gz"

URL = "http://10.21.50.2:8080/solovox-z8pro/albox-image-simple-graphics-solovox-z8pro.rootfs-20261201001348.rootfs.gz"
CID = "1234567890abcdef1234567890abcdef"
OTHER_CID = "fedcba0987654321fedcba0987654321"
PARTUUID = "abcd1234-01"
IMAGE_SIZE = 2147483648
OLD_IMAGE_SIZE = 1073741824
IMAGE_BLOCKS = IMAGE_SIZE // 4096
FIXTURE_SHA256 = "0148f2c3145c4d6cbd95e08ef01ba579d4b86a5cdd125d1aa08873d76b46f41a"
FLASH_APPEND = "  APPEND console=ttyS0,115200 console=tty0 panic=30 clk_ignore_unused\n"
PROMPT = "Reboot now and flash? [y/N]"
OVERLAY_ROOT_LINE = (
    "overlay / overlay rw,relatime,lowerdir=/mnt/albox-lower,"
    "upperdir=/data/overlay/root/single/upper,workdir=/data/overlay/root/single/work 0 0"
)
LOWER_ROOT_LINE = "/dev/mmcblk0p1 /mnt/albox-lower ext4 ro,noload 0 0"
ARMED_HINT = (
    "ARMED: not rebooted",
    "To flash: reboot",
    "To disarm: albox-flash --cancel",
)

UNARMED = (
    "DEFAULT bsp\n"
    "TIMEOUT 30\n"
    "\n"
    "LABEL bsp\n"
    "  LINUX /boot/vmlinuz-6.18.53-ophub\n"
    "  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n"
    "  APPEND root=PARTUUID=abcd1234-01 rw rootfstype=ext4 rootwait console=ttyS0,115200 console=tty0 panic=30 clk_ignore_unused\n"
    "\n"
    "LABEL flash\n"
    "  LINUX /boot/vmlinuz-6.18.53-ophub\n"
    "  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n"
    "  INITRD /boot/albox-flash-initramfs.cpio.gz\n"
    + FLASH_APPEND
)


def bmap_text(size=IMAGE_SIZE, checksum=None, ranges="0-7"):
    zeros = "0" * 64
    body = (
        '<?xml version="1.0" ?>\n'
        '<bmap version="2.0">\n'
        "  <ImageSize> %d </ImageSize>\n" % size
        + "  <BlockSize> 4096 </BlockSize>\n"
        "  <ChecksumType> sha256 </ChecksumType>\n"
        "  <BmapFileChecksum> %s </BmapFileChecksum>\n" % zeros
        + "  <BlockMap>\n"
        '    <Range chksum="%s"> %s </Range>\n' % ("a" * 64, ranges)
        + "  </BlockMap>\n"
        "</bmap>\n"
    )
    digest = hashlib.sha256(body.encode()).hexdigest()
    return body.replace(zeros, checksum or digest)


BMAP_CHECKSUM = bmap_text().split("<BmapFileChecksum> ")[1].split(" ")[0]

WRITER_RANGES = ((0, 0), (8192, 8192), (200000, 200000))
WRITER_BLOCKS = ((0, b"BOOT-BLOCK"), (8192, b"DATA-BLOCK"), (200000, b"TAIL-BLOCK"))


def writer_bmap(ranges, checksums, mapped=None):
    zeros = "0" * 64
    lines = "".join(
        '    <Range chksum="%s"> %d-%d </Range>\n' % (checksums[i], first, last)
        for i, (first, last) in enumerate(ranges)
    )
    count = sum(last - first + 1 for first, last in ranges) if mapped is None else mapped
    body = (
        '<?xml version="1.0" ?>\n'
        '<bmap version="2.0">\n'
        + "  <ImageSize> %d </ImageSize>\n" % IMAGE_SIZE
        + "  <BlockSize> 4096 </BlockSize>\n"
        + "  <BlocksCount> %d </BlocksCount>\n" % IMAGE_BLOCKS
        + "  <MappedBlocksCount> %d </MappedBlocksCount>\n" % count
        + "  <ChecksumType> sha256 </ChecksumType>\n"
        + "  <BmapFileChecksum> %s </BmapFileChecksum>\n" % zeros
        + "  <BlockMap>\n" + lines + "  </BlockMap>\n"
        + "</bmap>\n"
    )
    digest = hashlib.sha256(body.encode()).hexdigest()
    return body.replace(zeros, digest)


def bmap_checksum(text):
    return text.split("<BmapFileChecksum> ")[1].split(" ")[0]


def corrupt_range_checksum(text):
    zeros = "0" * 64
    stripped = re.sub(r"(<Range chksum=\")[0-9a-fA-F]{64}(\">)",
                      lambda match: match.group(1) + zeros + match.group(2), text, count=1)
    stripped = re.sub(r"(<BmapFileChecksum>\s*)[0-9a-fA-F]{64}",
                      lambda match: match.group(1) + zeros, stripped, count=1)
    digest = hashlib.sha256(stripped.encode()).hexdigest()
    return re.sub(r"(<BmapFileChecksum>\s*)[0-9a-fA-F]{64}",
                  lambda match: match.group(1) + digest, stripped, count=1)


def sha256_range(path, first, last):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        source.seek(first * 4096)
        remaining = (last - first + 1) * 4096
        while remaining:
            chunk = source.read(min(1 << 20, remaining))
            if not chunk:
                raise AssertionError("short image file")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_image(path, blocks=WRITER_BLOCKS):
    with open(path, "wb") as target:
        target.truncate(IMAGE_SIZE)
    with open(path, "r+b") as target:
        for offset, data in blocks:
            target.seek(offset * 4096)
            target.write(data)
    return path


def prepare_writer(case, ranges=WRITER_RANGES, blocks=WRITER_BLOCKS, checksums=None, body=None, gap=False):
    image = make_image(case["path"] / "image.bin", blocks)
    if gap:
        with open(case["path"] / "dev/mmcblk0p1", "r+b") as target:
            target.seek(4096)
            target.write(b"OLD-GAP-DATA")
    case["image"] = image
    case["env"]["T562_IMAGE_FILE"] = str(image)
    if body is None:
        sums = checksums or [sha256_range(image, first, last) for first, last in ranges]
        body = writer_bmap(ranges, sums)
    checksum = bmap_checksum(body)
    write(case["path"] / "bmap/valid.bmap", body)
    write(case["p1conf"], armed_config(checksum=checksum))
    write(case["p1etc"] / "albox-build", url_stamp(URL) + "\n")
    write(case["path"] / "proc/cmdline", "console=ttyS0,115200 flash_url=%s flash_bmap=%s flash_cid=%s\n" % (URL, checksum, CID))
    return checksum


def url_stamp(url):
    return re.search(r"-(\d{14})\.rootfs\.gz$", url).group(1)


def armed_config(cid=CID, checksum=BMAP_CHECKSUM, url=URL):
    text = UNARMED.replace("DEFAULT bsp\n", "DEFAULT flash\n", 1)
    value = FLASH_APPEND.rstrip("\n") + " flash_url=%s flash_bmap=%s flash_cid=%s\n" % (url, checksum, cid)
    return text.replace(FLASH_APPEND, value, 1)


STUBS = {
    "wget": """#!/bin/sh
printf 'wget %s\\n' "$*" >> "$ALBOX_TRACE"
output=
url=
while [ "$#" -gt 0 ]; do
  case "$1" in
    -O) output="$2"; shift 2 ;;
    -q) shift ;;
    *) url="$1"; shift ;;
  esac
done
case "${T561_HTTP:-ok}" in
  404|error) exit 1 ;;
esac
body=
case "$url" in
  *.bmap)
    case "${T561_BMAP:-valid}" in
      badsize) body="${T561_BMAP_BADSIZE}" ;;
      badchecksum) body="${T561_BMAP_BADCHECKSUM}" ;;
      other) body="${T561_BMAP_OTHER}" ;;
      *) body="${T561_BMAP}" ;;
    esac ;;
  *.rootfs.gz)
    [ -z "${T562_IMAGE_FILE:-}" ] || body="$T562_IMAGE_FILE" ;;
esac
if [ -n "$output" ] && [ "$output" != - ]; then
  if [ -n "$body" ]; then cat "$body" > "$output"; else printf 'image-stream\\n' > "$output"; fi
elif [ -n "$body" ]; then
  cat "$body"
else
  printf 'image-stream\\n'
fi
case "$url" in
  *.rootfs.gz) [ "${T562_WGET_ROOTFS_FAIL:-0}" = 0 ] || exit 1 ;;
esac
""",
    "blkid": """#!/bin/sh
printf 'blkid %s\\n' "$*" >> "$ALBOX_TRACE"
case "$*" in
  *PARTUUID*)
    case " $* " in
      *' -p '*) exit 0 ;;
    esac
    value=${T561_PARTUUID-abcd1234-01}
    printf '%s\n' "$value"
    ;;
   *LABEL*)
    if [ -n "${T562_POST_LABEL:-}" ] && [ -e "$ALBOX_TMP/writer.status" ]; then
      printf '%s\n' "$T562_POST_LABEL"
    else
      printf '%s\n' "${T561_LABEL:-rootfs}"
    fi
    ;;
  *UUID*) printf '%s\n' "${T561_UUID:-9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90}" ;;
esac

""",
    "blockdev": """#!/bin/sh
printf 'blockdev %s\\n' "$*" >> "$ALBOX_TRACE"
case "$1" in
  --flushbufs) [ "${T562_FAIL_FLUSH:-0}" = 0 ] || exit 1; exit 0 ;;
esac
printf '%s\\n' "${T561_SIZE:-2147483648}"
""",
    "udhcpc": """#!/bin/sh
printf 'udhcpc %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T561_DHCP:-lease}" = lease ] || exit 1
exit 0
""",
    "findmnt": """#!/bin/sh
printf 'findmnt %s\\n' "$*" >> "$ALBOX_TRACE"
printf '%s\\n' "${T561_ROOT_SOURCE:-/dev/mmcblk0p2}"
""",
    "mount": """#!/bin/sh
printf 'mount %s\\n' "$*" >> "$ALBOX_TRACE"
case "$*" in
  *'ro,noload'*) [ "${T561_FAIL_RO:-0}" = 0 ] || exit 1 ;;
  *'remount,ro'*) [ "${T572_FAIL_REMOUNT_RO:-0}" = 0 ] || exit 1 ;;
  *'remount,rw'*) [ "${T561_FAIL_REMOUNT_RW:-0}" = 0 ] || exit 1 ;;
  *'-o rw'*) [ "${T561_FAIL_RW:-0}" = 0 ] || exit 1 ;;
esac
exit 0
""",
    "umount": """#!/bin/sh
printf 'umount %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T561_FAIL_UMOUNT:-0}" = 0 ] || exit 1
""",
    "cp": """#!/bin/sh
printf 'cp %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T561_FAIL_CP:-0}" = 0 ] || exit 1
if [ "${T561_CORRUPT_COPY:-0}" = 1 ]; then
  printf 'CORRUPT\\n' > "$2"
  exit 0
fi
exec /bin/cp "$@"
""",
    "mv": """#!/bin/sh
printf 'mv %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T561_FAIL_MV:-0}" = 0 ] || exit 1
exec /bin/mv "$@"
""",
    "sync": """#!/bin/sh
printf 'sync %s\\n' "$*" >> "$ALBOX_TRACE"
if [ -n "${T572_FAIL_SYNC_CALL:-}" ]; then
  count=0
  [ -f "$T572_SYNC_COUNT" ] && read count < "$T572_SYNC_COUNT"
  count=$((count + 1))
  printf '%s\\n' "$count" > "$T572_SYNC_COUNT"
  [ "$count" -eq "$T572_FAIL_SYNC_CALL" ] && exit 1
fi
[ "${T561_FAIL_SYNC:-0}" = 0 ] || exit 1
""",
    "reboot": """#!/bin/sh
printf 'reboot %s\\n' "$*" >> "$ALBOX_TRACE"
[ "${T572_REBOOT_FAIL:-0}" = 0 ] || exit 1
""",
    "sleep": """#!/bin/sh
printf 'sleep %s\\n' "$*" >> "$ALBOX_TRACE"
""",
    "dd": """#!/bin/sh
printf 'dd %s\\n' "$*" >> "$ALBOX_TRACE"
skip=
for arg in "$@"; do
  case "$arg" in
    skip=*) skip=${arg#skip=} ;;
  esac
done
case "${T562_DD:-real}" in
  stub) exit 99 ;;
  real) exec /bin/dd "$@" ;;
  busybox) exec /usr/bin/busybox dd "$@" ;;
  range-read-error)
    [ "$skip" = 8192 ] || exec /bin/dd "$@"
    printf 'dd: reading: Input/output error\\n' >&2
    exit 1
    ;;
  range-corrupt)
    if [ "$skip" = 8192 ]; then
      /bin/dd "$@" | tr '\\101' '\\102'
      exit 0
    fi
    exec /bin/dd "$@"
    ;;
esac
exit 99
""",
    "gunzip": """#!/bin/sh
printf 'gunzip %s\\n' "$*" >> "$ALBOX_TRACE"
cat > /dev/null
case "${T562_GUNZIP:-real}" in
  real) exec /bin/gunzip "$@" ;;
  fail) exit 1 ;;
  prefix) head -c "$T562_SHORT_BYTES" "$T562_IMAGE_FILE" ;;
  cat)
    [ -z "${T562_IMAGE_FILE:-}" ] || cat "$T562_IMAGE_FILE"
    [ -z "${T562_EXTRA:-}" ] || printf '%s' "$T562_EXTRA"
    ;;
  throttle)
    exec /usr/bin/python3 "$ALBOX_THROTTLE_HELPER" "$T562_IMAGE_FILE" "$T562_THROTTLE_LOG"
    ;;
esac
""",
    "head": """#!/bin/sh
printf 'head %s\\n' "$*" >> "$ALBOX_TRACE"
exec /usr/bin/busybox head "$@"
""",
    "tee": """#!/bin/sh
printf 'tee %s\\n' "$*" >> "$ALBOX_TRACE"
exec /usr/bin/busybox tee "$@"
""",
    "wc": """#!/bin/sh
printf 'wc %s\\n' "$*" >> "$ALBOX_TRACE"
exec /usr/bin/busybox wc "$@"
""",
    "mkfifo": """#!/bin/sh
printf 'mkfifo %s\\n' "$*" >> "$ALBOX_TRACE"
exec /usr/bin/busybox mkfifo "$@"
""",
    "throttle-gunzip": """#!/usr/bin/python3
import os
import signal
import sys
import time

signal.signal(signal.SIGPIPE, signal.SIG_IGN)
source_path, log_path = sys.argv[1:3]
delivered = 0
with open(source_path, "rb") as source:
    while True:
        size = 1024 if delivered < 65536 else 1 << 20
        chunk = source.read(size)
        if not chunk:
            break
        view = memoryview(chunk)
        while view:
            try:
                written = os.write(1, view)
            except BrokenPipeError:
                with open(log_path, "w") as log:
                    log.write(str(delivered))
                sys.exit(0)
            delivered += written
            view = view[written:]
        if delivered <= 65536:
            time.sleep(0.02)
with open(log_path, "w") as log:
    log.write(str(delivered))
""",
    "awk": """#!/bin/sh
printf 'awk %s\\n' "$*" >> "$ALBOX_TRACE"
exec /bin/awk "$@"
""",
    "rm": """#!/bin/sh
printf 'rm %s\\n' "$*" >> "$ALBOX_TRACE"
exec /bin/rm "$@"
""",
}


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def ensure_stream_helper():
    binary = SCRATCH / "albox-flash-stream"
    if not binary.is_file() or STREAM_SRC.stat().st_mtime > binary.stat().st_mtime:
        SCRATCH.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["gcc", "-O2", "-Wall", "-Wextra", "-Werror", str(STREAM_SRC), "-o", str(binary)],
            check=True,
        )
    return binary


def make_case(name, **options):
    case = SCRATCH / name
    shutil.rmtree(case, ignore_errors=True)
    for directory in (
        case / "bin",
        case / "sys/block/mmcblk0/device",
        case / "sys/block/mmcblk1/device",
        case / "sys/block/mmcblk0/mmcblk0p1",
        case / "sys/block/mmcblk1/mmcblk1p1",
        case / "sys/block/mmcblk0/mmcblk0p2",
        case / "sys/block/mmcblk1/mmcblk1p2",
        case / "sys/class/net/eth0",
        case / "sys/class/net/lo",
        case / "dev",
        case / "proc",
        case / "boot/extlinux",
        case / "p1/boot/extlinux",
        case / "p1/etc",
        case / "bmap",
        case / "work",
        case / "etc",
    ):
        directory.mkdir(parents=True, exist_ok=True)

    cid = options.get("cid", CID)
    other = options.get("other_cid", OTHER_CID)
    write(case / "sys/block/mmcblk0/device/cid", cid + "\n")
    write(case / "sys/block/mmcblk1/device/cid", other + "\n")
    for disk in ("mmcblk0", "mmcblk1"):
        for suffix in ("p1", "p2"):
            write(case / "dev" / (disk + suffix), b"device-sentinel")
    layout = options.get("layout", "single")
    if layout is not None:
        write(case / "etc/albox-rootfs-layout", layout + "\n")

    valid = bmap_text()
    write(case / "bmap/valid.bmap", valid)
    write(case / "bmap/other.bmap", bmap_text(ranges="0-15"))
    write(case / "bmap/badsize.bmap", bmap_text(size=IMAGE_SIZE - 4096))
    write(case / "bmap/badchecksum.bmap", bmap_text(checksum="1" * 64))

    normal_conf = options.get("rootfs_conf", armed_config(cid) if options.get("armed") else UNARMED)
    write(case / "boot/extlinux/extlinux.conf", normal_conf)
    if options.get("armed") or options.get("rootfs_backup") is not None:
        backup = options.get("rootfs_backup", UNARMED)
        if backup is not None:
            write(case / "boot/extlinux/extlinux.conf.bak", backup)

    p1_conf = options.get("p1_conf", armed_config(cid))
    p1_backup = options.get("p1_backup", UNARMED)
    if p1_conf is not None:
        write(case / "p1/boot/extlinux/extlinux.conf", p1_conf)
    if p1_backup is not None:
        write(case / "p1/boot/extlinux/extlinux.conf.bak", p1_backup)

    root_mode = "ro,noatime,errors=remount-ro" if options.get("mp") else "rw,noatime"
    root_line = options.get("root_line", "LABEL=rootfs / ext4 %s 0 0" % root_mode)
    mounts = root_line + "\n"
    mounts += "".join(line + "\n" for line in options.get("mounts", []))
    write(case / "proc/mounts", mounts)
    cmdline = options.get("cmdline")
    if cmdline is None:
        cmdline = "console=ttyS0,115200 root=PARTUUID=abcd1234-01 flash_url=%s flash_bmap=%s flash_cid=%s\n" % (
            URL, BMAP_CHECKSUM, cid)
    if options.get("safe"):
        cmdline = "console=ttyS0,115200 root=PARTUUID=abcd1234-01 albox.mp.safe=1 " + cmdline
    if cmdline:
        write(case / "proc/cmdline", cmdline)

    write(case / "expected-unarmed", UNARMED)
    write(case / "expected-armed", armed_config(cid))
    for name, body in STUBS.items():
        stub = case / "bin" / name
        write(stub, body)
        stub.chmod(0o755)

    real_helper = ensure_stream_helper()
    helper_stub = case / "bin/albox-flash-stream"
    write(helper_stub, """#!/bin/sh
printf 'albox-flash-stream %s\\n' "$*" >> "$ALBOX_TRACE"
if [ "${T562_WRITER_FAIL:-0}" = 1 ]; then
  printf '%s\\n' "$ALBOX_IMAGE_SIZE" > "$1"
  [ "$#" -lt 4 ] || printf '0\\n' > "$4"
  exit 1
fi
@REAL_HELPER@ "$@"
rc=$?
if [ "$#" -ge 4 ] && [ -r "$4" ]; then
  printf 'stream-mapped=%s\\n' "$(cat "$4")" >> "$ALBOX_TRACE"
fi
exit $rc
""".replace("@REAL_HELPER@", str(real_helper)))
    helper_stub.chmod(0o755)

    env = os.environ.copy()
    env.update(
        {
            "PATH": "%s:/usr/bin:/bin" % (case / "bin"),
            "ALBOX_TRACE": str(case / "trace"),
            "ALBOX_LIB": str(LIB),
            "ALBOX_COMMON_LIB": str(COMMON_LIB),
            "ALBOX_WRITER": str(WRITER),
            "ALBOX_STREAM_HELPER": str(helper_stub),
            "ALBOX_SYSFS": str(case / "sys"),
            "ALBOX_PROC": str(case / "proc"),
            "ALBOX_DEV": str(case / "dev"),
            "ALBOX_EXTLINUX": str(case / "boot/extlinux/extlinux.conf"),
            "ALBOX_LAYOUT_FILE": str(case / "etc/albox-rootfs-layout"),
            "ALBOX_P1_MNT": str(case / "p1"),
            "ALBOX_TMP": str(case / "work"),
            "ALBOX_TEST": "1",
            "ALBOX_IMAGE_SIZE": str(options.get("image_size", IMAGE_SIZE)),
            "ALBOX_SLOT_SIZE_FILE": str(case / "no-slot-size-config"),
            "T561_BMAP": str(case / "bmap/valid.bmap"),
            "T561_BMAP_OTHER": str(case / "bmap/other.bmap"),
            "T561_BMAP_BADSIZE": str(case / "bmap/badsize.bmap"),
            "T561_BMAP_BADCHECKSUM": str(case / "bmap/badchecksum.bmap"),
            "T561_HTTP": options.get("http", "ok"),
            "T561_DHCP": options.get("dhcp", "lease"),
            "T561_BMAP": str(case / ("bmap/%s.bmap" % options.get("bmap", "valid"))),
            "T561_LABEL": options.get("label", "rootfs"),
            "T561_UUID": options.get("uuid", "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90"),
            "T561_PARTUUID": options.get("partuuid", PARTUUID),
            "T561_SIZE": str(options.get("size", IMAGE_SIZE)),
            "T561_ROOT_SOURCE": options.get("root_source", "/dev/mmcblk0p1"),
            "T561_FAIL_RO": "1" if options.get("fail_ro") else "0",
            "T561_FAIL_RW": "1" if options.get("fail_rw") else "0",
            "T561_FAIL_REMOUNT_RW": "1" if options.get("fail_remount_rw") else "0",
            "T561_FAIL_UMOUNT": "1" if options.get("fail_umount") else "0",
            "T561_FAIL_CP": "1" if options.get("fail_cp") else "0",
            "T561_CORRUPT_COPY": "1" if options.get("corrupt_copy") else "0",
            "T561_FAIL_SYNC": "1" if options.get("fail_sync") else "0",
            "T561_FAIL_MV": "1" if options.get("fail_mv") else "0",
            "T562_IMAGE_FILE": "",
            "T562_DD": options.get("dd", "real"),
            "T562_WRITER_FAIL": "1" if options.get("writer_fail") else "0",
            "T562_POST_LABEL": options.get("post_label", ""),
            "T562_GUNZIP": options.get("gunzip", "real"),
            "T562_SHORT_BYTES": str(options.get("short_bytes", 0)),
            "T562_EXTRA": options.get("extra", ""),
            "T562_THROTTLE_LOG": str(case / "throttled-bytes"),
            "ALBOX_THROTTLE_HELPER": str(case / "bin/throttle-gunzip"),
            "T562_FAIL_FLUSH": "1" if options.get("fail_flush") else "0",
            "T562_WGET_ROOTFS_FAIL": "1" if options.get("wget_rootfs_fail") else "0",
            "T572_FAIL_REMOUNT_RO": "1" if options.get("fail_remount_ro") else "0",
            "T572_FAIL_SYNC_CALL": "",
            "T572_REBOOT_FAIL": "1" if options.get("reboot_fail") else "0",
            "T572_SYNC_COUNT": str(case / "sync-count"),
        }
    )
    return {
        "path": case,
        "env": env,
        "conf": case / "boot/extlinux/extlinux.conf",
        "bak": case / "boot/extlinux/extlinux.conf.bak",
        "p1conf": case / "p1/boot/extlinux/extlinux.conf",
        "p1bak": case / "p1/boot/extlinux/extlinux.conf.bak",
        "p1etc": case / "p1/etc",
        "trace": case / "trace",
    }


def run(case, script, *args, stdin=None):
    return subprocess.run(
        ["/bin/sh", str(script), *args],
        env=case["env"],
        cwd=str(case["path"]),
        input=stdin,
        capture_output=True,
        text=True,
        timeout=15,
    )


def run_pty(case, script, *args, answer=None, eof=False):
    master, slave = pty.openpty()
    process = None
    try:
        process = subprocess.Popen(
            ["/bin/sh", str(script), *args],
            env=case["env"],
            cwd=str(case["path"]),
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        os.close(slave)
        slave = None
        if eof:
            os.write(master, b"\x04")
        elif answer is not None:
            os.write(master, answer.encode())
        out, err = process.communicate(timeout=15)
        return subprocess.CompletedProcess(process.args, process.returncode, out, err)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)


def trace(case):
    if not case["trace"].exists():
        return []
    return case["trace"].read_text().splitlines()


def trace_index(lines, needle):
    for index, line in enumerate(lines):
        if needle in line:
            return index
    return -1


def snapshot(case):
    result = {}
    for path in sorted(case["path"].rglob("*")):
        if path.is_file() and path.name != "trace":
            result[str(path.relative_to(case["path"]))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


class FlashModeTest(unittest.TestCase):
    def test_missing_work_directory(self):
        case = make_case("missing-work-arm")
        work = case["path"] / "missing" / "nested"
        case["env"]["ALBOX_TMP"] = str(work)
        result = run(case, ALBOX_FLASH, URL, "--test")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("TEST url=", result.stdout)
        self.assertTrue(work.is_dir())
        self.assertTrue(any(line.startswith("wget ") for line in trace(case)))

        blocked = case["path"] / "regular-file"
        blocked.write_text("sentinel")
        case["env"]["ALBOX_TMP"] = str(blocked / "nested")
        case["trace"].write_text("")
        before = case["conf"].read_bytes()
        result = run(case, ALBOX_FLASH, URL, "--test")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot create work directory", self.output(result))
        self.assertFalse(any(line.startswith("wget ") for line in trace(case)))
        self.assertEqual(case["conf"].read_bytes(), before)

        init_case, _ = self.writer_case("missing-work-init", writer_options={"gap": True})
        init_work = init_case["path"] / "missing" / "nested"
        init_case["env"]["ALBOX_TMP"] = str(init_work)
        result = run(init_case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("WRITE-OK", result.stdout)
        self.assertTrue(init_work.is_dir())

        failed_case, _ = self.writer_case("blocked-work-init", writer_options={"gap": True})
        blocked_init = failed_case["path"] / "regular-file"
        blocked_init.write_text("sentinel")
        failed_case["env"]["ALBOX_TMP"] = str(blocked_init / "nested")
        result = run(failed_case, INIT)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("H1:", self.output(result))
        self.assertIn("scratch work directory failed", self.output(result))
        self.assertFalse(any(line.startswith("wget ") for line in trace(failed_case)))
        self.assertFalse(any("albox-flash-stream" in line for line in trace(failed_case)))
        print("PASS flash missing work dir")

    def output(self, result):
        return result.stdout + result.stderr

    def detail(self, result, prefix):
        for line in self.output(result).splitlines():
            if line.startswith(prefix + " detail:"):
                return line
        self.fail("missing %s detail in %s" % (prefix, self.output(result)))

    def writer_case(self, name, writer_options=None, **options):
        options.setdefault("dd", "real")
        options.setdefault("gunzip", "cat")
        case = make_case(name, **options)
        self.addCleanup(shutil.rmtree, case["path"], ignore_errors=True)
        return case, prepare_writer(case, **(writer_options or {}))

    def assert_no_writes(self, lines, allow_rw_attempt=False):
        for forbidden in ("cp ", "mv ", "sync ", "dd ", "reboot "):
            self.assertNotIn(forbidden, "\n".join(lines), "forbidden command %r in %s" % (forbidden, lines))
        rw = trace_index(lines, "mount -t ext4 -o rw")
        if rw < 0 or not allow_rw_attempt:
            self.assertLess(rw, 0, "unexpected rw mount in %s" % lines)

    def assert_restore_order(self, case):
        lines = trace(case)
        ro = trace_index(lines, "mount -t ext4 -o ro,noload")
        bak = trace_index(lines, "extlinux.conf.bak")
        unmount = trace_index(lines, "umount ")
        rw = trace_index(lines, "mount -t ext4 -o rw")
        copy = trace_index(lines, "cp ")
        move = trace_index(lines, "mv ")
        reboot = trace_index(lines, "reboot ")
        self.assertGreaterEqual(ro, 0, lines)
        self.assertGreater(bak, ro, lines)
        self.assertGreater(unmount, bak, lines)
        self.assertGreater(rw, unmount, lines)
        self.assertGreater(copy, rw, lines)
        self.assertGreater(move, copy, lines)
        self.assertGreater(reboot, move, lines)
        self.assertNotIn("dd ", "\n".join(lines))

    def test_arming_round_trip_and_test_mode(self):
        case = make_case("arming-dev")
        before = snapshot(case)
        result = run(case, ALBOX_FLASH, URL, "--test")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("TEST url=%s bmap=%s cid=%s" % (URL, BMAP_CHECKSUM, CID), result.stdout)
        self.assertEqual(snapshot(case), before)
        self.assert_no_writes(trace(case))

        result = run(case, ALBOX_FLASH, URL)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("ARMED", result.stdout)
        self.assertEqual(case["conf"].read_bytes(), case["path"].joinpath("expected-armed").read_bytes())
        self.assertEqual(case["bak"].read_bytes(), UNARMED.encode())
        result = run(case, ALBOX_FLASH, "--status")
        self.assertEqual(result.stdout.strip(), "state=armed url=%s bmap=%s cid=%s" % (URL, BMAP_CHECKSUM, CID))
        result = run(case, ALBOX_FLASH, "--cancel")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertEqual(case["conf"].read_bytes(), UNARMED.encode())
        self.assertFalse(case["bak"].exists())
        self.assertEqual(run(case, ALBOX_FLASH, "--status").stdout.strip(), "state=unarmed")
        print("PASS dev arm/status/cancel byte-exact round trip and --test no changes")

    def assert_armed_and_hinted(self, case, result, tty=True):
        output = self.output(result)
        self.assertEqual(case["conf"].read_bytes(), case["path"].joinpath("expected-armed").read_bytes(), output)
        self.assertEqual(case["bak"].read_bytes(), UNARMED.encode(), output)
        lines = trace(case)
        self.assertNotIn("reboot ", "\n".join(lines), lines)
        self.assertEqual(len([line for line in lines if line.startswith("sync ")]), 2, lines)
        for hint in ARMED_HINT:
            self.assertIn(hint, output, output)
        if tty:
            self.assertIn(PROMPT, output, output)
        else:
            self.assertNotIn(PROMPT, output, output)

    def test_now_y_on_tty_arms_then_syncs_and_reboots_once(self):
        case = make_case("now-yes", mp=True)
        result = run_pty(case, ALBOX_FLASH, "--now", URL, answer="y\n")
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("ARMED url=%s bmap=%s cid=%s" % (URL, BMAP_CHECKSUM, CID), output)
        self.assertIn(PROMPT, output, output)
        self.assertLess(output.index("ARMED "), output.index(PROMPT), output)
        for hint in ARMED_HINT:
            self.assertNotIn(hint, output, output)
        self.assertEqual(case["conf"].read_bytes(), case["path"].joinpath("expected-armed").read_bytes())
        self.assertEqual(case["bak"].read_bytes(), UNARMED.encode())
        lines = trace(case)
        syncs = [index for index, line in enumerate(lines) if line.startswith("sync ")]
        reboots = [index for index, line in enumerate(lines) if line.startswith("reboot ")]
        rw = trace_index(lines, "mount -o remount,rw /")
        ro = trace_index(lines, "mount -o remount,ro /")
        self.assertEqual(len(syncs), 3, lines)
        self.assertEqual(len(reboots), 1, lines)
        self.assertGreater(rw, -1, lines)
        self.assertGreater(ro, syncs[1], lines)
        self.assertGreater(syncs[2], ro, lines)
        self.assertGreater(reboots[0], syncs[2], lines)
        print("PASS --now y: arm and ro release precede prompt, one post-prompt sync and one reboot")

    def test_now_refusals_leave_board_armed_without_reboot(self):
        for name, answer, options in (
            ("n", "n\n", {"mp": True}),
            ("empty", "\n", {}),
            ("eof", None, {}),
            ("other", "yes\n", {}),
        ):
            with self.subTest(name=name):
                case = make_case("now-" + name, **options)
                result = run_pty(case, ALBOX_FLASH, "--now", URL, answer=answer, eof=answer is None)
                self.assertEqual(result.returncode, 0, self.output(result))
                self.assert_armed_and_hinted(case, result)

        piped = make_case("now-pipe-y")
        result = run(piped, ALBOX_FLASH, URL, "--now", stdin="y\n")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assert_armed_and_hinted(piped, result, tty=False)
        print("PASS --now n/empty/EOF/other/non-tty: armed with reboot and cancel hint, no reboot")

    def test_now_failed_arm_never_prompts_or_reboots(self):
        bad_url = "http://10.21.50.2:8080/no-stamp.rootfs.gz"
        for name, url, options in (
            ("bad-url", bad_url, {}),
            ("wrong-partuuid", URL, {"partuuid": "deadbeef-01"}),
        ):
            with self.subTest(name=name):
                case = make_case("now-fail-" + name, **options)
                result = run_pty(case, ALBOX_FLASH, "--now", url, answer="y\n")
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertNotIn(PROMPT, output, output)
                self.assertNotIn("reboot ", "\n".join(trace(case)), trace(case))
                self.assertEqual(case["conf"].read_bytes(), UNARMED.encode())
                self.assertFalse(case["bak"].exists())
        print("PASS --now with failed arm: no prompt and no reboot on bad URL or PARTUUID mismatch")

    def test_now_failure_paths_keep_armed_state(self):
        remount = make_case("now-remount-fail", mp=True, fail_remount_ro=True)
        result = run_pty(remount, ALBOX_FLASH, "--now", URL, answer="y\n")
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("failed to restore read-only root", output, output)
        self.assertNotIn(PROMPT, output, output)
        self.assertNotIn("reboot ", "\n".join(trace(remount)), trace(remount))
        for hint in ARMED_HINT:
            self.assertIn(hint, output, output)
        self.assertEqual(remount["conf"].read_bytes(), remount["path"].joinpath("expected-armed").read_bytes())

        sync = make_case("now-sync-fail")
        sync["env"]["T572_FAIL_SYNC_CALL"] = "3"
        result = run_pty(sync, ALBOX_FLASH, "--now", URL, answer="y\n")
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("sync before reboot failed", output, output)
        self.assertIn(PROMPT, output, output)
        self.assertNotIn("reboot ", "\n".join(trace(sync)), trace(sync))
        self.assertEqual(len([line for line in trace(sync) if line.startswith("sync ")]), 3, trace(sync))
        for hint in ARMED_HINT:
            self.assertIn(hint, output, output)
        self.assertEqual(sync["conf"].read_bytes(), sync["path"].joinpath("expected-armed").read_bytes())

        reboot = make_case("now-reboot-fail", reboot_fail=True)
        result = run_pty(reboot, ALBOX_FLASH, "--now", URL, answer="y\n")
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("reboot failed", output, output)
        self.assertEqual(len([line for line in trace(reboot) if line.startswith("reboot ")]), 1, trace(reboot))
        for hint in ARMED_HINT:
            self.assertIn(hint, output, output)
        self.assertEqual(reboot["conf"].read_bytes(), reboot["path"].joinpath("expected-armed").read_bytes())
        print("PASS --now remount/sync/reboot failures keep armed config and never complete a reboot")

    def test_now_argument_forms_and_dry_run(self):
        case = make_case("now-url-first")
        result = run(case, ALBOX_FLASH, URL, "--now", stdin="n\n")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assert_armed_and_hinted(case, result, tty=False)

        usage = run(case, ALBOX_FLASH, "--now")
        self.assertNotEqual(usage.returncode, 0, self.output(usage))
        self.assertIn("usage:", self.output(usage))
        self.assertIn("[--now]", self.output(usage))
        self.assertNotIn("reboot ", "\n".join(trace(case)), trace(case))

        dry = make_case("now-test-conflict")
        before = snapshot(dry)
        result = run(dry, ALBOX_FLASH, "--test", URL, "--now", stdin="y\n")
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertIn("usage:", self.output(result))
        self.assertNotIn(PROMPT, self.output(result))
        self.assertEqual(snapshot(dry), before)
        self.assertNotIn("reboot ", "\n".join(trace(dry)), trace(dry))

        held = make_case("now-modes-conflict", armed=True)
        before = snapshot(held)
        result = run(held, ALBOX_FLASH, "--now", "--status")
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertNotIn("state=", self.output(result))
        self.assertEqual(snapshot(held), before)
        result = run(held, ALBOX_FLASH, "--now", "--cancel")
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertNotIn("CANCELLED", self.output(result))
        self.assertEqual(snapshot(held), before)

        plain = make_case("now-plain-url")
        result = run(plain, ALBOX_FLASH, URL)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("ARMED url=", result.stdout)
        self.assertNotIn(PROMPT, self.output(result))
        self.assertNotIn("reboot ", "\n".join(trace(plain)), trace(plain))
        print("PASS --now argument forms, usage, dry-run/mode rejection and plain arm unchanged")

    def test_arm_refuses_wrong_layout_and_old_geometry(self):
        scenarios = (
            ("wrong-layout", {"layout": "duo"}, "layout stamp is not single"),
            ("missing-layout", {"layout": None}, "layout stamp is not single"),
            ("old-geometry", {"size": OLD_IMAGE_SIZE}, "p1 geometry is not 2 GiB"),
        )
        for name, options, message in scenarios:
            with self.subTest(name=name):
                case = make_case("arm-guard-" + name, **options)
                before = snapshot(case)
                for args in ((URL,), (URL, "--test")):
                    result = run(case, ALBOX_FLASH, *args)
                    self.assertNotEqual(result.returncode, 0, self.output(result))
                    self.assertIn(message, self.output(result), self.output(result))
                    self.assertEqual(case["conf"].read_bytes(), UNARMED.encode())
                    self.assertFalse(case["bak"].exists())
                    self.assert_no_writes(trace(case))
                    self.assertNotIn("wget ", "\n".join(trace(case)), trace(case))
                    self.assertEqual(snapshot(case), before)
        print("reject-old-geometry-before-arm: wrong/missing layout and old 1 GiB p1 refused before extlinux edit, remount, sync or reboot")

    def test_init_refuses_old_geometry_before_mount_fetch_or_write(self):
        case, checksum = self.writer_case("init-old-geometry", size=OLD_IMAGE_SIZE)
        before = snapshot(case)
        result = run(case, INIT)
        output = self.output(result)
        self.assertEqual(result.returncode, 90, output)
        self.assertIn("H1: wrong p1 size", output, output)
        self.assertIn("actual=%d expected=%d" % (OLD_IMAGE_SIZE, IMAGE_SIZE), self.detail(result, "H1"), output)
        for marker in ("WRITE:", "R:", "H3:", "REBOOT-REQUEST"):
            self.assertNotIn(marker, output, output)
        lines = trace(case)
        self.assertNotIn("wget ", "\n".join(lines), lines)
        self.assertNotIn("mount -t ext4 -o ro,noload", "\n".join(lines), lines)
        self.assert_no_writes(lines)
        self.assertEqual(snapshot(case), before)
        print("PASS RAM preflight refuses a 1 GiB p1 with H1 before mount, fetch or write")

    def test_p1_partuuid_uses_partition_table_probe(self):
        case = make_case("real-blkid-arm")
        before = snapshot(case)
        result = run(case, ALBOX_FLASH, URL, "--test")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("TEST url=%s bmap=%s cid=%s" % (URL, BMAP_CHECKSUM, CID), result.stdout)
        self.assertIn("blkid -s PARTUUID -o value " + str(case["path"] / "dev/mmcblk0p1"), trace(case))
        self.assertNotIn("blkid -p -s PARTUUID", "\n".join(trace(case)))
        self.assertEqual(snapshot(case), before)
        self.assert_no_writes(trace(case))

        for name, partuuid in (("empty", ""), ("wrong", "deadbeef-01")):
            with self.subTest(name=name):
                case = make_case("real-blkid-refuse-" + name, partuuid=partuuid)
                before = snapshot(case)
                result = run(case, ALBOX_FLASH, URL, "--test")
                self.assertNotEqual(result.returncode, 0, self.output(result))
                self.assertIn("p1 PARTUUID mismatch on mmcblk0", self.output(result))
                self.assertEqual(snapshot(case), before)
                self.assert_no_writes(trace(case))
        print("PASS arm reads p1 PARTUUID from the partition table and refuses empty or wrong values")

    def test_init_p1_partuuid_uses_partition_table_probe_without_write(self):
        case, checksum = self.writer_case("real-blkid-init", http="404")
        result = run(case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("R: http-failure", result.stdout)
        self.assertNotIn("H1: wrong p1 PARTUUID", result.stdout)
        lines = trace(case)
        probe = "blkid -s PARTUUID -o value " + str(case["path"] / "dev/mmcblk0p1")
        self.assertIn(probe, lines)
        self.assertNotIn("blkid -p -s PARTUUID", "\n".join(lines))
        self.assertLess(trace_index(lines, probe), trace_index(lines, "wget "))
        self.assertNotIn("dd ", "\n".join(lines))
        self.assert_restore_order(case)

        for name, partuuid in (("empty", ""), ("wrong", "deadbeef-01")):
            with self.subTest(name=name):
                case, checksum = self.writer_case("real-blkid-h1-" + name, partuuid=partuuid, http="404")
                before = snapshot(case)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 90, self.output(result))
                self.assertIn("H1: wrong p1 PARTUUID", result.stdout)
                self.assertNotIn("REBOOT-REQUEST", result.stdout)
                self.assert_no_writes(trace(case))
                self.assertEqual(snapshot(case), before)
        print("PASS init reads p1 PARTUUID from the partition table, writes nothing on HTTP failure, and halts on empty or wrong values")

    def test_mp_remount_discipline(self):
        case = make_case("arming-mp", mp=True)
        result = run(case, ALBOX_FLASH, URL)
        self.assertEqual(result.returncode, 0, self.output(result))
        lines = trace(case)
        self.assertGreater(trace_index(lines, "mount -o remount,rw /"), -1)
        self.assertGreater(trace_index(lines, "mount -o remount,ro /"), -1)
        result = run(case, ALBOX_FLASH, "--cancel")
        self.assertEqual(result.returncode, 0, self.output(result))
        lines = trace(case)
        self.assertEqual(lines.count("mount -o remount,rw /"), 2)
        self.assertEqual(lines.count("mount -o remount,ro /"), 2)
        self.assertEqual(case["conf"].read_bytes(), UNARMED.encode())
        print("PASS MP arm/cancel remount rw then restore ro on every mutation")

    def test_bad_url_and_bmap_refuse_before_edit(self):
        for name, args, env, message in (
            ("bad-url", ["http://10.21.50.2:8080/no-stamp.rootfs.gz"], {}, "unsafe or unstamped URL"),
            ("unsafe-url", ["http://10.21.50.2:8080/a b-20261201001348.rootfs.gz"], {}, "unsafe or unstamped URL"),
            ("old-suffix", ["http://10.21.50.2:8080/albox-image-simple-graphics-solovox-z8pro.rootfs-20261201001348.p1img.gz"], {}, "unsafe or unstamped URL"),
            ("http-404", [URL], {"http": "404"}, None),
            ("bad-bmap", [URL], {"bmap": "badchecksum"}, None),
        ):
            case = make_case("refuse-" + name, **env)
            result = run(case, ALBOX_FLASH, *args)
            self.assertNotEqual(result.returncode, 0, name)
            if message:
                self.assertIn(message, self.output(result), name)
                self.assertNotIn("wget ", "\n".join(trace(case)), name)
            self.assertEqual(case["conf"].read_bytes(), UNARMED.encode(), name)
            self.assertFalse(case["bak"].exists(), name)
            self.assert_no_writes(trace(case))
        bad = make_case("refuse-invalid-checksum")
        bad["env"]["T561_BMAP"] = str(bad["path"] / "bmap/badchecksum.bmap")
        result = run(bad, ALBOX_FLASH, URL)
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertEqual(bad["conf"].read_bytes(), UNARMED.encode())
        print("PASS malformed/old-suffix URL, 404 and invalid bmap refuse before any edit")

    def test_repeated_arm_and_stale_backup(self):
        case = make_case("repeat-arm", armed=True)
        before = snapshot(case)
        result = run(case, ALBOX_FLASH, URL)
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertEqual(snapshot(case), before)
        self.assertIn("state=armed", run(case, ALBOX_FLASH, "--status").stdout)

        stale = make_case("stale-identical", rootfs_conf=UNARMED, rootfs_backup=UNARMED)
        self.assertIn("stale-backup identical", run(stale, ALBOX_FLASH, "--status").stdout)
        result = run(stale, ALBOX_FLASH, "--cancel")
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertEqual(stale["conf"].read_bytes(), UNARMED.encode())
        self.assertFalse(stale["bak"].exists())

        conflict = make_case("stale-differs", rootfs_conf=UNARMED, rootfs_backup=armed_config())
        before = snapshot(conflict)
        result = run(conflict, ALBOX_FLASH, "--cancel")
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertEqual(snapshot(conflict), before)
        print("PASS repeated arm and stale backup handling refuse unsafe edits")

    def test_arm_binds_root_disk_cid_among_duplicate_identities(self):
        case = make_case("arm-cid", root_source="/dev/mmcblk1p1")
        result = run(case, ALBOX_FLASH, URL)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("cid=%s" % OTHER_CID, result.stdout)
        self.assertIn("flash_cid=%s" % OTHER_CID, case["conf"].read_text())
        self.assertIn("/dev/mmcblk1p1", "\n".join(trace(case)))
        print("PASS arming binds the disk holding / by CID, not kernel number")

    def test_overlay_root_refuses_every_mode_before_trap_or_fetch(self):
        case = make_case(
            "overlay-gate", root_line=OVERLAY_ROOT_LINE, mounts=[LOWER_ROOT_LINE], armed=True
        )
        stage = case["path"] / "boot/extlinux/extlinux.conf.new"
        write(stage, "UNOWNED-STAGE\n")
        write(case["p1etc"] / "upper-marker", "UPPER-UNCHANGED\n")
        before = snapshot(case)
        for args in ((URL,), (URL, "--test"), (URL, "--now"), ("--status",), ("--cancel",)):
            with self.subTest(args=args):
                case["trace"].write_text("")
                result = run(case, ALBOX_FLASH, *args, stdin="y\n")
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("overlay root is not supported", output, output)
                self.assertEqual(snapshot(case), before, output)
                lines = trace(case)
                for forbidden in ("wget ", "mount ", "findmnt ", "blkid ", "blockdev ", "cp ", "mv ", "sync ", "rm "):
                    self.assertNotIn(forbidden, "\n".join(lines), lines)
                self.assertEqual(stage.read_text(), "UNOWNED-STAGE\n")
        print("PASS overlay root: arm/test/now/status/cancel refuse before fetch, remount or staging")

    def test_plain_root_never_removes_unowned_stage(self):
        case = make_case("plain-unowned-stage", mp=True, safe=True)
        stage = case["path"] / "boot/extlinux/extlinux.conf.new"
        write(stage, "UNOWNED-STAGE\n")
        before = snapshot(case)
        for args in ((URL,), (URL, "--test"), ("--cancel",)):
            with self.subTest(args=args):
                case["trace"].write_text("")
                result = run(case, ALBOX_FLASH, *args)
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("unexpected staged file", output, output)
                self.assertEqual(snapshot(case), before, output)
                self.assertNotIn("wget ", "\n".join(trace(case)), trace(case))
                self.assertNotIn("rm ", "\n".join(trace(case)), trace(case))
        print("PASS plain root: a pre-existing extlinux.conf.new is refused and never deleted")

    def test_safe_mode_arm_readback_and_cancel_preserve_unowned_stage(self):
        case = make_case("safe-arm-readback", mp=True, safe=True)
        result = run(case, ALBOX_FLASH, URL)
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("ARMED url=%s bmap=%s cid=%s" % (URL, BMAP_CHECKSUM, CID), output)
        lines = trace(case)
        rw = trace_index(lines, "mount -o remount,rw /")
        ro = trace_index(lines, "mount -o remount,ro /")
        self.assertGreater(rw, -1, lines)
        self.assertGreater(ro, rw, lines)
        self.assertTrue(any(index > ro and line.startswith("awk ") for index, line in enumerate(lines)), lines)
        self.assertIn("flash_url=%s" % URL, case["conf"].read_text())

        corrupt = make_case("safe-readback-reject", mp=True, safe=True)
        stub = corrupt["path"] / "bin/awk"
        write(stub, """#!/bin/sh
printf 'awk %s\\n' "$*" >> "$ALBOX_TRACE"
if [ "${T617_CORRUPT_READBACK:-0}" = 1 ] && grep -q '^DEFAULT flash' "$ALBOX_EXTLINUX"; then
  printf ' flash_url=wrong\\n' >> "$ALBOX_EXTLINUX"
fi
exec /bin/awk "$@"
""")
        stub.chmod(0o755)
        corrupt["env"]["T617_CORRUPT_READBACK"] = "1"
        result = run(corrupt, ALBOX_FLASH, URL)
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("physical p1 readback", output, output)
        self.assertNotIn("ARMED ", output, output)

        stage = case["path"] / "boot/extlinux/extlinux.conf.new"
        write(stage, "UNOWNED-STAGE\n")
        armed = case["conf"].read_bytes()
        result = run(case, ALBOX_FLASH, "--cancel")
        output = self.output(result)
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("unexpected staged file", output, output)
        self.assertEqual(case["conf"].read_bytes(), armed)
        self.assertEqual(stage.read_text(), "UNOWNED-STAGE\n")
        self.assertEqual(case["bak"].read_bytes(), UNARMED.encode())

        stage.unlink()
        case["trace"].write_text("")
        result = run(case, ALBOX_FLASH, "--cancel")
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("CANCELLED", output)
        self.assertEqual(case["conf"].read_bytes(), UNARMED.encode())
        self.assertFalse(case["bak"].exists())
        lines = trace(case)
        ro = trace_index(lines, "mount -o remount,ro /")
        self.assertGreater(ro, -1, lines)
        self.assertTrue(any(index > ro and line.startswith("awk ") for index, line in enumerate(lines)), lines)
        print("PASS safe-mode arm: physical p1 readback before ARMED; cancel preserves unowned stage")

    def test_safe_mode_cancel_restores_physical_p1_selector(self):
        case = make_case("cancel-safe-valid", mp=True, safe=True, armed=True)
        self.assertEqual(case["conf"].read_bytes(), case["path"].joinpath("expected-armed").read_bytes())
        result = run(case, ALBOX_FLASH, "--cancel")
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("CANCELLED", output)
        self.assertEqual(case["conf"].read_bytes(), UNARMED.encode())
        self.assertFalse(case["bak"].exists())
        lines = trace(case)
        rw = trace_index(lines, "mount -o remount,rw /")
        ro = trace_index(lines, "mount -o remount,ro /")
        self.assertGreater(rw, -1, lines)
        self.assertGreater(ro, rw, lines)
        self.assertTrue(any(index > ro and line.startswith("awk ") for index, line in enumerate(lines)), lines)
        print("PASS safe-mode cancel: physical p1 selector restored and read back unarmed")

    def test_cancel_refuses_wrong_or_unresolved_p1_without_selector_write(self):
        scenarios = (
            ("non-p1-root", {"root_source": "/dev/mmcblk0p2"}, "root is not physical single p1"),
            ("wrong-partuuid", {"partuuid": "deadbeef-01"}, "p1 PARTUUID mismatch"),
            ("wrong-label", {"label": "data"}, "p1 LABEL mismatch"),
            ("old-geometry", {"size": OLD_IMAGE_SIZE}, "p1 geometry is not 2 GiB"),
            ("no-cid", {"cid": ""}, "root disk has no bound mmc CID"),
        )
        for name, options, message in scenarios:
            with self.subTest(name=name):
                case = make_case("cancel-refuse-" + name, mp=True, safe=True, armed=True, **options)
                before = snapshot(case)
                result = run(case, ALBOX_FLASH, "--cancel")
                output = self.output(result)
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(message, output, output)
                self.assertEqual(snapshot(case), before, output)
                self.assertEqual(case["conf"].read_bytes(), case["path"].joinpath("expected-armed").read_bytes())
                self.assertEqual(case["bak"].read_bytes(), UNARMED.encode())
                lines = trace(case)
                self.assert_no_writes(lines)
                for forbidden in ("mount -o remount,rw /", "cp ", "mv ", "sync ", "rm "):
                    self.assertNotIn(forbidden, "\n".join(lines), lines)
        print("PASS cancel p1 gate: wrong/unresolved p1 refuses with armed selector byte-identical")

    def test_writer_success_reboots_and_verifies_p1(self):
        case, checksum = self.writer_case("writer-success", writer_options={"gap": True})
        result = run(case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("WRITE-OK", result.stdout)
        self.assertIn("REBOOT-REQUEST", result.stdout)
        self.assertNotIn("H3:", result.stdout)
        self.assertNotIn("R:", result.stdout)
        lines = trace(case)
        ro = trace_index(lines, "mount -t ext4 -o ro,noload")
        bak = trace_index(lines, "extlinux.conf.bak")
        unmount = trace_index(lines, "umount ")
        write = trace_index(lines, "albox-flash-stream")
        flush = trace_index(lines, "blockdev --flushbufs")
        reboot = trace_index(lines, "reboot ")
        self.assertGreater(ro, -1, lines)
        self.assertGreater(bak, ro, lines)
        self.assertGreater(unmount, bak, lines)
        self.assertGreater(write, unmount, lines)
        self.assertGreater(flush, write, lines)
        self.assertGreater(reboot, flush, lines)
        self.assertLess(trace_index(lines, "mount -t ext4 -o rw"), 0, lines)
        self.assertLess(trace_index(lines, "cp "), 0, lines)
        self.assertLess(trace_index(lines, "mv "), 0, lines)
        target = case["path"] / "dev/mmcblk0p1"
        self.assertGreaterEqual(target.stat().st_size, (WRITER_RANGES[-1][1] + 1) * 4096, lines)
        mapped = [int(line.split("=", 1)[1]) for line in lines if line.startswith("stream-mapped=")]
        self.assertEqual(mapped, [len(WRITER_RANGES) * 4096], lines)
        self.assertLess(mapped[0], IMAGE_SIZE)
        for first, last in WRITER_RANGES:
            self.assertEqual(sha256_range(target, first, last), sha256_range(case["image"], first, last))
        with open(target, "rb") as source:
            source.seek(4096)
            self.assertEqual(source.read(12), b"OLD-GAP-DATA")
        self.assertIn("progress %d/%d" % (IMAGE_SIZE, IMAGE_SIZE), self.output(result))
        print("PASS writer skips unmapped holes, preserves old gap, verifies ranges/build stamp and reboots")

    def test_short_pipe_reads_with_partial_records_succeed_with_mapped_writer(self):
        case, checksum = self.writer_case("writer-short-reads", gunzip="throttle")
        image = pathlib.Path(case["image"])
        self.assertEqual(image.stat().st_size, IMAGE_SIZE)
        self.assertEqual(sha256_file(image), FIXTURE_SHA256)
        p2 = case["path"] / "dev/mmcblk0p2"
        before = p2.read_bytes()
        result = run(case, INIT)
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("WRITE-OK", output, output)
        self.assertIn("REBOOT-REQUEST", output, output)
        self.assertEqual(p2.read_bytes(), before)
        target = case["path"] / "dev/mmcblk0p1"
        for first, last in WRITER_RANGES:
            self.assertEqual(sha256_range(target, first, last), sha256_range(image, first, last))
        self.assertNotIn("head ", "\n".join(trace(case)))
        self.assertNotIn("conv=fsync", "\n".join(trace(case)))
        print("PASS partial pipe records still produce exact mapped writes and progress")

    def test_mapped_range_read_error_fails_closed_with_offset_diagnostics(self):
        case, checksum = self.writer_case("writer-range-read-error", dd="range-read-error")
        result = run(case, INIT)
        output = self.output(result)
        self.assertEqual(result.returncode, 92, output)
        self.assertIn("H3: step=range", output, output)
        detail = self.detail(result, "H3")
        for fragment in ("first=8192", "last=8192", "read_error=yes"):
            self.assertIn(fragment, detail, output)
        self.assertNotIn("REBOOT-REQUEST", output, output)
        lines = trace(case)
        self.assertLess(trace_index(lines, "reboot "), 0, lines)
        self.assertLess(trace_index(lines, "cp "), 0, lines)
        self.assertLess(trace_index(lines, "mv "), 0, lines)
        print("PASS mapped range read error fails closed with block offset and read_error detail")

    def test_init_selects_armed_cid_with_duplicate_identities(self):
        case, checksum = self.writer_case("init-cid")
        result = run(case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("WRITE-OK", result.stdout)
        self.assertIn("/dev/mmcblk0p1", "\n".join(trace(case)))
        partuuid_lines = [line for line in trace(case) if line.startswith("blkid -s PARTUUID")]
        self.assertTrue(partuuid_lines, trace(case))
        self.assertNotIn("blkid -p -s PARTUUID", "\n".join(trace(case)))
        self.assertEqual(partuuid_lines[0], "blkid -s PARTUUID -o value " + str(case["path"] / "dev/mmcblk0p1"))
        self.assertNotIn("blkid -s PARTUUID -o value " + str(case["path"] / "dev/mmcblk1p1"), partuuid_lines)
        self.assertIn("albox-flash-stream ", "\n".join(trace(case)))
        self.assertNotIn(str(case["path"] / "dev/mmcblk1p1"), "\n".join(trace(case)))
        print("PASS init selects the CID-bound disk among duplicate PARTUUID/LABEL disks")

    def test_init_skips_mmcblk_boot_partitions_without_cid(self):
        case, checksum = self.writer_case("init-cid-boot")
        (case["path"] / "sys/block/mmcblk0boot0").mkdir(parents=True, exist_ok=True)
        (case["path"] / "sys/block/mmcblk0boot1").mkdir(parents=True, exist_ok=True)
        result = run(case, INIT)
        output = self.output(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("WRITE-OK", result.stdout, output)
        self.assertNotIn("can't open", output, output)
        self.assertIn("albox-flash-stream ", "\n".join(trace(case)))
        print("PASS init skips mmcblk0boot0/1 without device/cid silently and selects armed CID")

    def test_init_dhcp_retries_before_fetch(self):
        case, checksum = self.writer_case("init-dhcp")
        result = run(case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("DHCP: lease acquired on eth0", result.stdout)
        lines = trace(case)
        self.assertEqual([line for line in lines if line.startswith("udhcpc ")], ["udhcpc -i eth0 -n -q -t 1"], lines)
        self.assertLess(trace_index(lines, "udhcpc "), trace_index(lines, "wget "))
        self.assertLess(trace_index(lines, "mount -t ext4 -o ro,noload"), trace_index(lines, "udhcpc "))

        no_lease = make_case("init-dhcp-no-lease", dhcp="none")
        result = run(no_lease, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("R: dhcp-no-lease", result.stdout)
        self.assertIn("REBOOT-REQUEST", result.stdout)
        lines = trace(no_lease)
        self.assertEqual(len([line for line in lines if line.startswith("udhcpc ")]), 3, lines)
        self.assertLess(trace_index(lines, "udhcpc "), trace_index(lines, "mount -t ext4 -o rw"))
        self.assertLess(trace_index(lines, "udhcpc "), trace_index(lines, "cp "))
        self.assertLess(trace_index(lines, "udhcpc "), trace_index(lines, "reboot "))
        self.assertNotIn("wget ", "\n".join(lines))
        self.assertEqual(no_lease["p1conf"].read_bytes(), UNARMED.encode())
        self.assert_restore_order(no_lease)
        print("PASS init bounded DHCP retries before fetch; no lease restores and reboots")

    def test_restore_and_reboot_cases(self):
        for name, options in (
            ("no-lease", {"http": "error"}),
            ("http-404", {"http": "404"}),
            ("checksum-mismatch", {"bmap": "other"}),
            ("size-mismatch", {"bmap": "badsize"}),
            ("owned-ro-preflight", {"http": "404"}),
        ):
            with self.subTest(name=name):
                case = make_case("restore-" + name, **options)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 0, self.output(result))
                self.assertIn("R:", result.stdout, name)
                self.assertIn("REBOOT-REQUEST", result.stdout, name)
                self.assertEqual(case["p1conf"].read_bytes(), UNARMED.encode(), name)
                self.assertFalse((case["path"] / "p1/boot/extlinux/extlinux.conf.new").exists(), name)
                self.assert_restore_order(case)
        print("PASS R: no lease, 404, checksum/size mismatch and owned ro preflight restore and reboot")

    def test_h1_halt_cases_are_byte_identical(self):
        scenarios = {
            "missing-cid": {"cid": "0000000000000000000000000000000000"},
            "wrong-label": {"label": "data"},
            "missing-backup": {"p1_backup": None},
            "untrustworthy-backup": {"p1_backup": "DEFAULT flash\n"},
            "ro-mount-failure": {"fail_ro": 1},
            "preflight-umount-failure": {"fail_umount": 1},
            "foreign-mount": {"mounts": ["/dev/mmcblk0p1 /boot ext4 ro 0 0"]},
            "foreign-label-mount": {"mounts": ["LABEL=rootfs /boot ext4 rw 0 0"]},
            "foreign-partuuid-mount": {"mounts": ["PARTUUID=abcd1234-01 /mnt/backups ext4 ro 0 0"]},
            "rw-mount-failure": {"http": "404", "fail_rw": 1},
        }
        details = {
            "missing-cid": "expected=cid actual=" + "0" * 32,
            "wrong-label": "actual=data expected=rootfs",
            "missing-backup": "expected=readable",
            "untrustworthy-backup": "rc=1",
            "ro-mount-failure": "rc=1",
            "preflight-umount-failure": "rc=1",
            "foreign-mount": "observed=mounted expected=none",
            "foreign-label-mount": "observed=mounted expected=none",
            "foreign-partuuid-mount": "observed=mounted expected=none",
            "rw-mount-failure": "rc=1",
        }
        for name, options in scenarios.items():
            with self.subTest(name=name):
                case = make_case("h1-" + name, **options)
                before = snapshot(case)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 90, self.output(result))
                self.assertIn("H1:", result.stdout, name)
                self.assertIn(details[name], self.detail(result, "H1"), name)
                self.assertIn("next power-on re-enters flash mode", result.stdout, name)
                self.assertNotIn("REBOOT-REQUEST", result.stdout, name)
                self.assert_no_writes(trace(case), allow_rw_attempt=(name == "rw-mount-failure"))
                self.assertEqual(snapshot(case), before, name)

        duplicate = make_case("h1-duplicate-cid")
        write(duplicate["path"] / "sys/block/mmcblk1/device/cid", CID + "\n")
        before = snapshot(duplicate)
        result = run(duplicate, INIT)
        self.assertEqual(result.returncode, 90, self.output(result))
        self.assertIn("H1: armed CID matched 2 disks", result.stdout)
        self.assertIn("found=2 expected=1", self.detail(result, "H1"))
        self.assert_no_writes(trace(duplicate))
        self.assertEqual(snapshot(duplicate), before)
        print("PASS H1 missing/duplicate CID, wrong label, backup/mount failures and foreign mounts are zero-write")

    def test_h2_halt_cases_name_failed_step(self):
        scenarios = {
            "cp": {"fail_cp": 1, "armed_after": True},
            "sync-before-mv": {"fail_sync": 1, "armed_after": True},
            "mv": {"fail_mv": 1, "armed_after": True},
            "compare": {"corrupt_copy": 1, "armed_after": False},
            "sync-after-mv": {"fail_sync": 1, "armed_after": False},
            "umount": {"fail_umount": 1, "armed_after": False},
        }
        for name, options in scenarios.items():
            with self.subTest(name=name):
                case = make_case("h2-" + name, http="404")
                for key in ("fail_cp", "fail_sync", "fail_mv", "corrupt_copy", "fail_umount"):
                    case["env"]["T561_" + key.upper()] = "1" if options.get(key) else "0"
                if name == "sync-after-mv":
                    case["env"]["T561_FAIL_SYNC"] = "0"
                    case["env"]["T561_SYNC_COUNT"] = str(case["path"] / "sync-count")
                    stub = case["path"] / "bin/sync"
                    write(stub, """#!/bin/sh
printf 'sync %s\\n' "$*" >> "$ALBOX_TRACE"
count=0
[ -f "$T561_SYNC_COUNT" ] && read count < "$T561_SYNC_COUNT"
count=$((count + 1))
printf '%s\\n' "$count" > "$T561_SYNC_COUNT"
[ "$count" -eq 2 ] && exit 1
exit 0
""")
                    stub.chmod(0o755)
                if name == "umount":
                    case["env"]["T561_FAIL_UMOUNT"] = "0"
                    case["env"]["T561_UMOUNT_COUNT"] = str(case["path"] / "umount-count")
                    stub = case["path"] / "bin/umount"
                    write(stub, """#!/bin/sh
printf 'umount %s\\n' "$*" >> "$ALBOX_TRACE"
count=0
[ -f "$T561_UMOUNT_COUNT" ] && read count < "$T561_UMOUNT_COUNT"
count=$((count + 1))
printf '%s\\n' "$count" > "$T561_UMOUNT_COUNT"
[ "$count" -eq 2 ] && exit 1
exit 0
""")
                    stub.chmod(0o755)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 91, self.output(result))
                self.assertIn("H2: step=" + name, result.stdout, name)
                detail = self.detail(result, "H2")
                if name == "compare":
                    self.assertIn("expected=identical actual=mismatch", detail, name)
                else:
                    self.assertIn("rc=1", detail, name)
                self.assertNotIn("REBOOT-REQUEST", result.stdout, name)
                self.assertNotIn("dd ", "\n".join(trace(case)))
                if name == "compare":
                    expected = "CORRUPT\n"
                elif options.get("armed_after"):
                    expected = armed_config()
                else:
                    expected = UNARMED
                self.assertEqual(case["p1conf"].read_bytes(), expected.encode(), name)
                self.assertFalse((case["path"] / "p1/boot/extlinux/extlinux.conf.new").exists(), name)
        print("PASS H2 injects cp/sync/mv/compare/umount failures, names the step and never reboots")

    def test_writer_stream_failures_halt_without_restore(self):
        scenarios = (
            ("short", {"gunzip": "prefix", "short_bytes": 4096 * 100}, "writer", "writer=1"),
            ("overlong", {"extra": "OVERLONG-BYTES"}, "writer", "writer=1"),
            ("wget", {"wget_rootfs_fail": 1}, "wget", "wget=1"),
            ("gunzip", {"gunzip": "fail"}, "gunzip", "gunzip=1"),
            ("writer", {"writer_fail": 1}, "writer", "writer=1"),
            ("sync", {"fail_sync": 1}, "sync", "rc=1"),
            ("flush", {"fail_flush": 1}, "flushbufs", "rc=1"),
        )
        for name, options, step, detail_fragment in scenarios:
            with self.subTest(name=name):
                case, checksum = self.writer_case("writer-" + name, **options)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 92, self.output(result))
                self.assertIn("H3: step=" + step, result.stdout, name)
                detail = self.detail(result, "H3")
                self.assertIn(detail_fragment, detail, name)
                if name == "overlong":
                    counted = re.search(r"stream_bytes=(\d+)", detail)
                    self.assertIsNotNone(counted, detail)
                    self.assertEqual(int(counted.group(1)), IMAGE_SIZE, detail)
                    self.assertIn("overlong stream", self.output(result), self.output(result))
                self.assertIn("flash the full wic", result.stdout, name)
                self.assertNotIn("REBOOT-REQUEST", result.stdout, name)
                self.assertNotIn("R:", result.stdout, name)
                lines = trace(case)
                self.assertLess(trace_index(lines, "cp "), 0, lines)
                self.assertLess(trace_index(lines, "mv "), 0, lines)
                self.assertLess(trace_index(lines, "reboot "), 0, lines)
                self.assertGreaterEqual(trace_index(lines, "albox-flash-stream"), 0, lines)
        print("PASS short/overlong streams, wget/writer failures and flush failure exit 92 with no restore or reboot")

    def test_writer_filesystem_guard_halts_after_write(self):
        scenarios = (
            ("label", {"post_label": "data"}, "label=data expected_label=rootfs"),
            ("uuid", {"uuid": "11111111-2222-4333-8444-555555555555"}, "expected_uuid=9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90"),
        )
        for name, options, detail_fragment in scenarios:
            with self.subTest(name=name):
                case, checksum = self.writer_case("writer-fs-" + name, **options)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 92, self.output(result))
                self.assertIn("H3: step=filesystem", result.stdout, name)
                self.assertIn(detail_fragment, self.detail(result, "H3"), name)
                self.assertIn("flash the full wic", result.stdout, name)
                self.assertNotIn("REBOOT-REQUEST", result.stdout, name)
                self.assertNotIn("R:", result.stdout, name)
                lines = trace(case)
                self.assertGreaterEqual(trace_index(lines, "albox-flash-stream"), 0, lines)
                self.assertLess(trace_index(lines, "cp "), 0, lines)
                self.assertLess(trace_index(lines, "mv "), 0, lines)
                self.assertLess(trace_index(lines, "reboot "), 0, lines)
        print("PASS wrong post-write LABEL/UUID exit 92 with no restore or reboot")

    def test_writer_malformed_bmap_ranges_take_prewrite_r_path(self):
        probe = make_case("writer-probe")
        image = make_image(probe["path"] / "image.bin")
        sums = [sha256_range(image, first, last) for first, last in WRITER_RANGES]
        bodies = (
            ("bad-count", writer_bmap(WRITER_RANGES, sums, mapped=4)),
            ("overlap", writer_bmap(((0, 8), (8, 8), (200000, 200000)), sums)),
            ("out-of-bounds", writer_bmap(((0, 0), (IMAGE_BLOCKS, IMAGE_BLOCKS), (200000, 200000)), sums)),
        )
        for name, body in bodies:
            with self.subTest(name=name):
                case, checksum = self.writer_case("writer-" + name, writer_options={"body": body})
                before = case["p1conf"].read_bytes()
                result = run(case, INIT)
                self.assertEqual(result.returncode, 0, self.output(result))
                self.assertIn("R: invalid-bmap-ranges", result.stdout, name)
                self.assertIn("REBOOT-REQUEST", result.stdout, name)
                self.assertEqual(case["p1conf"].read_bytes(), UNARMED.encode(), name)
                self.assertNotEqual(case["p1conf"].read_bytes(), before, name)
                lines = trace(case)
                self.assertLess(trace_index(lines, "albox-flash-stream"), 0, lines)
                self.assertGreater(trace_index(lines, "cp "), 0, lines)
        print("PASS malformed range count, overlap and out-of-bounds bmaps restore and reboot before any write")

    def test_writer_corrupted_range_hashes_halt_after_write(self):
        probe = make_case("writer-probe-verify")
        image = make_image(probe["path"] / "image.bin")
        sums = [sha256_range(image, first, last) for first, last in WRITER_RANGES]
        bad_range = list(sums)
        bad_range[0] = "b" * 64
        scenarios = (
            ("readback", {"dd": "range-corrupt"}, "range", "first=8192 last=8192 expected="),
            ("write", {"writer_options": {"body": corrupt_range_checksum(writer_bmap(WRITER_RANGES, sums))}}, "writer",
             "writer=1"),
        )
        for name, options, step, detail_fragment in scenarios:
            with self.subTest(name=name):
                writer_options = options.get("writer_options", {})
                case_options = {key: value for key, value in options.items() if key != "writer_options"}
                case, checksum = self.writer_case("writer-corrupt-" + name, writer_options=writer_options, **case_options)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 92, self.output(result))
                self.assertIn("H3: step=" + step, result.stdout, name)
                self.assertIn(detail_fragment, self.detail(result, "H3"), name)
                self.assertNotIn("REBOOT-REQUEST", result.stdout, name)
                lines = trace(case)
                self.assertLess(trace_index(lines, "cp "), 0, lines)
                self.assertLess(trace_index(lines, "mv "), 0, lines)
                self.assertNotIn("R:", result.stdout, name)
        print("PASS corrupted mapped range fails at write hash or read-back with no restore or reboot")

    def initramfs_archive(self):
        self.assertTrue(INITRAMFS.is_file(), "missing built initramfs: %s" % INITRAMFS)
        with gzip.open(INITRAMFS, "rb") as source:
            data = source.read()
        result = subprocess.run(["cpio", "-itv"], input=data, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        entries = {}
        for line in result.stdout.decode(errors="replace").splitlines():
            fields = line.split()
            if len(fields) < 9:
                continue
            name_field = fields[9:] if fields[0][0] in "bc" else fields[8:]
            name, _, target = " ".join(name_field).partition(" -> ")
            entries[name] = {"mode": fields[0], "line": line, "target": target}
        return data, entries

    def assert_archive_entry(self, entries, name, kind=None, executable=False):
        self.assertTrue(name in entries, "missing %s in built initramfs" % name)
        mode = entries[name]["mode"]
        if kind:
            self.assertEqual(mode[0], kind, "%s: %s" % (name, entries[name]["line"]))
        if executable:
            self.assertIn("x", mode[1:], "%s: %s" % (name, entries[name]["line"]))

    def assert_archive_link(self, entries, name, target):
        self.assertTrue(name in entries, "missing %s in built initramfs" % name)
        self.assertEqual(entries[name]["target"], target, entries[name]["line"])

    def assert_archive_device(self, entries, name, kind, major, minor):
        self.assertTrue(name in entries, "missing %s in built initramfs" % name)
        fields = entries[name]["line"].split()
        self.assertEqual(fields[0][0], kind, entries[name]["line"])
        self.assertEqual((fields[4], fields[5]), ("%d," % major, str(minor)), entries[name]["line"])

    def initramfs_file(self, data, name):
        result = subprocess.run(["cpio", "-i", "--to-stdout", name], input=data, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return result.stdout.decode(errors="replace")

    @unittest.skipUnless(INITRAMFS.is_file(), "built initramfs is a T581 child 5 release artifact")
    def test_built_initramfs_has_real_boot_root_and_dependencies(self):
        data, entries = self.initramfs_archive()
        if "usr/sbin/albox-writer-lib.sh" not in entries:
            self.skipTest("built initramfs predates T586; T587 rebuild owns the shared-writer artifact")
        for path in (
            "proc", "sys", "dev", "tmp", "run", "etc", "bin", "sbin",
            "usr/bin", "usr/sbin", "lib", "usr/share/udhcpc", "etc/udhcpc.d",
        ):
            self.assert_archive_entry(entries, path, kind="d")
        for name, major, minor in (("dev/console", 5, 1), ("dev/null", 1, 3)):
            self.assert_archive_device(entries, name, "c", major, minor)
        self.assert_archive_entry(entries, "init", kind="-", executable=True)
        for script in (
            "usr/sbin/albox-writer-lib.sh",
            "usr/sbin/albox-flash-stream",
            "usr/sbin/albox-flash-lib.sh",
            "usr/sbin/albox-flash-writer.sh",
            "usr/share/udhcpc/default.script",
            "etc/udhcpc.d/50default",
        ):
            self.assert_archive_entry(entries, script, kind="-", executable=True)
        applets = {
            "bin/sh": "/bin/busybox.nosuid",
            "bin/mount": "/bin/busybox.nosuid",
            "bin/umount": "/bin/busybox.nosuid",
            "usr/bin/awk": "/bin/busybox.nosuid",
            "sbin/blkid": "/sbin/blkid.util-linux",
            "sbin/blockdev": "/sbin/blockdev.util-linux",
            "sbin/udhcpc": "/bin/busybox.nosuid",
            "usr/bin/wget": "/bin/busybox.nosuid",
            "bin/gunzip": "/bin/busybox.nosuid",
            "bin/dd": "/bin/busybox.nosuid",
            "usr/bin/head": "/bin/busybox.nosuid",
            "usr/bin/tee": "/bin/busybox.nosuid",
            "usr/bin/mkfifo": "/bin/busybox.nosuid",
            "usr/bin/wc": "/bin/busybox.nosuid",
            "usr/bin/sha256sum": "/bin/busybox.nosuid",
            "usr/bin/tr": "/bin/busybox.nosuid",
            "bin/sed": "/bin/busybox.nosuid",
            "bin/grep": "/bin/busybox.nosuid",
            "bin/sync": "/bin/busybox.nosuid",
            "sbin/reboot": "/bin/busybox.nosuid",
            "bin/sleep": "/bin/busybox.nosuid",
            "bin/mkdir": "/bin/busybox.nosuid",
            "bin/cp": "/bin/busybox.nosuid",
            "bin/mv": "/bin/busybox.nosuid",
            "bin/rm": "/bin/busybox.nosuid",
            "bin/cat": "/bin/busybox.nosuid",
            "usr/bin/cmp": "/bin/busybox.nosuid",
            "usr/bin/readlink": "/bin/busybox.nosuid",
            "bin/run-parts": "/bin/busybox.nosuid",
            "sbin/ip": "/bin/busybox.nosuid",
        }
        for name, target in applets.items():
            self.assert_archive_link(entries, name, target)
            self.assert_archive_entry(entries, target.lstrip("/"), kind="-", executable=True)
        self.assert_archive_link(entries, "lib/ld-musl-aarch64.so.1", "../usr/lib/libc.so")
        self.assert_archive_entry(entries, "usr/lib/libc.so", kind="-", executable=True)
        self.assert_archive_link(entries, "lib/libblkid.so.1", "libblkid.so.1.1.0")
        self.assert_archive_entry(entries, "lib/libblkid.so.1.1.0", kind="-", executable=True)
        default_script = self.initramfs_file(data, "usr/share/udhcpc/default.script")
        self.assertIn("run-parts", default_script)
        self.assertIn("/etc/udhcpc.d", default_script)
        dhcp_config = self.initramfs_file(data, "etc/udhcpc.d/50default")
        for needle in ("/sbin/ip", "/proc/mounts", "/etc/resolv.conf"):
            self.assertIn(needle, dhcp_config, needle)
        print("PASS built initramfs: mount targets, console/null nodes, applets, loader and DHCP scripts")

    def test_extlinux_source_keeps_bsp_and_adds_flash(self):
        text = EXTLINUX.read_text()
        self.assertTrue(text.startswith("DEFAULT bsp\n"))
        self.assertEqual(text.count("DEFAULT "), 1)
        self.assertEqual(text.count("LABEL bsp"), 1)
        self.assertEqual(text.count("LABEL flash"), 1)
        bsp = text.split("LABEL bsp\n", 1)[1].split("LABEL flash", 1)[0]
        flash = text.split("LABEL flash\n", 1)[1]
        self.assertIn("  INITRD /boot/albox-flash-initramfs.cpio.gz\n", flash)
        self.assertNotIn("root=", flash)
        self.assertIn("clk_ignore_unused", flash)
        self.assertIn("console=ttyS0,115200", flash)
        self.assertIn("  LINUX /boot/vmlinuz-6.18.53-ophub\n", bsp)
        self.assertIn("  LINUX /boot/vmlinuz-6.18.53-ophub\n", flash)
        self.assertIn("  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n", bsp)
        self.assertIn("  FDT /boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb\n", flash)
        print("PASS extlinux.conf: DEFAULT bsp unchanged, flash label INITRD without root=")


if __name__ == "__main__":
    unittest.main()
