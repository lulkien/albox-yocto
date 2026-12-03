#!/usr/bin/env python3
"""Focused duo-layout proof: WIC geometry, p1 boot files, slot payloads, grow-data.

The ext4 operations run in the repository's Yocto host container so the test
never needs root or a live card. All artifacts are disposable scratch files.
"""

import gzip
import hashlib
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRATCH = ROOT / "tmp/duo-layout-proof"
DOCKER = ROOT / "scripts/yocto-docker.sh"
IMAGE = "solovox-yocto-host:scarthgap"
BMAP_SCRIPT = pathlib.Path("/usr/bin/bmaptool")
BMAP_MODULE = pathlib.Path("/usr/lib/python3/dist-packages/bmaptool")
HELPER = ROOT / "meta-solovox/recipes-core/images/files/albox-duo-finalize.sh"
SELECTOR = ROOT / "meta-solovox/recipes-core/images/files/extlinux-duo.conf"
GROW = ROOT / "meta-solovox/recipes-core/grow-data/files/grow-data"
MP_RECIPE = ROOT / "meta-albox/recipes-core/images/albox-image-graphics-mp.bb"
MP_ID_HELPER = ROOT / "meta-albox/recipes-core/images/files/albox-mp-lower-id.py"
MP_ID_PREFIX = "A-" + "0" * 64

MIB = 1024 * 1024
BOOT_MIB = 512
SLOT_MIB = 2048
DATA_MIB = 256
SLOT_BYTES = SLOT_MIB * MIB
WIC_SIZE = (1 + BOOT_MIB + 2 * SLOT_MIB + DATA_MIB) * MIB
BOOT_UUID = "b0070000-0000-4000-8000-000000000001"
A_UUID = "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90"
B_UUID = "b0000000-0000-4000-8000-000000000002"
DATA_UUID = "d0000000-0000-4000-8000-000000000004"
START_P1 = 2048
START_P2 = START_P1 + BOOT_MIB * 2048
START_P3 = START_P2 + SLOT_MIB * 2048
START_P4 = START_P3 + SLOT_MIB * 2048


def container(script, bmaptool=False):
    if bmaptool:
        assert BMAP_SCRIPT.exists() and BMAP_MODULE.exists(), "host bmaptool is required"
        command = [
            "docker", "run", "--rm",
            "-v", "%s:%s" % (ROOT, ROOT),
            "-v", "%s:%s:ro" % (BMAP_SCRIPT, BMAP_SCRIPT),
            "-v", "%s:%s:ro" % (BMAP_MODULE, BMAP_MODULE),
            "-w", str(ROOT), IMAGE, "sh", "-c", script,
        ]
    else:
        command = [str(DOCKER), "sh", "-c", script]
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode:
        raise AssertionError("%s\n%s" % (result.stdout, result.stderr))
    return result


def helper(mode, *args, bmaptool=False):
    quoted = " ".join("'" + str(arg).replace("'", "'\\''") + "'" for arg in args)
    result = container("sh %s %s %s" % (HELPER, mode, quoted), bmaptool=bmaptool)
    line = result.stdout.strip().splitlines()[-1]
    print(line)
    return line


def mbr_entries(path):
    with open(path, "rb") as source:
        source.seek(440)
        disk_id = "%08x" % struct.unpack("<I", source.read(4))[0]
        entries = []
        for number in range(4):
            source.seek(446 + 16 * number)
            raw = source.read(16)
            start, sectors = struct.unpack_from("<II", raw, 8)
            entries.append((raw[0], raw[4], start, sectors))
    return disk_id, entries


def make_wic(path):
    with open(path, "wb") as target:
        target.truncate(WIC_SIZE)
        target.seek(440)
        target.write(struct.pack("<I", 0xABCD1234))
        for number, (status, ptype, start, sectors) in enumerate((
            (128, 131, START_P1, BOOT_MIB * 2048),
            (0, 131, START_P2, SLOT_MIB * 2048),
            (0, 131, START_P3, SLOT_MIB * 2048),
            (0, 131, START_P4, DATA_MIB * 2048),
        )):
            target.seek(446 + 16 * number)
            target.write(bytes((status, 0xFE, 0xFF, 0xFF, ptype, 0xFE, 0xFF, 0xFF)) +
                         struct.pack("<II", start, sectors))
        target.seek(510)
        target.write(b"\x55\xaa")
        for offset, marker in ((8192, b"SPL-SENTINEL"),
                               (START_P1 * 512 + 4096, b"BOOT-SENTINEL"),
                               (START_P2 * 512 + 4096, b"A-SENTINEL"),
                               (START_P3 * 512 + 4096, b"B-SENTINEL"),
                               (START_P4 * 512 + 4096, b"DATA-SENTINEL")):
            target.seek(offset)
            target.write(marker)
    return path


def boot_tree(path):
    shutil.rmtree(path, ignore_errors=True)
    (path / "boot/extlinux").mkdir(parents=True)
    (path / "boot/extlinux/extlinux.conf").write_text(SELECTOR.read_text())
    for reference in re.findall(r"^\s*(?:LINUX|FDT|INITRD)\s+(/\S+)", SELECTOR.read_text(), re.M):
        target = path / reference.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(("boot-asset:" + reference + "\n").encode())
    (path / "boot/boot-extra.txt").write_text("extra-boot-asset\n")
    return path


def ext4_file(path, size, label, uuid, source):
    commands = [
        "truncate -s %d %s" % (size, path),
        "mkfs.ext4 -q -F -b 4096 -L %s -U %s -d %s %s" % (label, uuid, source, path),
    ]
    container("; ".join(commands))


def ext4_value(path, name):
    result = container("dumpe2fs -h %s 2>/dev/null | sed -n 's/^%s:  *//p'" % (path, name))
    return result.stdout.strip()


def ext4_cat(path, name):
    return container("debugfs -R 'cat /%s' %s 2>/dev/null" % (name, path)).stdout


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bmap_value(path, name):
    return int(ET.parse(path).getroot().findtext(name).strip())


def check_geometry():
    wic = make_wic(SCRATCH / "duo.wic")
    helper("check-wic", wic, BOOT_MIB, SLOT_MIB, DATA_MIB)
    assert mbr_entries(wic)[1][2][2] == START_P3
    bad = make_wic(SCRATCH / "bad.wic")
    with open(bad, "r+b") as target:
        target.seek(446 + 16 * 2 + 8)
        target.write(struct.pack("<I", START_P3 + 2048))
    rejected = subprocess.run([str(DOCKER), "sh", "-c",
                               "sh %s check-wic %s %d %d %d" % (HELPER, bad, BOOT_MIB, SLOT_MIB, DATA_MIB)],
                              text=True, capture_output=True)
    assert rejected.returncode != 0 and "p3" in rejected.stderr, rejected
    print("PASS bad p3 geometry rejected before any boot or payload write")


def check_boot_partition():
    wic = make_wic(SCRATCH / "boot.wic")
    boot = boot_tree(SCRATCH / "boot-source")
    work = SCRATCH / "boot-work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    helper("p1", wic, boot, work / "stage", work, BOOT_UUID, "boot", BOOT_MIB, SLOT_MIB, DATA_MIB)
    assert mbr_entries(wic) == ("abcd1234", [
        (128, 131, START_P1, BOOT_MIB * 2048),
        (0, 131, START_P2, SLOT_MIB * 2048),
        (0, 131, START_P3, SLOT_MIB * 2048),
        (0, 131, START_P4, DATA_MIB * 2048),
    ])
    copy = work / "p1-copy.ext4"
    container("dd if=%s of=%s bs=1M skip=1 count=%d status=none" % (wic, copy, BOOT_MIB))
    assert ext4_value(copy, "Filesystem volume name") == "boot"
    assert ext4_value(copy, "Filesystem UUID") == BOOT_UUID
    assert ext4_cat(copy, "extlinux/extlinux.conf").startswith("DEFAULT bsp-A\n")
    assert "root=PARTUUID=abcd1234-02" in ext4_cat(copy, "extlinux/extlinux.conf")
    assert "root=PARTUUID=abcd1234-03" in ext4_cat(copy, "extlinux/extlinux.conf")
    for reference in re.findall(r"^\s*(?:LINUX|FDT|INITRD)\s+(/\S+)", SELECTOR.read_text(), re.M):
        name = reference.lstrip("/")
        assert ext4_cat(copy, name) == (boot / name).read_text(), name
    assert ext4_cat(copy, "boot/boot-extra.txt") == "extra-boot-asset\n"
    print("PASS p1 boot bytes, A selector, four partition identities and SPL marker preserved")


def check_slot_payloads(mp=False):
    source = SCRATCH / "rootfs-source"
    shutil.rmtree(source, ignore_errors=True)
    (source / "etc").mkdir(parents=True)
    shutil.copytree(SCRATCH / "boot-source/boot", source / "boot", dirs_exist_ok=True)
    (source / "etc/fstab").write_text(
        "PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\n"
        "LABEL=data /mnt/data ext4 defaults,nodev,nosuid 0 2\n")
    (source / "etc/albox-rootfs-layout").write_text("duo\n")
    (source / "etc/albox-slot-size-bytes").write_text("%d\n" % SLOT_BYTES)
    (source / "etc/albox-slot-marker").write_text("slot-A\n")
    if mp:
        a_id = subprocess.check_output(
            [sys.executable, str(MP_ID_HELPER), str(source), "A"], text=True).strip()
        assert re.fullmatch(r"A-[0-9a-f]{64}", a_id), a_id
        (source / "etc/albox-mp-lower-id").write_text(a_id + "\n")
    a_image = SCRATCH / "rootfs-A.img"
    ext4_file(a_image, SLOT_BYTES, "rootfs-A", A_UUID, source)
    a_hash = sha256(a_image)

    deploy = SCRATCH / "deploy"
    shutil.rmtree(deploy, ignore_errors=True)
    deploy.mkdir(parents=True)
    work = SCRATCH / "payload-work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    a_base = "albox-image-graphics-solovox-z8pro-duo-rootfs-A-20261202000000"
    b_base = "albox-image-graphics-solovox-z8pro-duo-rootfs-B-20261202000000"
    a_link = "albox-image-graphics-solovox-z8pro-duo-rootfs-A"
    b_link = "albox-image-graphics-solovox-z8pro-duo-rootfs-B"
    helper("payloads", a_image, deploy, work, a_base, b_base, a_link, b_link,
           A_UUID, B_UUID, "rootfs-A", "rootfs-B", SLOT_BYTES,
           "mp" if mp else "", MP_ID_HELPER if mp else "", bmaptool=True)

    assert sha256(a_image) == a_hash, "A slice was mutated"
    b_image = work / "rootfs-B.img"
    assert ext4_value(b_image, "Filesystem volume name") == "rootfs-B"
    assert ext4_value(b_image, "Filesystem UUID") == B_UUID
    assert "abcd1234-02" not in ext4_cat(b_image, "etc/fstab")
    assert "PARTUUID=abcd1234-03 / ext4" in ext4_cat(b_image, "etc/fstab")
    assert "LABEL=data /mnt/data" in ext4_cat(b_image, "etc/fstab")
    assert "PARTUUID=abcd1234-02 / ext4" in ext4_cat(a_image, "etc/fstab")
    assert ext4_cat(b_image, "etc/albox-slot-marker") == "slot-A\n"
    for name in ("boot/extlinux/extlinux.conf", "boot/boot-extra.txt"):
        assert ext4_cat(a_image, name) == ext4_cat(b_image, name), name

    for slot, base in (("A", a_base), ("B", b_base)):
        packed = deploy / (base + ".rootfs.gz")
        bmap = deploy / (base + ".rootfs.bmap")
        assert packed.exists() and bmap.exists()
        assert bmap_value(bmap, "ImageSize") == SLOT_BYTES
        assert bmap_value(bmap, "BlockSize") == 4096
        assert bmap_value(bmap, "BlocksCount") == SLOT_BYTES // 4096
        assert bmap_value(bmap, "MappedBlocksCount") >= 8
        target = deploy / (base + ".copied")
        subprocess.run(["bmaptool", "-q", "copy", "--bmap", str(bmap), str(packed), str(target)],
                       check=True)
        assert target.stat().st_size == SLOT_BYTES
        assert sha256(target) == sha256(a_image if slot == "A" else b_image), slot
    link = deploy / (a_link + ".rootfs.gz")
    assert link.is_symlink() and link.resolve().name == a_base + ".rootfs.gz"
    assert sha256(deploy / (a_base + ".rootfs.gz")) != sha256(deploy / (b_base + ".rootfs.gz"))
    if mp:
        final_a = ext4_cat(a_image, "etc/albox-mp-lower-id").strip()
        final_b = ext4_cat(b_image, "etc/albox-mp-lower-id").strip()
        assert final_a == a_id and re.fullmatch(r"A-[0-9a-f]{64}", final_a), final_a
        assert re.fullmatch(r"B-[0-9a-f]{64}", final_b), final_b
        assert final_a != final_b
        print("PASS A/B lower IDs: slot-unique B ID after fstab/UUID edits; A payload untouched; non-MP unchanged")
    else:
        assert ext4_cat(b_image, "etc/albox-mp-lower-id") == ""
    print("PASS A/B payloads: 2147483648-byte bmaps, bmaptool copy match, B fstab and boot bytes")


def grow_case(name, layout="duo", missing_p3=False):
    case = SCRATCH / name
    shutil.rmtree(case, ignore_errors=True)
    (case / "sys/block/mmcblk0").mkdir(parents=True)
    sysroot = case / "sys/block"
    partitions = {
        "mmcblk0p1": (START_P1, BOOT_MIB * 2048),
        "mmcblk0p2": (START_P2, SLOT_MIB * 2048),
        "mmcblk0p3": (START_P3, SLOT_MIB * 2048),
        "mmcblk0p4": (START_P4, DATA_MIB * 2048),
    }
    for number, (start, sectors) in partitions.items():
        if number == "mmcblk0p3" and missing_p3:
            continue
        directory = sysroot / "mmcblk0" / number
        directory.mkdir(parents=True)
        (directory / "start").write_text("%d\n" % start)
        (directory / "size").write_text("%d\n" % sectors)
        (directory / "partition").write_text(number[-1] + "\n")
        (sysroot / number).symlink_to("mmcblk0/" + number)
    disk_sectors = START_P4 + DATA_MIB * 2048 + 1024 * 2048
    (sysroot / "mmcblk0/size").write_text("%d\n" % disk_sectors)
    etc = case / "etc"
    etc.mkdir()
    (etc / "albox-rootfs-layout").write_text(layout + "\n")
    (etc / "albox-slot-size-bytes").write_text("%d\n" % SLOT_BYTES)
    (case / "proc").mkdir()
    (case / "mnt").mkdir()
    data_image = case / "data.ext4"
    (case / "proc/mounts").write_text("root / ext4 rw 0 0\n%s %s ext4 rw 0 0\n" %
                                      (data_image, case / "mnt"))
    bin_dir = case / "bin"
    bin_dir.mkdir()
    (case / "calls").mkdir()

    disk = case / "disk.img"
    with disk.open("wb") as target:
        target.truncate(disk_sectors * 512)
        for start, marker in ((START_P1, b"P1-SENTINEL"), (START_P2, b"P2-SENTINEL"),
                              (START_P3, b"P3-SENTINEL"), (START_P4, b"P4-SENTINEL")):
            target.seek(start * 512)
            target.write(marker)
    data = case / "data.ext4"
    ext4_file(data, DATA_MIB * MIB, "data", DATA_UUID, case / "mnt")

    (bin_dir / "busybox").write_text("""#!/bin/sh
applet=$1
shift
case "$applet" in
  blkid) echo '/dev/mmcblk0p4: LABEL="data" UUID="%s"' ;;
  fdisk) exec "%s" "$@" ;;
  mount|umount|mdev|sync) exit 0 ;;
  awk) exec /usr/bin/awk "$@" ;;
  sed) exec /bin/sed "$@" ;;
  head) exec /usr/bin/head "$@" ;;
  dd) exec /bin/dd "$@" ;;
  od) exec /usr/bin/od "$@" ;;
  *) echo "unexpected busybox applet $applet" >&2; exit 1 ;;
esac
""" % (DATA_UUID, bin_dir / "fake-fdisk"))
    (bin_dir / "fake-fdisk").write_text("""#!/bin/sh
if [ "$1" = -l ]; then
  cat "%s/table.txt"
  exit 0
fi
cat > "%s/fdisk-input"
new_end=$(cat "%s/new-end")
awk -v start=%d -v end="$new_end" '$1 == "/dev/mmcblk0p4" { $4=start; $5=end; $6=end-start+1; $7=int($6/2048) } {print}' \\
  "%s/table.txt" > "%s/table.next" && mv "%s/table.next" "%s/table.txt"
exit 0
""" % ((case / "state"), (case / "calls"), (case / "state"), START_P4,
       (case / "state"), (case / "state"), (case / "state"), (case / "state")))
    (case / "state").mkdir()
    (case / "state/new-end").write_text("%d\n" % (disk_sectors - 1))
    (bin_dir / "reboot").write_text("#!/bin/sh\necho REBOOT-REQUESTED\nexit 0\n")
    (bin_dir / "umount").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "resize2fs").write_text("#!/bin/sh\necho RESIZE-CALLED >&2\nexit 0\n")
    (bin_dir / "mdev").write_text("#!/bin/sh\nexit 0\n")
    for executable in bin_dir.iterdir():
        executable.chmod(0o755)
    update_table(case / "state/table.txt", START_P4, START_P4 + DATA_MIB * 2048 - 1, disk)

    replacements = {
        "/sys/class/block": str(sysroot),
        "/dev/$disk": str(disk),
        'busybox dd if="$dev"': 'busybox dd if="%s"' % data,
        'mount_data "$dev"': 'mount_data "%s"' % data,
        '[ "$data_src" != "$dev" ]': '[ "$data_src" != "%s" ]' % data,
        "/proc/mounts": str(case / "proc/mounts"),
        "/mnt/data": str(case / "mnt"),
        "/etc/albox-rootfs-layout": str(etc / "albox-rootfs-layout"),
        "/etc/albox-slot-size-bytes": str(etc / "albox-slot-size-bytes"),
        "PATH=/sbin:/bin:/usr/sbin:/usr/bin": "PATH=%s:/bin:/usr/bin" % bin_dir,
        "reboot -f": "echo REBOOT-REQUESTED; exit 0",
        'if { exec 3>/dev/watchdog; } 2>/dev/null; then wd=1; else log "no /dev/watchdog; rebooting without backstop"; fi': "wd=",
        "mdev -s": ":",
        "while :; do sleep 60; done": "echo PARKED",
    }
    script = GROW.read_text()
    for original, replacement in replacements.items():
        assert original in script, original
        script = script.replace(original, replacement)
    runner = case / "grow-data.sh"
    runner.write_text(script)
    return case, disk, data


def update_table(path, start, end, disk):
    lines = []
    for number, (status, boot, part_start, part_end) in enumerate((
        (START_P1, "*", START_P1, START_P2 - 1),
        (START_P2, "", START_P2, START_P3 - 1),
        (START_P3, "", START_P3, START_P4 - 1),
        (START_P4, "", start, end),
    ), 1):
        lines.append("/dev/mmcblk0p%d %s 0 0 %d %d %d %s 83 Linux" %
                     (number, boot, part_start, part_end, part_end - part_start + 1,
                      (part_end - part_start + 1) // 2048))
    path.write_text("Device Boot Skip Start End Sectors Size Id Type\n" + "\n".join(lines) + "\n")


def run_grow(case):
    return subprocess.run(["/bin/sh", str(case / "grow-data.sh")], text=True,
                          capture_output=True, timeout=20)


def check_grow_data():
    case, disk, data = grow_case("grow-duo")
    result = run_grow(case)
    assert result.returncode == 0, (result.stdout, result.stderr, (case / "calls").iterdir())
    commands = (case / "calls/fdisk-input").read_text()
    assert commands.startswith("d\n4\nn\np\n4\n%d\n" % START_P4), commands
    assert "REBOOT-REQUESTED" in result.stdout, (result.stdout, result.stderr)
    disk_sectors = int((case / "sys/block/mmcblk0/size").read_text())
    (case / "sys/block/mmcblk0/mmcblk0p4/size").write_text("%d\n" % (disk_sectors - START_P4))
    second = run_grow(case)
    assert second.returncode == 0 and "RESIZE-CALLED" in second.stderr, (second.stdout, second.stderr)
    with disk.open("rb") as source:
        for start, marker in ((START_P1, b"P1-SENTINEL"), (START_P2, b"P2-SENTINEL"),
                              (START_P3, b"P3-SENTINEL"), (START_P4, b"P4-SENTINEL")):
            source.seek(start * 512)
            assert source.read(len(marker)) == marker, start

    wrong = grow_case("grow-wrong-layout", layout="single")[0]
    result = run_grow(wrong)
    assert result.returncode != 0 and "single layout data must be p2" in result.stderr, result.stderr
    assert not (wrong / "calls/fdisk-input").exists()
    missing = grow_case("grow-missing-p3", missing_p3=True)[0]
    result = run_grow(missing)
    assert result.returncode != 0 and "mmcblk0p3" in result.stderr, result.stderr
    assert not (missing / "calls/fdisk-input").exists()
    print("PASS grow-data grows p4 only; wrong layout and missing p3 fail before fdisk")


def check_mp_fstab():
    recipe = MP_RECIPE.read_text()
    expression = re.search(r"\n\tawk '(.*?)' \"\$fstab\" > \"\$fstab.mp\"", recipe, re.S).group(1)
    assert 'IMAGE_PREPROCESS_COMMAND:append = " albox_mp_write_lower_id;"' in recipe
    assert "reproducible_final_image_task" in (ROOT / "poky/meta/classes-recipe/image.bbclass").read_text()
    cases = {
        "single": "LABEL=rootfs / ext4 noatime,errors=remount-ro 0 1\nLABEL=data /mnt/data ext4 defaults,nodev,nosuid 0 2\n",
        "duo-A": "PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\nLABEL=data /mnt/data ext4 defaults,nodev,nosuid 0 2\n",
        "duo-B": "PARTUUID=abcd1234-03 / ext4 noatime,errors=remount-ro 0 1\nLABEL=data /mnt/data ext4 defaults,nodev,nosuid 0 2\n",
    }
    for name, source in cases.items():
        result = subprocess.run(["awk", expression], input=source, text=True,
                                 capture_output=True, check=True).stdout
        root_line, data_line = result.splitlines()[:2]
        assert root_line.endswith(" / ext4 noauto,ro 0 0"), (name, root_line)
        assert data_line.endswith(" /mnt/data ext4 defaults,noauto,nodev,nosuid 0 2"), (name, data_line)
    print("PASS MP fstab keeps slot source, sets noauto,ro and derives the lower ID after mtimes")


def check_lower_id_hash():
    tree = SCRATCH / "lower-id-tree"
    shutil.rmtree(tree, ignore_errors=True)
    (tree / "etc").mkdir(parents=True)
    (tree / "bin").mkdir()
    (tree / "etc/albox-release").write_text("release-1\n")
    (tree / "bin/app").write_text("first\n")
    outside = SCRATCH / "outside-target"
    outside.write_text("outside-1\n")
    (tree / "bin/link").symlink_to(outside)

    def derive(slot="A"):
        return subprocess.check_output([sys.executable, str(MP_ID_HELPER), str(tree), slot], text=True).strip()

    first = derive()
    assert re.fullmatch(r"A-[0-9a-f]{64}", first), first
    (tree / "etc/albox-mp-lower-id").write_text(MP_ID_PREFIX + "\n")
    for path in tree.rglob("*"):
        path.touch(exist_ok=True)
    assert derive() == first, "mtimes or the ID file changed the digest"
    (tree / "bin/app").write_text("second\n")
    second = derive()
    assert second != first and (tree / "etc/albox-release").read_text() == "release-1\n"
    outside.write_text("outside-2\n")
    assert derive() == second, "the hash followed a symlink"
    bad = subprocess.run([sys.executable, str(MP_ID_HELPER), str(tree), "bad slot"],
                         text=True, capture_output=True)
    assert bad.returncode != 0 and "invalid slot" in bad.stderr, bad
    print("PASS lower ID: changed content changes ID with a fixed release token; no symlink traversal or mtime input")


def check_mp_fixture_rejection():
    source = SCRATCH / "rootfs-A.img"
    a_image = SCRATCH / "rootfs-A-no-id.img"
    shutil.copyfile(source, a_image)
    container("debugfs -w -R 'rm /etc/albox-mp-lower-id' %s >/dev/null 2>&1 || true" % a_image)
    assert ext4_cat(a_image, "etc/albox-mp-lower-id") == ""
    deploy = SCRATCH / "deploy"
    work = SCRATCH / "payload-reject"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    args = [str(HELPER), "payloads", str(a_image), str(deploy), str(work),
            "reject-A", "reject-B", "reject-A", "reject-B", A_UUID, B_UUID,
            "rootfs-A", "rootfs-B", str(SLOT_BYTES), "mp", str(MP_ID_HELPER)]
    quoted = " ".join("'" + str(arg).replace("'", "'\\''") + "'" for arg in args)
    result = subprocess.run([str(DOCKER), "sh", "-c", "sh " + quoted],
                            text=True, capture_output=True)
    assert result.returncode != 0 and "no valid A-<digest> lower ID" in result.stderr, result
    container("printf 'bad\\n' > %s/id-bad; printf 'rm /etc/albox-mp-lower-id\\nwrite %s/id-bad /etc/albox-mp-lower-id\\n' > %s/debugfs-bad; debugfs -w -f %s/debugfs-bad %s >/dev/null 2>&1" %
              (work, work, work, work, a_image))
    result = subprocess.run([str(DOCKER), "sh", "-c", "sh " + quoted],
                            text=True, capture_output=True)
    assert result.returncode != 0 and "no valid A-<digest> lower ID" in result.stderr, result
    print("PASS MP finalizer rejects a missing or malformed A lower ID before publishing")


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    check_geometry()
    check_boot_partition()
    check_slot_payloads()
    check_slot_payloads(mp=True)
    check_mp_fixture_rejection()
    check_grow_data()
    check_mp_fstab()
    check_lower_id_hash()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print("FAIL: %s" % error, file=sys.stderr)
        sys.exit(1)
