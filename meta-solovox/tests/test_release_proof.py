#!/usr/bin/env python3
"""Proof over the duo and single deploy artifacts from the same main checkout.

The script never writes a card. It copies each WIC to a disposable probe file
with bmaptool, checks partition identities and boot files with host container
tools, and runs grow-data against WIC-derived loop-sized disks for 8/16 GB
cards.
"""

import argparse
import hashlib
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[2]
GROW = ROOT / "meta-solovox/recipes-core/grow-data/files/grow-data"
IMAGE = "solovox-yocto-host:scarthgap"
PROOF_MOUNTS = []
MIB = 1024 * 1024
SLOT_BYTES = 2147483648
SINGLE_WIC_BYTES = 2305 * MIB
DUO_WIC_BYTES = 4865 * MIB
DISK_ID = "abcd1234"
UUIDS = {
    "boot": "b0070000-0000-4000-8000-000000000001",
    "A": "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90",
    "B": "b0000000-0000-4000-8000-000000000002",
    "data": "d0000000-0000-4000-8000-000000000004",
}
GRAPHICS_PACKAGES = ("libgbm1", "libegl-mesa", "libgles2-mesa", "mesa-megadriver", "ttf-dejavu-sans")
KERNEL = "boot/vmlinuz-6.18.53-ophub"
DTB = "boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb"


def command(argv, capture=True):
    result = subprocess.run([str(arg) for arg in argv], capture_output=capture, text=capture)
    if result.returncode != 0:
        raise RuntimeError("command failed: %s\n%s" % (
            " ".join(str(arg) for arg in argv),
            (result.stderr or result.stdout or "") if capture else "",
        ))
    return result.stdout.strip() if capture else ""


def container_raw(script):
    argv = ["docker", "run", "--rm"]
    for path in PROOF_MOUNTS:
        argv += ["-v", "%s:%s" % (path, path)]
    argv += ["-v", "%s:%s" % (ROOT, ROOT), "-w", str(ROOT), IMAGE, "sh", "-c", script]
    return subprocess.run(argv, capture_output=True, check=True).stdout


def container(script):
    return container_raw(script).decode(errors="replace").strip()


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def one(directory, pattern):
    matches = sorted(path for path in directory.iterdir()
                     if path.is_file() and re.fullmatch(pattern, path.name))
    if len(matches) != 1:
        raise RuntimeError("expected one %s in %s, found %s" % (pattern, directory, matches))
    return matches[0]


def stamped(directory, layout):
    wic = one(directory, r"albox-image-simple-graphics-solovox-z8pro-%s\.rootfs-\d{14}\.wic" % layout)
    stamp = re.search(r"-(\d{14})\.wic$", wic.name).group(1)
    base = wic.name[:-4]
    artifacts = {
        "wic": wic,
        "wic.gz": directory / (base + ".wic.gz"),
        "wic.bmap": directory / (base + ".wic.bmap"),
        "manifest": directory / (base + ".manifest"),
        "stamp": stamp,
        "base": base,
    }
    for name in ("wic.gz", "wic.bmap", "manifest"):
        if not artifacts[name].is_file():
            raise RuntimeError("missing %s" % artifacts[name])
    if layout == "single":
        for name in ("rootfs.gz", "rootfs.bmap"):
            path = one(directory, r"albox-image-simple-graphics-solovox-z8pro-single\.rootfs-%s\.%s" % (stamp, name.replace(".", r"\.")))
            artifacts[name] = path
        artifacts["initramfs"] = one(directory, r"albox-flash-initramfs-solovox-z8pro-\d{14}\.cpio\.gz")
    else:
        for slot in ("A", "B"):
            for name in ("rootfs.gz", "rootfs.bmap"):
                pattern = r"albox-image-simple-graphics-solovox-z8pro-duo-rootfs-%s-%s\.%s" % (
                    slot, stamp, name.replace(".", r"\."))
                artifacts["%s.%s" % (slot, name)] = one(directory, pattern)
        artifacts["A.rootfs"] = directory / (base + ".rootfs")
    return artifacts


def mbr(path):
    with open(path, "rb") as source:
        source.seek(440)
        disk_id = "%08x" % struct.unpack("<I", source.read(4))[0]
        source.seek(446)
        entries = []
        for _ in range(4):
            raw = source.read(16)
            start, sectors = struct.unpack_from("<II", raw, 8)
            entries.append((raw[0], raw[4], start, sectors))
        source.seek(8192)
        spl = source.read(16)
        size = source.seek(0, 2)
    if any(spl):
        pass
    else:
        raise RuntimeError("SPL at 8 KiB is empty")
    return disk_id, entries, size, spl


def ext4_info(wic, entry):
    start, sectors = entry[2], entry[3]
    output = container("blkid -p -o export --offset %d --size %d %s" % (
        start * 512, sectors * 512, wic))
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def carve(wic, entry, out):
    start, sectors = entry[2], entry[3]
    if start % 2048 or sectors % 2048:
        raise RuntimeError("partition is not MiB aligned: %r" % (entry,))
    container("dd if=%s of=%s bs=1M skip=%d count=%d conv=sparse status=none" % (
        wic, out, start // 2048, sectors // 2048))
    if out.stat().st_size != sectors * 512:
        raise RuntimeError("short carved partition: %s" % out)
    return out


def ext4_cat(image, name):
    return container_raw("debugfs -R 'cat /%s' %s 2>/dev/null" % (name, image))


def ext4_tree(image):
    return container("debugfs -R 'ls -l /' %s 2>/dev/null" % image)


def bmap_info(path):
    root = ET.parse(path).getroot()
    values = {tag: root.findtext(tag).strip() for tag in (
        "ImageSize", "BlockSize", "BlocksCount", "MappedBlocksCount")}
    ranges = []
    for node in root.find("BlockMap"):
        text = node.text.strip()
        if "-" in text:
            first, last = (int(value) for value in text.split("-"))
        else:
            first = last = int(text)
        ranges.append((first, last))
    return values, ranges


def mapped_bytes(bmap):
    values, _ = bmap_info(bmap)
    return int(values["BlockSize"]) * int(values["MappedBlocksCount"])


def verify_bmap(artifacts, layout, scratch, baseline=None):
    for source in (artifacts["wic"], artifacts["wic.gz"]):
        probe = scratch / ("%s-%s-probe.img" % (layout, source.name))
        probe.unlink(missing_ok=True)
        command(["bmaptool", "-q", "copy", "--bmap", artifacts["wic.bmap"], source, probe])
        if probe.stat().st_size != artifacts["wic"].stat().st_size:
            raise RuntimeError("bmap probe size mismatch: %s" % probe)
        command(["cmp", "-s", artifacts["wic"], probe])
        probe.unlink()
    values, ranges = bmap_info(artifacts["wic.bmap"])
    if int(values["ImageSize"]) != artifacts["wic"].stat().st_size:
        raise RuntimeError("wic.bmap ImageSize mismatch: %s" % values)
    print("PASS bmap %s: gz/uncompressed cmp OK, ImageSize=%s, ranges=%d, XML=%d bytes" % (
        layout, values["ImageSize"], len(ranges), artifacts["wic.bmap"].stat().st_size))
    if baseline is not None:
        old_bytes = mapped_bytes(baseline)
        new_bytes = mapped_bytes(artifacts["wic.bmap"])
        delta = new_bytes - old_bytes
        print("WIC bmap mapped bytes: baseline=%d new=%d delta=%d" % (old_bytes, new_bytes, delta))
        if delta >= 128 * MIB:
            raise RuntimeError("duo bmap mapped bytes grew by %d (baseline=%d new=%d)" % (
                delta, old_bytes, new_bytes))


def verify_geometry(artifacts, layout, scratch):
    disk_id, entries, size, spl = mbr(artifacts["wic"])
    if layout == "single":
        expected = [(128, 131, 2048, 4194304), (0, 131, 4196352, 524288)]
        want_size = SINGLE_WIC_BYTES
    else:
        expected = [(128, 131, 2048, 1048576), (0, 131, 1050624, 4194304),
                    (0, 131, 5244928, 4194304), (0, 131, 9439232, 524288)]
        want_size = DUO_WIC_BYTES
    if disk_id != DISK_ID or entries[:len(expected)] != expected or size != want_size:
        raise RuntimeError("%s MBR mismatch: disk=%s entries=%r size=%d" % (
            layout, disk_id, entries, size))
    info = ext4_info(artifacts["wic"], entries[0])
    if info.get("TYPE") != "ext4":
        raise RuntimeError("%s first partition is not ext4: %s" % (layout, info))
    if layout == "single" and info.get("UUID", "").upper() != UUIDS["A"].upper():
        raise RuntimeError("single rootfs UUID mismatch: %s" % info)
    if layout == "duo" and (info.get("LABEL") != "boot" or
                            info.get("UUID", "").upper() != UUIDS["boot"].upper()):
        raise RuntimeError("duo boot identity mismatch: %s" % info)
    print("PASS geometry %s: MBR=%s, %d partitions, WIC=%d bytes, SPL=%s" % (
        layout, disk_id, len(expected), size, spl.hex()))
    return entries[:len(expected)]


def verify_filesystem(image, layout, stamp, slot, scratch):
    if ext4_cat(image, "etc/albox-rootfs-layout").decode().strip() != layout:
        raise RuntimeError("%s layout stamp mismatch" % slot)
    if ext4_cat(image, "etc/albox-slot-size-bytes").decode().strip() != str(SLOT_BYTES):
        raise RuntimeError("%s slot size stamp mismatch" % slot)
    if ext4_cat(image, "etc/albox-build").decode().strip() != stamp:
        raise RuntimeError("%s build stamp mismatch" % slot)
    for name in (KERNEL, DTB):
        if not ext4_cat(image, name):
            raise RuntimeError("%s missing %s" % (slot, name))
    fstab = ext4_cat(image, "etc/fstab").decode()
    if " / ext4 " not in fstab:
        raise RuntimeError("%s fstab has no root entry: %s" % (slot, fstab))
    if layout == "single":
        if "abcd1234-02" in fstab or "abcd1234-03" in fstab:
            raise RuntimeError("single fstab uses duo slot: %s" % fstab)
    else:
        wanted = "abcd1234-02" if slot == "A" else "abcd1234-03"
        wrong = "abcd1234-03" if slot == "A" else "abcd1234-02"
        if wanted not in fstab.splitlines()[0] or wrong in fstab:
            raise RuntimeError("%s fstab mismatch: %s" % (slot, fstab))
    print("PASS rootfs %s: layout=%s, slot-bytes=%d, build=%s, root=%s" % (
        slot, layout, SLOT_BYTES, stamp, fstab.splitlines()[0]))


def verify_single(artifacts, entries, scratch):
    rootfs = carve(artifacts["wic"], entries[0], scratch / "single-p1.rootfs")
    verify_filesystem(rootfs, "single", artifacts["stamp"], "single", scratch)
    values, _ = bmap_info(artifacts["rootfs.bmap"])
    if int(values["ImageSize"]) != SLOT_BYTES or int(values["BlocksCount"]) != SLOT_BYTES // 4096:
        raise RuntimeError("single rootfs.bmap geometry mismatch: %s" % values)
    print("PASS single payload: rootfs.gz=%d bytes, bmap XML=%d bytes, initramfs=%d bytes" % (
        artifacts["rootfs.gz"].stat().st_size, artifacts["rootfs.bmap"].stat().st_size,
        artifacts["initramfs"].stat().st_size))


def verify_duo(artifacts, entries, scratch):
    boot = carve(artifacts["wic"], entries[0], scratch / "duo-p1.boot")
    conf = ext4_cat(boot, "extlinux/extlinux.conf").decode()
    if not conf.startswith("DEFAULT bsp-A\n"):
        raise RuntimeError("duo boot selector is not A: %s" % conf.splitlines()[0])
    if "root=PARTUUID=abcd1234-02" not in conf or "root=PARTUUID=abcd1234-03" not in conf:
        raise RuntimeError("duo extlinux lacks a slot root entry")
    for reference in re.findall(r"^\s*(?:LINUX|FDT|INITRD)\s+(/\S+)", conf, re.M):
        if not ext4_cat(boot, reference.lstrip("/")):
            raise RuntimeError("duo boot file missing from p1: %s" % reference)
    if not ext4_cat(boot, DTB) or not ext4_cat(boot, KERNEL):
        raise RuntimeError("duo staged boot assets missing from p1")
    a = carve(artifacts["wic"], entries[1], scratch / "duo-p2.A")
    verify_filesystem(a, "duo", artifacts["stamp"], "A", scratch)
    b = carve(artifacts["wic"], entries[2], scratch / "duo-p3.B")
    tree = ext4_tree(b)
    if "etc" in tree or "boot" in tree:
        raise RuntimeError("duo p3 is not an empty B slot")
    b_info = ext4_info(artifacts["wic"], entries[2])
    if b_info.get("LABEL") != "rootfs-B" or b_info.get("UUID", "").upper() != UUIDS["B"].upper():
        raise RuntimeError("duo p3 identity mismatch: %s" % b_info)
    data = ext4_info(artifacts["wic"], entries[3])
    if data.get("LABEL") != "data" or data.get("UUID", "").upper() != UUIDS["data"].upper():
        raise RuntimeError("duo p4 identity mismatch: %s" % data)
    plain = scratch / ("duo-B-%s.rootfs" % artifacts["stamp"])
    command(["bmaptool", "-q", "copy", "--bmap", artifacts["B.rootfs.bmap"],
             artifacts["B.rootfs.gz"], plain])
    verify_filesystem(plain, "duo", artifacts["stamp"], "B", scratch)
    for slot in ("A", "B"):
        values, ranges = bmap_info(artifacts["%s.rootfs.bmap" % slot])
        if int(values["ImageSize"]) != SLOT_BYTES or int(values["BlocksCount"]) != SLOT_BYTES // 4096:
            raise RuntimeError("duo slot %s bmap geometry mismatch: %s" % (slot, values))
        if not ranges:
            raise RuntimeError("duo slot %s bmap has no ranges" % slot)
    if sha256(artifacts["A.rootfs.gz"]) == sha256(artifacts["B.rootfs.gz"]):
        raise RuntimeError("duo A and B payloads are identical")
    print("PASS duo boot/A/B/data: DEFAULT bsp-A, boot=boot, B=%s, p4=%s, A/B payloads distinct" % (
        b_info.get("LABEL"), data.get("LABEL")))


def verify_manifests(artifacts, layout, scratch):
    packages = {line.split()[0] for line in artifacts["manifest"].read_text().splitlines() if line.strip()}
    wanted_updater = "albox-upgrade" if layout == "duo" else "albox-flash"
    forbidden_updater = "albox-flash" if layout == "duo" else "albox-upgrade"
    if wanted_updater not in packages or forbidden_updater in packages:
        raise RuntimeError("%s updater exclusivity failed: %s" % (layout, sorted(packages)))
    missing = [name for name in GRAPHICS_PACKAGES if name not in packages]
    if missing:
        raise RuntimeError("%s graphics manifest missing %s" % (layout, missing))
    print("PASS manifest %s: %s only, %d graphics packages, %d total packages" % (
        layout, wanted_updater, len(GRAPHICS_PACKAGES), len(packages)))


def write_geometry(path, entries, disk_sectors):
    with open(path, "wb") as target:
        target.truncate(disk_sectors * 512)
        target.seek(440)
        target.write(struct.pack("<I", 0xABCD1234))
        for number, entry in enumerate(entries):
            target.seek(446 + 16 * number)
            status, ptype, start, sectors = entry
            target.write(bytes((status, 0xFE, 0xFF, 0xFF, ptype, 0xFE, 0xFF, 0xFF)))
            target.write(struct.pack("<II", start, sectors))
        target.seek(510)
        target.write(b"\x55\xaa")


def write_table(path, entries):
    lines = ["Device Boot Skip Start End Sectors Size Id Type"]
    for number, (status, _ptype, start, sectors) in enumerate(entries, 1):
        end = start + sectors - 1
        count = end - start + 1
        lines.append("/dev/mmcblk0p%d %s 0 0 %d %d %d %d 83 Linux" % (
            number, "*" if status == 128 else "", start, end, count, count // 2048))
    path.write_text("\n".join(lines) + "\n")


def grow_data_case(layout, artifacts, entries, card_bytes, scratch):
    case = scratch / ("grow-%s-%d" % (layout, card_bytes))
    shutil.rmtree(case, ignore_errors=True)
    case.mkdir(parents=True)
    disk = case / "disk.img"
    disk_sectors = card_bytes // 512
    write_geometry(disk, entries, disk_sectors)
    data_entry = entries[-1]
    data_start = data_entry[2]
    with open(disk, "r+b") as target:
        target.seek(data_start * 512 + 4096)
        target.write(b"RELEASE-PROOF-DATA")
    data_image = case / "data.ext4"
    with open(artifacts["wic"], "rb") as source, open(data_image, "wb") as target:
        source.seek(data_start * 512)
        shutil.copyfileobj(source, target, MIB)
    with open(data_image, "r+b") as target:
        target.seek(4096)
        target.write(b"RELEASE-PROOF-DATA")

    sysblock = case / "sys/block"
    diskdir = sysblock / "mmcblk0"
    diskdir.mkdir(parents=True)
    (diskdir / "size").write_text("%d\n" % disk_sectors)
    for number, entry in enumerate(entries, 1):
        part = "mmcblk0p%d" % number
        directory = diskdir / part
        directory.mkdir(parents=True)
        (directory / "start").write_text("%d\n" % entry[2])
        (directory / "size").write_text("%d\n" % entry[3])
        (directory / "partition").write_text("%d\n" % number)
        (sysblock / part).symlink_to("mmcblk0/" + part)
    etc = case / "etc"
    etc.mkdir()
    (etc / "albox-rootfs-layout").write_text(layout + "\n")
    (etc / "albox-slot-size-bytes").write_text("%d\n" % SLOT_BYTES)
    (case / "proc").mkdir()
    (case / "mnt").mkdir()
    (case / "proc/mounts").write_text("root / ext4 rw 0 0\n%s %s ext4 rw 0 0\n" % (
        data_image, case / "mnt"))
    state = case / "state"
    state.mkdir()
    (state / "new-end").write_text("%d\n" % (disk_sectors - 1))
    write_table(state / "table.txt", entries)
    calls = case / "calls"
    calls.mkdir()

    bindir = case / "bin"
    bindir.mkdir()
    (bindir / "busybox").write_text("""#!/bin/sh
applet=$1
shift
case "$applet" in
  blkid) echo '/dev/mmcblk0p%d: LABEL="data" UUID="%s"' ;;
  fdisk) exec "%s" "$@" ;;
  mount|umount|mdev|sync) exit 0 ;;
  awk) exec /usr/bin/awk "$@" ;;
  sed) exec /bin/sed "$@" ;;
  head) exec /usr/bin/head "$@" ;;
  dd) exec /bin/dd "$@" ;;
  od) exec /usr/bin/od "$@" ;;
  *) echo "unexpected busybox applet $applet" >&2; exit 1 ;;
esac
""" % (len(entries), UUIDS["data"].upper(), bindir / "fake-fdisk"))
    (bindir / "fake-fdisk").write_text("""#!/bin/sh
if [ "$1" = -l ]; then
  cat "%s/table.txt"
  exit 0
fi
cat > "%s/fdisk-input"
new_end=$(cat "%s/new-end")
awk -v start=%d -v end="$new_end" '$1 == "/dev/mmcblk0p%d" { $4=start; $5=end; $6=end-start+1; $7=int($6/2048) } {print}' \\
  "%s/table.txt" > "%s/table.next" && mv "%s/table.next" "%s/table.txt"
exit 0
""" % ((state), (calls), (state), data_start, len(entries),
       (state), (state), (state), (state)))
    for name, body in {
        "reboot": "#!/bin/sh\necho REBOOT-REQUESTED\nexit 0\n",
        "umount": "#!/bin/sh\nexit 0\n",
        "resize2fs": "#!/bin/sh\necho RESIZE-CALLED >&2\nexit 0\n",
        "mdev": "#!/bin/sh\nexit 0\n",
    }.items():
        (bindir / name).write_text(body)
    for path in bindir.iterdir():
        path.chmod(0o755)

    replacements = {
        "/sys/class/block": str(sysblock),
        "/dev/$disk": str(disk),
        'busybox dd if="$dev"': 'busybox dd if="%s"' % data_image,
        'mount_data "$dev"': 'mount_data "%s"' % data_image,
        '[ "$data_src" != "$dev" ]': '[ "$data_src" != "%s" ]' % data_image,
        "/proc/mounts": str(case / "proc/mounts"),
        '-v mountpoint="$DATA_MOUNT"': '-v mountpoint="%s"' % (case / "mnt"),
        "/mnt/data": str(case / "mnt"),
        "/etc/albox-rootfs-layout": str(etc / "albox-rootfs-layout"),
        "/etc/albox-slot-size-bytes": str(etc / "albox-slot-size-bytes"),
        "PATH=/sbin:/bin:/usr/sbin:/usr/bin": "PATH=%s:/bin:/usr/bin" % bindir,
        "reboot -f": "echo REBOOT-REQUESTED; exit 0",
        'if { exec 3>/dev/watchdog; } 2>/dev/null; then wd=1; else log "no /dev/watchdog; rebooting without backstop"; fi': "wd=",
        "mdev -s": ":",
        "while :; do sleep 60; done": "echo PARKED",
    }
    script = GROW.read_text()
    for original, replacement in replacements.items():
        if original not in script:
            raise RuntimeError("grow-data replacement not found: %s" % original)
        script = script.replace(original, replacement)
    runner = case / "grow-data.sh"
    runner.write_text(script)
    return case, disk, data_image, data_start


def verify_growth(layout, artifacts, entries, scratch):
    results = []
    for card_bytes in (8_000_000_000, 16_000_000_000):
        case, disk, data_image, data_start = grow_data_case(
            layout, artifacts, entries, card_bytes, scratch)
        first = subprocess.run(["/bin/sh", str(case / "grow-data.sh")],
                               text=True, capture_output=True, timeout=60)
        if first.returncode != 0 or "REBOOT-REQUESTED" not in first.stdout:
            raise RuntimeError("grow-data %s %d failed: %s" % (
                layout, card_bytes, first.stdout + first.stderr))
        (case / ("sys/block/mmcblk0/mmcblk0p%d/size" % len(entries))).write_text(
            "%d\n" % (card_bytes // 512 - data_start))
        second = subprocess.run(["/bin/sh", str(case / "grow-data.sh")],
                                text=True, capture_output=True, timeout=60)
        if second.returncode != 0 or "RESIZE-CALLED" not in second.stderr:
            raise RuntimeError("grow-data %s %d resize failed: %s" % (
                layout, card_bytes, second.stdout + second.stderr))
        with open(disk, "rb") as source:
            source.seek(data_start * 512 + 4096)
            if source.read(len(b"RELEASE-PROOF-DATA")) != b"RELEASE-PROOF-DATA":
                raise RuntimeError("grow-data %s %d lost card data" % (layout, card_bytes))
        remaining = card_bytes - data_start * 512 - 512
        results.append((card_bytes, remaining))
        print("PASS grow-data %s nominal-%dGB: data start=%d bytes, remaining=%d bytes, marker preserved" % (
            layout, card_bytes // 1_000_000_000, data_start * 512, remaining))
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--duo-dir", required=True)
    parser.add_argument("--single-dir", required=True)
    parser.add_argument("--scratch", default=str(ROOT / "tmp/release-proof"))
    parser.add_argument("--baseline-bmap", help="128 MiB-p1 duo wic.bmap for the sparse-size comparison")
    args = parser.parse_args()
    baseline = pathlib.Path(args.baseline_bmap).resolve() if args.baseline_bmap else None
    if baseline is not None and not baseline.is_file():
        raise RuntimeError("missing baseline bmap: %s" % baseline)
    duo_dir = pathlib.Path(args.duo_dir).resolve()
    single_dir = pathlib.Path(args.single_dir).resolve()
    scratch = pathlib.Path(args.scratch).resolve()
    PROOF_MOUNTS.extend((duo_dir, single_dir, scratch))
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)

    layouts = {}
    for layout, directory in (("duo", duo_dir), ("single", single_dir)):
        artifacts = stamped(directory, layout)
        layouts[layout] = artifacts
        print("ARTIFACT %s: stamp=%s wic=%d wic.gz=%d wic.bmap=%d" % (
            layout, artifacts["stamp"], artifacts["wic"].stat().st_size,
            artifacts["wic.gz"].stat().st_size, artifacts["wic.bmap"].stat().st_size))
        verify_bmap(artifacts, layout, scratch, baseline if layout == "duo" else None)
        entries = verify_geometry(artifacts, layout, scratch)
        verify_manifests(artifacts, layout, scratch)
        layouts[layout]["entries"] = entries
    verify_single(layouts["single"], layouts["single"]["entries"], scratch)
    verify_duo(layouts["duo"], layouts["duo"]["entries"], scratch)

    growth = {}
    for layout in ("single", "duo"):
        artifacts = layouts[layout]
        growth[layout] = verify_growth(layout, artifacts, artifacts["entries"], scratch)

    if layouts["duo"]["stamp"] == layouts["single"]["stamp"]:
        raise RuntimeError("duo and single builds have the same stamp")
    print("PASS release proof: duo stamp=%s single stamp=%s; distinct stamped WIC/wic.gz/bmap and slot payloads; "
          "one updater per manifest; MBR/UUID/boot checks; all bmap copies byte-identical" % (
              layouts["duo"]["stamp"], layouts["single"]["stamp"]))
    for layout in ("single", "duo"):
        artifacts = layouts[layout]
        print("SIZE %s: wic=%d wic.gz=%d wic.bmap-xml=%d %s" % (
            layout, artifacts["wic"].stat().st_size, artifacts["wic.gz"].stat().st_size,
            artifacts["wic.bmap"].stat().st_size,
            "rootfs.gz=%d rootfs.bmap-xml=%d" % (
                artifacts["rootfs.gz"].stat().st_size, artifacts["rootfs.bmap"].stat().st_size)
            if layout == "single" else
            "A.rootfs.gz=%d A.bmap-xml=%d B.rootfs.gz=%d B.bmap-xml=%d" % (
                artifacts["A.rootfs.gz"].stat().st_size, artifacts["A.rootfs.bmap"].stat().st_size,
                artifacts["B.rootfs.gz"].stat().st_size, artifacts["B.rootfs.bmap"].stat().st_size)))
        print("SHA256 %s: %s" % (layout, sha256(artifacts["wic"])))
        for card_bytes, remaining in growth[layout]:
            print("DATA %s %dGB: %d bytes" % (
                layout, card_bytes // 1_000_000_000, remaining))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print("FAIL release proof: %s" % error, file=sys.stderr)
        sys.exit(1)
