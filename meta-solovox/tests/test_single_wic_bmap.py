#!/usr/bin/env python3
"""Synthetic bmap proof for the single 2 GiB p1 and its matching full WIC."""

import gzip
import hashlib
import pathlib
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRATCH = ROOT / "tmp/single-bmap-proof"
MIB = 1024 * 1024
P1_SIZE = 2147483648
P1_START = MIB
P2_START = 2049 * MIB
WIC_SIZE = 2416967680
BLOCK = 4096

IMAGE_APPEND = ROOT / "meta-solovox/recipes-core/images/albox-image-%.bbappend"
FLASH_RECIPE = ROOT / "meta-solovox/recipes-core/flash-mode/albox-flash_1.0.bb"
FLASH = ROOT / "meta-solovox/recipes-core/flash-mode/files/albox-flash"
INIT = ROOT / "meta-solovox/recipes-core/flash-mode/files/init"
SINGLE_WKS = ROOT / "meta-solovox/wic/solovox-z8pro-single.wks.in"


def sparse_with_markers(path, size, markers):
    with path.open("wb") as target:
        target.truncate(size)
        for offset, payload in markers:
            target.seek(offset)
            target.write(payload)
    return path


def bmap_value(path, name):
    root = ET.parse(path).getroot()
    value = root.findtext(name)
    if value is None:
        raise AssertionError("missing %s in %s" % (name, path))
    return int(value.strip())


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gzip_file(source, target):
    with source.open("rb") as plain, gzip.open(target, "wb") as packed:
        shutil.copyfileobj(plain, packed, 1 << 20)


def create_bmap(image, bmap):
    subprocess.run(["bmaptool", "create", "-o", str(bmap), str(image)], check=True)


def copy_with_bmap(image, bmap, target):
    subprocess.run(
        ["bmaptool", "-q", "copy", "--bmap", str(bmap), str(image), str(target)],
        check=True,
    )
    return target


def check_bmap(image, bmap, expected_size):
    assert bmap_value(bmap, "ImageSize") == expected_size, (bmap, expected_size)
    assert bmap_value(bmap, "BlockSize") == BLOCK, bmap
    assert bmap_value(bmap, "BlocksCount") == expected_size // BLOCK, bmap
    assert bmap_value(bmap, "MappedBlocksCount") >= 3, bmap


def check_pair(scratch, name, image, expected_size):
    bmap = scratch / (name + ".bmap")
    packed = scratch / (name + ".gz")
    target = scratch / (name + ".copied")
    create_bmap(image, bmap)
    check_bmap(image, bmap, expected_size)
    gzip_file(image, packed)
    copy_with_bmap(packed, bmap, target)
    assert target.stat().st_size == expected_size, target
    assert sha256(target) == sha256(image), "bmaptool copy differs from %s" % image


def check_config():
    append = IMAGE_APPEND.read_text()
    common = (ROOT / "meta-solovox/recipes-core/images/solovox-image-common.inc").read_text()
    recipe = FLASH_RECIPE.read_text()
    wks = SINGLE_WKS.read_text()
    assert "'albox-flash util-linux-findmnt' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single'" in common, common
    assert 'ALBOX_DUO_UPGRADE_PACKAGES = ""' in common, common
    assert "ALBOX_ROOTFS_LAYOUT" in common and "solovox-z8pro" in common, common
    assert "util-linux-blockdev" in recipe, recipe
    assert "--align 8" in wks and "--fixed-size ${ALBOX_SLOT_SIZE_MIB}M" in wks, wks
    assert "--label rootfs" in wks and "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90" in wks, wks
    assert "--size 256M" in wks and "--label data" in wks, wks
    for path in (FLASH, INIT):
        assert "2147483648" in path.read_text(), path
    assert "layout stamp is not single" in FLASH.read_text()
    print("single=2048 albox-flash selected, duo omits albox-upgrade, util-linux-blockdev present")


def main():
    check_config()
    shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True)

    p1 = sparse_with_markers(
        SCRATCH / "p1.img",
        P1_SIZE,
        (
            (8192, b"SPL-OUTSIDE-P1"),
            (1 << 20, b"ROOTFS-BOOT"),
            (P1_SIZE - BLOCK, b"ROOTFS-TAIL"),
        ),
    )
    wic = sparse_with_markers(
        SCRATCH / "single.wic",
        WIC_SIZE,
        (
            (0, b"MBR-abcd1234"),
            (8192, b"SPL-SENTINEL"),
            (P1_START + 8192, b"ROOTFS-BOOT"),
            (P1_START + (1 << 20), b"ROOTFS-META"),
            (P1_START + P1_SIZE - BLOCK, b"ROOTFS-TAIL"),
            (P2_START + 4096, b"DATA-SENTINEL"),
        ),
    )
    check_pair(SCRATCH, "rootfs", p1, P1_SIZE)
    check_pair(SCRATCH, "wic", wic, WIC_SIZE)
    print("p1=%d wic=%d" % (P1_SIZE, WIC_SIZE))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print("FAIL: %s" % error, file=sys.stderr)
        sys.exit(1)
