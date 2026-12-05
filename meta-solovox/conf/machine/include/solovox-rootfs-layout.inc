ALBOX_ROOTFS_LAYOUT ??= "duo"
ALBOX_SLOT_SIZE_MIB ??= "2048"
ALBOX_SLOT_SIZE_BYTES = "${@int(d.getVar('ALBOX_SLOT_SIZE_MIB')) * 1024 * 1024}"
ALBOX_DUO_BOOT_SIZE_MIB ??= "512"
ALBOX_DUO_DATA_SIZE_MIB ??= "256"

WICVARS:append = " ALBOX_ROOTFS_LAYOUT ALBOX_SLOT_SIZE_MIB ALBOX_SLOT_SIZE_BYTES ALBOX_DUO_BOOT_SIZE_MIB ALBOX_DUO_DATA_SIZE_MIB"

python () {
    layout = d.getVar("ALBOX_ROOTFS_LAYOUT")
    if layout not in ("single", "duo"):
        bb.fatal("invalid ALBOX_ROOTFS_LAYOUT=%s (expected single or duo)" % layout)

    try:
        slot_mib = int(d.getVar("ALBOX_SLOT_SIZE_MIB"))
    except (TypeError, ValueError):
        bb.fatal("invalid ALBOX_SLOT_SIZE_MIB=%s (expected a positive integer)" % d.getVar("ALBOX_SLOT_SIZE_MIB"))
    if slot_mib <= 0:
        bb.fatal("invalid ALBOX_SLOT_SIZE_MIB=%s (expected a positive integer)" % d.getVar("ALBOX_SLOT_SIZE_MIB"))
}
