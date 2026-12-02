ALBOX_ROOTFS_LAYOUT ??= "duo"
ALBOX_SLOT_SIZE_MIB ??= "2048"
ALBOX_SLOT_SIZE_BYTES = "${@int(d.getVar('ALBOX_SLOT_SIZE_MIB')) * 1024 * 1024}"
ALBOX_DUO_BOOT_SIZE_MIB ??= "128"
ALBOX_DUO_DATA_SIZE_MIB ??= "256"
ALBOX_BOOT_FSUUID = "b0070000-0000-4000-8000-000000000001"
ALBOX_ROOTFS_A_FSUUID = "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90"
ALBOX_ROOTFS_B_FSUUID = "b0000000-0000-4000-8000-000000000002"
ALBOX_DATA_FSUUID = "d0000000-0000-4000-8000-000000000004"

WICVARS:append = " ALBOX_ROOTFS_LAYOUT ALBOX_SLOT_SIZE_MIB ALBOX_SLOT_SIZE_BYTES ALBOX_DUO_BOOT_SIZE_MIB ALBOX_DUO_DATA_SIZE_MIB ALBOX_BOOT_FSUUID ALBOX_ROOTFS_A_FSUUID ALBOX_ROOTFS_B_FSUUID ALBOX_DATA_FSUUID"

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
