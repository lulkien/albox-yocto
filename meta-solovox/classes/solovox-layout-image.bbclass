IMAGE_LINK_NAME = "${IMAGE_BASENAME}-${MACHINE}-${ALBOX_ROOTFS_LAYOUT}${IMAGE_NAME_SUFFIX}"
ALBOX_ROOTFS_PAYLOAD_A_LINK_NAME = "${IMAGE_BASENAME}-${MACHINE}-duo-rootfs-A${IMAGE_NAME_SUFFIX}"
ALBOX_ROOTFS_PAYLOAD_B_LINK_NAME = "${IMAGE_BASENAME}-${MACHINE}-duo-rootfs-B${IMAGE_NAME_SUFFIX}"

ROOTFS_POSTPROCESS_COMMAND += " albox_record_rootfs_layout; albox_record_slot_size;"

albox_record_rootfs_layout() {
	case "${ALBOX_ROOTFS_LAYOUT}" in
		single|duo) printf '%s\n' "${ALBOX_ROOTFS_LAYOUT}" > ${IMAGE_ROOTFS}/etc/albox-rootfs-layout ;;
		*) bbfatal "invalid ALBOX_ROOTFS_LAYOUT for rootfs stamp: ${ALBOX_ROOTFS_LAYOUT}" ;;
	esac
}

albox_record_slot_size() {
	install -d ${IMAGE_ROOTFS}/etc
	printf '%s\n' "${ALBOX_SLOT_SIZE_BYTES}" > ${IMAGE_ROOTFS}/etc/albox-slot-size-bytes
}

do_rootfs[vardeps] += "ALBOX_ROOTFS_LAYOUT ALBOX_SLOT_SIZE_MIB ALBOX_SLOT_SIZE_BYTES"

python () {
    if d.getVar("ALBOX_ROOTFS_LAYOUT") == "duo":
        fstypes = (d.getVar("IMAGE_FSTYPES") or "").split()
        d.setVar("IMAGE_FSTYPES", " ".join(f for f in fstypes if f not in ("rootfs.gz", "rootfs.bmap")))
}
