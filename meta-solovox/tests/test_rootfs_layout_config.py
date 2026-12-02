#!/usr/bin/env python3

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
MACHINE = ROOT / "meta-solovox/conf/machine/solovox-z8pro.conf"
LAYOUT_INC = ROOT / "meta-solovox/conf/machine/include/solovox-rootfs-layout.inc"
SINGLE_WKS = ROOT / "meta-solovox/wic/solovox-z8pro-single.wks.in"
DUO_WKS = ROOT / "meta-solovox/wic/solovox-z8pro-duo.wks.in"
LAYOUT_CLASS = ROOT / "meta-solovox/classes/solovox-layout-image.bbclass"
WIC_CLASS = ROOT / "poky/meta/classes-recipe/image_types_wic.bbclass"
P1_CLASS = ROOT / "meta-solovox/classes/solovox-p1-image.bbclass"
INITRAMFS = ROOT / "meta-solovox/recipes-core/images/albox-flash-initramfs.bb"
LIB = ROOT / "meta-solovox/recipes-core/flash-mode/files/albox-flash-lib.sh"
STREAM = ROOT / "meta-solovox/recipes-core/flash-mode/files/albox-flash-stream.c"


def variable(name, text):
    match = re.search(r"^%s\s*\?\?=\s*\"([^\"]*)\"" % re.escape(name), text, re.M)
    if not match:
        match = re.search(r"^%s\s*\+?=\s*\"([^\"]*)\"" % re.escape(name), text, re.M)
    if not match:
        raise AssertionError("missing variable %s" % name)
    return match.group(1)


def check_wicvars(layout_inc, wic_class):
    assert not re.search(r'^WICVARS\s*(?:\+=|=|\?=|=+)', layout_inc, re.M), \
        "WICVARS immediate assignment drops the Poky default"
    append = re.search(r'^WICVARS:append\s*=\s*"([^"]*)"', layout_inc, re.M)
    assert append, "missing WICVARS:append in layout include"
    default = re.search(r'^WICVARS\s*\?=\s*"([^"]*)"', wic_class, re.M)
    assert default, "missing WICVARS ?= in Poky wic class"
    assert "RECIPE_SYSROOT_NATIVE" in default.group(1).split(), default.group(0)
    for name in ("ALBOX_ROOTFS_LAYOUT", "ALBOX_SLOT_SIZE_MIB", "ALBOX_SLOT_SIZE_BYTES"):
        assert name in append.group(1).split(), name
    print("WICVARS default+append: RECIPE_SYSROOT_NATIVE + 3 ALBOX names")


def main():
    machine = MACHINE.read_text()
    layout_inc = LAYOUT_INC.read_text()
    layout_class = LAYOUT_CLASS.read_text()
    p1_class = P1_CLASS.read_text()
    lib = LIB.read_text()
    stream = STREAM.read_text()

    default_layout = variable("ALBOX_ROOTFS_LAYOUT", layout_inc)
    slot_mib = variable("ALBOX_SLOT_SIZE_MIB", layout_inc)
    assert default_layout == "single", default_layout
    assert slot_mib == "2048", slot_mib
    assert '"single", "duo"' in layout_inc and "bb.fatal" in layout_inc
    assert "invalid ALBOX_ROOTFS_LAYOUT" in layout_inc

    wks_template = variable("WKS_FILE", machine)
    assert wks_template == "solovox-z8pro-${ALBOX_ROOTFS_LAYOUT}.wks.in", wks_template
    check_wicvars(layout_inc, WIC_CLASS.read_text())
    assert "wic.bmap" in variable("IMAGE_FSTYPES", machine)

    templates = {"single": SINGLE_WKS, "duo": DUO_WKS}
    for name, path in templates.items():
        rendered = path.read_text().replace("${ALBOX_SLOT_SIZE_MIB}", slot_mib)
        assert "--fixed-size %sM" % slot_mib in rendered, path
        assert "--align 8" in rendered, path
        assert "abcd1234" in machine
        print("%s=%s" % (name, slot_mib))

    assert "rootfs-A" in DUO_WKS.read_text() and "rootfs-B" in DUO_WKS.read_text()
    assert DUO_WKS.read_text().count("--fixed-size ${ALBOX_SLOT_SIZE_MIB}M") == 2
    print("invalid-layout rejected")

    slot_bytes = int(slot_mib) * 1024 * 1024
    assert slot_bytes == 2147483648, slot_bytes
    assert "ALBOX_SLOT_SIZE_BYTES" in p1_class
    assert "${ALBOX_SLOT_SIZE_BYTES}" in p1_class
    assert "1073741824" not in p1_class and "1024M" not in p1_class
    assert "albox_record_slot_size" in variable("ROOTFS_POSTPROCESS_COMMAND", layout_class)
    assert "${ALBOX_SLOT_SIZE_BYTES}" in layout_class
    assert "/etc/albox-rootfs-layout" in layout_class
    assert "/etc/albox-slot-size-bytes" in layout_class and "/etc/albox-slot-size-bytes" in INITRAMFS.read_text()
    assert "IMAGE_CLASSES = \"\"" in INITRAMFS.read_text()
    print("2147483648 bytes in WKS, slicer, rootfs and initramfs config")

    assert "ALBOX_SLOT_SIZE_FILE" in lib and "1073741824" not in lib
    assert "DEFAULT_IMAGE_SIZE" not in stream and "1073741824" not in stream
    assert "parse_u64_env(\"ALBOX_IMAGE_SIZE\"" in stream
    print("no production 1 GiB fallback in shell or stream helper")

    link = variable("IMAGE_LINK_NAME", layout_class)
    assert "${ALBOX_ROOTFS_LAYOUT}" in link
    names = {
        "single-wic": "albox-image-graphics-solovox-z8pro-single.rootfs",
        "duo-wic": "albox-image-graphics-solovox-z8pro-duo.rootfs",
        "duo-a": variable("ALBOX_ROOTFS_PAYLOAD_A_LINK_NAME", layout_class).replace(
            "${IMAGE_BASENAME}-${MACHINE}", "albox-image-graphics-solovox-z8pro").replace(
            "${IMAGE_NAME_SUFFIX}", ".rootfs"),
        "duo-b": variable("ALBOX_ROOTFS_PAYLOAD_B_LINK_NAME", layout_class).replace(
            "${IMAGE_BASENAME}-${MACHINE}", "albox-image-graphics-solovox-z8pro").replace(
            "${IMAGE_NAME_SUFFIX}", ".rootfs"),
    }
    assert len(set(names.values())) == len(names), names
    assert names["duo-a"].endswith("duo-rootfs-A.rootfs")
    assert names["duo-b"].endswith("duo-rootfs-B.rootfs")
    assert '"rootfs.gz", "rootfs.bmap"' in layout_class
    assert "IMAGE_LINK_NAME" not in machine
    print("distinct layout/slot basenames: %s" % ", ".join(sorted(names.values())))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print("FAIL: %s" % error, file=sys.stderr)
        sys.exit(1)
