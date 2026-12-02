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
COMMON = ROOT / "meta-solovox/recipes-core/albox-common-writer"
LIB = COMMON / "files/albox-writer-lib.sh"
STREAM = COMMON / "files/albox-flash-stream.c"
COMMON_RECIPE = COMMON / "albox-common-writer_1.0.bb"
FLASH_RECIPE = ROOT / "meta-solovox/recipes-core/flash-mode/albox-flash_1.0.bb"
FLASH_MODE_RECIPE = ROOT / "meta-solovox/recipes-core/flash-mode/flash-mode_1.0.bb"
HELPER = ROOT / "meta-solovox/recipes-core/images/files/albox-duo-finalize.sh"
DUO_SELECTOR = ROOT / "meta-solovox/recipes-core/images/files/extlinux-duo.conf"
IMAGE_APPEND = ROOT / "meta-solovox/recipes-core/images/albox-image-%.bbappend"
UPGRADE_RECIPE = ROOT / "meta-solovox/recipes-core/albox-upgrade/albox-upgrade_1.0.bb"
GROW_DATA = ROOT / "meta-solovox/recipes-core/grow-data/files/grow-data"
MP_RECIPE = ROOT / "meta-albox/recipes-core/images/albox-image-graphics-mp.bb"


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
    for name in ("ALBOX_ROOTFS_LAYOUT", "ALBOX_SLOT_SIZE_MIB", "ALBOX_SLOT_SIZE_BYTES",
                 "ALBOX_DUO_BOOT_SIZE_MIB", "ALBOX_DUO_DATA_SIZE_MIB", "ALBOX_BOOT_FSUUID",
                 "ALBOX_ROOTFS_A_FSUUID", "ALBOX_ROOTFS_B_FSUUID", "ALBOX_DATA_FSUUID"):
        assert name in append.group(1).split(), name
    print("WICVARS default+append: RECIPE_SYSROOT_NATIVE + 9 ALBOX names")


def main():
    machine = MACHINE.read_text()
    layout_inc = LAYOUT_INC.read_text()
    layout_class = LAYOUT_CLASS.read_text()
    p1_class = P1_CLASS.read_text()
    lib = LIB.read_text()
    stream = STREAM.read_text()

    default_layout = variable("ALBOX_ROOTFS_LAYOUT", layout_inc)
    slot_mib = variable("ALBOX_SLOT_SIZE_MIB", layout_inc)
    assert default_layout == "duo", default_layout
    assert slot_mib == "2048", slot_mib
    assert '"single", "duo"' in layout_inc and "bb.fatal" in layout_inc
    assert "invalid ALBOX_ROOTFS_LAYOUT" in layout_inc

    wks_template = variable("WKS_FILE", machine)
    assert wks_template == "solovox-z8pro-${ALBOX_ROOTFS_LAYOUT}.wks.in", wks_template
    check_wicvars(layout_inc, WIC_CLASS.read_text())
    assert "wic.bmap" in variable("IMAGE_FSTYPES", machine)

    values = {name: variable(name, layout_inc) for name in (
        "ALBOX_SLOT_SIZE_MIB", "ALBOX_DUO_BOOT_SIZE_MIB", "ALBOX_DUO_DATA_SIZE_MIB",
        "ALBOX_BOOT_FSUUID", "ALBOX_ROOTFS_A_FSUUID", "ALBOX_ROOTFS_B_FSUUID", "ALBOX_DATA_FSUUID",
    )}
    templates = {"single": SINGLE_WKS, "duo": DUO_WKS}
    rendered = {}
    for name, path in templates.items():
        rendered[name] = path.read_text()
        for key, value in values.items():
            rendered[name] = rendered[name].replace("${%s}" % key, value)
        assert "--fixed-size %sM" % slot_mib in rendered[name], path
        assert "--align 8" in rendered[name], path
        assert "--source empty" not in rendered[name], path
        assert "abcd1234" in machine
        print("%s=%s" % (name, slot_mib))

    duo_wks = DUO_WKS.read_text()
    assert "rootfs-A" in duo_wks and "rootfs-B" in duo_wks
    assert duo_wks.count("--fixed-size ${ALBOX_SLOT_SIZE_MIB}M") == 2
    assert "--label boot --active" in duo_wks and duo_wks.count("--active") == 1
    fsuuids = [values[key] for key in ("ALBOX_BOOT_FSUUID", "ALBOX_ROOTFS_A_FSUUID",
                                        "ALBOX_ROOTFS_B_FSUUID", "ALBOX_DATA_FSUUID")]
    assert len(set(fsuuids)) == 4 and all("--fsuuid %s" % value in rendered["duo"] for value in fsuuids)
    assert "--size ${ALBOX_DUO_BOOT_SIZE_MIB}M" in duo_wks
    assert "--size ${ALBOX_DUO_DATA_SIZE_MIB}M" in duo_wks
    assert "--no-fstab-update" in layout_class and "rootfs" in layout_class
    print("invalid-layout rejected; boot/A/B/data identities unique")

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
    assert names["duo-a"].endswith("duo-rootfs-A")
    assert names["duo-b"].endswith("duo-rootfs-B")
    assert "' rootfs'" in machine and "rootfs.gz rootfs.bmap" in machine
    assert "IMAGE_LINK_NAME" not in machine
    print("distinct layout/slot basenames: %s" % ", ".join(sorted(names.values())))

    append = IMAGE_APPEND.read_text()
    assert "albox-duo-finalize.sh" in append and "extlinux-duo.conf" in append
    assert "'albox-flash util-linux-findmnt' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single'" in append
    assert "'albox-upgrade' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'duo'" in append
    assert "albox_install_duo_selector" in append and "albox_set_duo_fstab" in append
    selector = DUO_SELECTOR.read_text()
    assert selector.startswith("DEFAULT bsp-A")
    assert "root=PARTUUID=abcd1234-02" in selector and "root=PARTUUID=abcd1234-03" in selector
    helper = HELPER.read_text()
    for mode in ("check-wic", "p1", "payloads"):
        assert mode in helper, mode
    assert "mkfs.ext4" in helper and "dumpe2fs" in helper and "bmaptool create" in helper
    upgrade = UPGRADE_RECIPE.read_text()
    assert 'FILES:${PN} = "${sbindir}/albox-upgrade"' in upgrade
    for dependency in ("albox-common-writer", "util-linux-blkid", "util-linux-blockdev", "util-linux-findmnt"):
        assert dependency in upgrade, dependency
    common_recipe = COMMON_RECIPE.read_text()
    assert "albox-flash-stream" in common_recipe and "albox-writer-lib.sh" in common_recipe
    assert "albox-common-writer" in FLASH_RECIPE.read_text()
    assert "albox-common-writer" in FLASH_MODE_RECIPE.read_text()
    assert "albox-common-writer" in INITRAMFS.read_text()
    assert "write_slot" in lib and "verify_slot" in lib
    assert "ranges target-device mapped-bytes-file" in stream
    grow = GROW_DATA.read_text()
    assert "/etc/albox-rootfs-layout" in grow and "/etc/albox-slot-size-bytes" in grow
    assert "expected_partno=4" in grow and "expected_partno=2" in grow
    assert "sed -i '1s|^\\([^ ]* / ext4 \\).*|" in MP_RECIPE.read_text()
    print("duo selector, shared-writer updater, grow-data preflight and MP field-1 rule present")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print("FAIL: %s" % error, file=sys.stderr)
        sys.exit(1)
