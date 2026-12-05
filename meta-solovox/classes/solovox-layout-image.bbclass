IMAGE_LINK_NAME = "${IMAGE_BASENAME}-${MACHINE}-${ALBOX_ROOTFS_LAYOUT}${IMAGE_NAME_SUFFIX}"
ALBOX_ROOTFS_PAYLOAD_LINK_NAME = "${IMAGE_BASENAME}-${MACHINE}-duo-rootfs"

ROOTFS_POSTPROCESS_COMMAND += " albox_record_rootfs_layout; albox_record_slot_size;"
ALBOX_MP_PAYLOAD_MODE = "${@'mp' if d.getVar('PN') == 'albox-image-graphics-mp' else ''}"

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

albox_publish_duo_payloads() {
	script="${WORKDIR}/albox-duo-finalize.sh"
	[ -f "$script" ] || bbfatal "Missing duo finalizer: $script"
	work="${WORKDIR}/duo-finalize"
	install -d "$work"
	sh "$script" payload "${IMGDEPLOYDIR}/${IMAGE_NAME}.rootfs" "${IMGDEPLOYDIR}" "$work" \
		"${ALBOX_ROOTFS_PAYLOAD_LINK_NAME}${IMAGE_VERSION_SUFFIX}" \
		"${ALBOX_ROOTFS_PAYLOAD_LINK_NAME}" \
		"${ALBOX_SLOT_SIZE_BYTES}" "${ALBOX_MP_PAYLOAD_MODE}"
}

do_rootfs[vardeps] += "ALBOX_ROOTFS_LAYOUT ALBOX_SLOT_SIZE_MIB ALBOX_SLOT_SIZE_BYTES"
do_image_wic[vardeps] += "ALBOX_ROOTFS_LAYOUT ALBOX_SLOT_SIZE_MIB ALBOX_SLOT_SIZE_BYTES ALBOX_DUO_BOOT_SIZE_MIB ALBOX_DUO_DATA_SIZE_MIB"
do_image_complete[vardeps] += "ALBOX_ROOTFS_LAYOUT ALBOX_SLOT_SIZE_BYTES ALBOX_MP_PAYLOAD_MODE"

python () {
    if d.getVar("ALBOX_ROOTFS_LAYOUT") == "duo":
        d.appendVar("WIC_CREATE_EXTRA_ARGS", " --no-fstab-update")
        d.appendVar("IMAGE_POSTPROCESS_COMMAND", " albox_publish_duo_payloads;")
        d.appendVarFlag("do_image_wic", "depends", " e2fsprogs-native:do_populate_sysroot")
        d.appendVarFlag("do_image_complete", "depends", " e2fsprogs-native:do_populate_sysroot bmaptool-native:do_populate_sysroot")
}
