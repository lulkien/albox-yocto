import hashlib
import os
import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[4]
FILES = ROOT / "meta-solovox/recipes-core/flash-mode/files"
ALBOX_FLASH = FILES / "albox-flash"
INIT = FILES / "init"
LIB = FILES / "albox-flash-lib.sh"
EXTLINUX = ROOT / "meta-solovox/recipes-kernel/linux/files/extlinux.conf"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T561")

URL = "http://10.21.50.2:8080/solovox-z8pro/albox-image-graphics-solovox-z8pro.rootfs-20261201001348.p1img.gz"
CID = "1234567890abcdef1234567890abcdef"
OTHER_CID = "fedcba0987654321fedcba0987654321"
PARTUUID = "abcd1234-01"
IMAGE_SIZE = 1073741824
FLASH_APPEND = "  APPEND console=ttyS0,115200 console=tty0 panic=30 clk_ignore_unused\n"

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
esac
if [ -n "$output" ]; then
  if [ -n "$body" ]; then cat "$body" > "$output"; else printf 'image-stream\\n' > "$output"; fi
elif [ -n "$body" ]; then
  cat "$body"
else
  printf 'image-stream\\n'
fi
""",
    "blkid": """#!/bin/sh
printf 'blkid %s\\n' "$*" >> "$ALBOX_TRACE"
case "$*" in
  *PARTUUID*) printf '%s\\n' "${T561_PARTUUID:-abcd1234-01}" ;;
  *LABEL*) printf '%s\\n' "${T561_LABEL:-rootfs}" ;;
esac
""",
    "blockdev": """#!/bin/sh
printf 'blockdev %s\\n' "$*" >> "$ALBOX_TRACE"
printf '%s\\n' "${T561_SIZE:-1073741824}"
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
[ "${T561_FAIL_SYNC:-0}" = 0 ] || exit 1
""",
    "reboot": """#!/bin/sh
printf 'reboot %s\\n' "$*" >> "$ALBOX_TRACE"
""",
    "sleep": """#!/bin/sh
printf 'sleep %s\\n' "$*" >> "$ALBOX_TRACE"
""",
    "dd": """#!/bin/sh
printf 'dd %s\\n' "$*" >> "$ALBOX_TRACE"
exit 99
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
        case / "bmap",
        case / "work",
    ):
        directory.mkdir(parents=True, exist_ok=True)

    cid = options.get("cid", CID)
    other = options.get("other_cid", OTHER_CID)
    write(case / "sys/block/mmcblk0/device/cid", cid + "\n")
    write(case / "sys/block/mmcblk1/device/cid", other + "\n")
    for disk in ("mmcblk0", "mmcblk1"):
        for suffix in ("p1", "p2"):
            write(case / "dev" / (disk + suffix), b"device-sentinel")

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
    mounts = "LABEL=rootfs / ext4 %s 0 0\n" % root_mode
    mounts += "".join(line + "\n" for line in options.get("mounts", []))
    write(case / "proc/mounts", mounts)
    cmdline = options.get("cmdline")
    if cmdline is None:
        cmdline = "console=ttyS0,115200 flash_url=%s flash_bmap=%s flash_cid=%s\n" % (URL, BMAP_CHECKSUM, cid)
    if cmdline:
        write(case / "proc/cmdline", cmdline)

    write(case / "expected-unarmed", UNARMED)
    write(case / "expected-armed", armed_config(cid))
    for name, body in STUBS.items():
        stub = case / "bin" / name
        write(stub, body)
        stub.chmod(0o755)

    env = os.environ.copy()
    env.update(
        {
            "PATH": "%s:/usr/bin:/bin" % (case / "bin"),
            "ALBOX_TRACE": str(case / "trace"),
            "ALBOX_LIB": str(LIB),
            "ALBOX_SYSFS": str(case / "sys"),
            "ALBOX_PROC": str(case / "proc"),
            "ALBOX_DEV": str(case / "dev"),
            "ALBOX_EXTLINUX": str(case / "boot/extlinux/extlinux.conf"),
            "ALBOX_P1_MNT": str(case / "p1"),
            "ALBOX_TMP": str(case / "work"),
            "ALBOX_TEST": "1",
            "T561_BMAP": str(case / "bmap/valid.bmap"),
            "T561_BMAP_OTHER": str(case / "bmap/other.bmap"),
            "T561_BMAP_BADSIZE": str(case / "bmap/badsize.bmap"),
            "T561_BMAP_BADCHECKSUM": str(case / "bmap/badchecksum.bmap"),
            "T561_HTTP": options.get("http", "ok"),
            "T561_DHCP": options.get("dhcp", "lease"),
            "T561_BMAP": str(case / ("bmap/%s.bmap" % options.get("bmap", "valid"))),
            "T561_LABEL": options.get("label", "rootfs"),
            "T561_PARTUUID": options.get("partuuid", PARTUUID),
            "T561_SIZE": str(options.get("size", IMAGE_SIZE)),
            "T561_ROOT_SOURCE": options.get("root_source", "/dev/mmcblk0p2"),
            "T561_FAIL_RO": "1" if options.get("fail_ro") else "0",
            "T561_FAIL_RW": "1" if options.get("fail_rw") else "0",
            "T561_FAIL_REMOUNT_RW": "1" if options.get("fail_remount_rw") else "0",
            "T561_FAIL_UMOUNT": "1" if options.get("fail_umount") else "0",
            "T561_FAIL_CP": "1" if options.get("fail_cp") else "0",
            "T561_CORRUPT_COPY": "1" if options.get("corrupt_copy") else "0",
            "T561_FAIL_SYNC": "1" if options.get("fail_sync") else "0",
            "T561_FAIL_MV": "1" if options.get("fail_mv") else "0",
        }
    )
    return {
        "path": case,
        "env": env,
        "conf": case / "boot/extlinux/extlinux.conf",
        "bak": case / "boot/extlinux/extlinux.conf.bak",
        "p1conf": case / "p1/boot/extlinux/extlinux.conf",
        "p1bak": case / "p1/boot/extlinux/extlinux.conf.bak",
        "trace": case / "trace",
    }


def run(case, script, *args):
    return subprocess.run(
        ["/bin/sh", str(script), *args],
        env=case["env"],
        cwd=str(case["path"]),
        capture_output=True,
        text=True,
        timeout=15,
    )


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
    def output(self, result):
        return result.stdout + result.stderr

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
        for name, args, env in (
            ("bad-url", ["http://10.21.50.2:8080/no-stamp.p1img.gz"], {}),
            ("unsafe-url", ["http://10.21.50.2:8080/a b-20261201001348.p1img.gz"], {}),
            ("http-404", [URL], {"http": "404"}),
            ("bad-bmap", [URL], {"bmap": "badchecksum"}),
        ):
            case = make_case("refuse-" + name, **env)
            result = run(case, ALBOX_FLASH, *args)
            self.assertNotEqual(result.returncode, 0, name)
            self.assertEqual(case["conf"].read_bytes(), UNARMED.encode(), name)
            self.assertFalse(case["bak"].exists(), name)
            self.assert_no_writes(trace(case))
        bad = make_case("refuse-invalid-checksum")
        bad["env"]["T561_BMAP"] = str(bad["path"] / "bmap/badchecksum.bmap")
        result = run(bad, ALBOX_FLASH, URL)
        self.assertNotEqual(result.returncode, 0, self.output(result))
        self.assertEqual(bad["conf"].read_bytes(), UNARMED.encode())
        print("PASS malformed URL, 404 and invalid bmap refuse before any edit")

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
        case = make_case("arm-cid", root_source="/dev/mmcblk1p2")
        result = run(case, ALBOX_FLASH, URL)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("cid=%s" % OTHER_CID, result.stdout)
        self.assertIn("flash_cid=%s" % OTHER_CID, case["conf"].read_text())
        self.assertIn("/dev/mmcblk1p1", "\n".join(trace(case)))
        print("PASS arming binds the disk holding / by CID, not kernel number")

    def test_init_normal_prewrite_handoff(self):
        case = make_case("init-normal")
        result = run(case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("PREWRITE-HANDOFF", result.stdout)
        self.assertIn("PARKED", result.stdout)
        self.assertNotIn("REBOOT-REQUEST", result.stdout)
        lines = trace(case)
        ro = trace_index(lines, "mount -t ext4 -o ro,noload")
        bak = trace_index(lines, "extlinux.conf.bak")
        unmount = trace_index(lines, "umount ")
        self.assertGreater(ro, -1, lines)
        self.assertGreater(bak, ro, lines)
        self.assertGreater(unmount, bak, lines)
        self.assertLess(trace_index(lines, "mount -t ext4 -o rw"), 0, lines)
        self.assert_no_writes(lines)
        print("PASS init ro,noload preflight reads backup then stops at C3 handoff")

    def test_init_selects_armed_cid_with_duplicate_identities(self):
        case = make_case("init-cid")
        result = run(case, INIT)
        self.assertEqual(result.returncode, 0, self.output(result))
        self.assertIn("PREWRITE-HANDOFF", result.stdout)
        self.assertIn("/dev/mmcblk0p1", "\n".join(trace(case)))
        partuuid_lines = [line for line in trace(case) if line.startswith("blkid -p -s PARTUUID")]
        self.assertTrue(partuuid_lines, trace(case))
        self.assertIn("/dev/mmcblk0p1", partuuid_lines[0])
        self.assertNotIn("/dev/mmcblk1p1", "\n".join(partuuid_lines))
        print("PASS init selects the CID-bound disk among duplicate PARTUUID/LABEL disks")

    def test_init_dhcp_retries_before_fetch(self):
        case = make_case("init-dhcp")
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
        for name, options in scenarios.items():
            with self.subTest(name=name):
                case = make_case("h1-" + name, **options)
                before = snapshot(case)
                result = run(case, INIT)
                self.assertEqual(result.returncode, 90, self.output(result))
                self.assertIn("H1:", result.stdout, name)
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
