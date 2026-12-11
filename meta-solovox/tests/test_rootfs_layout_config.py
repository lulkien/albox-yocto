#!/usr/bin/env python3

import pathlib
import re
import subprocess
import sys
import tempfile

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
IMAGE_COMMON = ROOT / "meta-solovox/recipes-core/images/solovox-image-common.inc"
UPGRADE_RECIPE = ROOT / "meta-solovox/recipes-core/albox-upgrade/albox-upgrade_1.0.bb"
GROW_DATA = ROOT / "meta-solovox/recipes-core/grow-data/files/grow-data"
MP_RECIPE = ROOT / "meta-albox/recipes-core/images/albox-image-simple-graphics-mp.bb"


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
                 "ALBOX_DUO_BOOT_SIZE_MIB", "ALBOX_DUO_DATA_SIZE_MIB"):
        assert name in append.group(1).split(), name
    print("WICVARS default+append: RECIPE_SYSROOT_NATIVE + 5 ALBOX names")


def check_duo_fstab_hook(append):
    match = re.search(r"^albox_set_duo_fstab\(\) \{(.*?)^\}", append, re.M | re.S)
    assert match, "missing albox_set_duo_fstab"
    with tempfile.TemporaryDirectory() as temporary:
        root = pathlib.Path(temporary)
        (root / "etc").mkdir()
        fstab = root / "etc/fstab"
        fstab.write_text("LABEL=rootfs / ext4 defaults 0 1\nLABEL=data /mnt/data ext4 defaults 0 2\n")
        script = (
            'bbfatal() { echo "$*" >&2; exit 90; }\n'
            f'IMAGE_ROOTFS="{root}"\n'
            'albox_set_duo_fstab() {\n' + match.group(1) + '\n}\n'
            'albox_set_duo_fstab\n'
        )
        result = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        contents = fstab.read_text()
        assert contents.startswith("/dev/root / ext4 ")
        assert contents.count("LABEL=boot /boot ext4 defaults 0 2\n") == 1
        assert contents.count("LABEL=data /mnt/data ") == 1 and "/rootfs-B" not in contents
        bad = fstab.read_text() + "LABEL=boot /boot ext4 defaults 0 2\n"
        fstab.write_text(bad)
        result = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
        assert result.returncode != 0 and "Duplicate /boot" in result.stderr, result
    assert "WIC_CREATE_EXTRA_ARGS:append:solovox-z8pro" in append
    assert "--no-fstab-update" in append
    print("duo fstab hook keeps one slot-neutral root/data/boot set; WIC fstab rewrite disabled")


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
    assert duo_wks.count("--fixed-size ${ALBOX_SLOT_SIZE_MIB}M") == 2
    assert "--active" in duo_wks and duo_wks.count("--active") == 1
    assert "--fsuuid" not in duo_wks
    assert "--label data" in duo_wks and "--use-label" in duo_wks
    assert "--size ${ALBOX_DUO_BOOT_SIZE_MIB}M" in duo_wks
    assert "--size ${ALBOX_DUO_DATA_SIZE_MIB}M" in duo_wks
    assert "--no-fstab-update" in layout_class and "rootfs" in layout_class
    assert 'if "--no-fstab-update" not in (d.getVar("WIC_CREATE_EXTRA_ARGS") or "")' in layout_class
    print("invalid-layout rejected; slot-neutral duo wks verified")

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
        "single-wic": "albox-image-simple-graphics-solovox-z8pro-single.rootfs",
        "duo-wic": "albox-image-simple-graphics-solovox-z8pro-duo.rootfs",
        "duo-payload": variable("ALBOX_ROOTFS_PAYLOAD_LINK_NAME", layout_class).replace(
            "${IMAGE_BASENAME}-${MACHINE}", "albox-image-simple-graphics-solovox-z8pro").replace(
            "${IMAGE_NAME_SUFFIX}", ".rootfs"),
    }
    assert len(set(names.values())) == len(names), names
    assert names["duo-payload"].endswith("duo-rootfs")
    assert "' rootfs'" in machine and "rootfs.gz rootfs.bmap" in machine
    assert "IMAGE_LINK_NAME" not in machine
    print("distinct layout/slot basenames: %s" % ", ".join(sorted(names.values())))

    append = IMAGE_APPEND.read_text()
    image_common = IMAGE_COMMON.read_text()
    check_duo_fstab_hook(image_common)
    assert "albox-duo-finalize.sh" in append and "extlinux-duo.conf" in append
    assert "'albox-flash util-linux-findmnt' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single'" in image_common
    assert 'ALBOX_DUO_UPGRADE_PACKAGES = ""' in image_common
    assert "albox_install_duo_selector" in image_common and "albox_set_duo_fstab" in image_common
    assert "albox_install_duo_boot_metadata" in image_common
    selector = DUO_SELECTOR.read_text()
    assert selector.startswith("DEFAULT bsp-A")
    assert "root=PARTUUID=abcd1234-02" in selector and "root=PARTUUID=abcd1234-03" in selector
    helper = HELPER.read_text()
    for mode in ("check-wic", "p1", "payload"):
        assert mode in helper, mode
    assert "mkfs.ext4" in helper and "dumpe2fs" in helper and "bmaptool create" in helper
    upgrade = UPGRADE_RECIPE.read_text()
    assert 'FILES:${PN} = "${sbindir}/albox-upgrade"' in upgrade
    for dependency in ("albox-common-writer", "e2fsprogs-tune2fs", "util-linux-blkid", "util-linux-blockdev", "util-linux-findmnt"):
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
    assert "ALBOX_OVERLAY_PAYLOAD_PROFILE" in layout_class and "ALBOX_BOOT_PROFILE" in layout_class
    assert 'case "$boot_profile" in mp|dev)' in HELPER.read_text()
    assert "duo payload has no valid duo-<digest> lower ID" in HELPER.read_text()
    assert "sed -i '1s|^[^ ]* |/dev/root |'" in image_common
    print("duo selector, shared-writer updater, grow-data preflight and MP field-1 rule present")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print("FAIL: %s" % error, file=sys.stderr)
        sys.exit(1)
