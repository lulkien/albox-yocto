# This fixed little-endian MBR signature matches the root PARTUUID in extlinux.
# IMAGE_CMD:wic runs before image_types_wic creates the compressed wic.gz and
# wic.bmap outputs. For duo, populate p1 before either conversion runs.
IMAGE_CMD:wic:append () {
	if [ "${USING_WIC}" = "1" ]; then
	[ "${SOLOVOX_MBR_DISKID}" = "abcd1234" ] || bbfatal "Unexpected SOLOVOX_MBR_DISKID: ${SOLOVOX_MBR_DISKID}"
	printf '\064\022\315\253' | dd of="$out.wic" bs=1 seek=440 count=4 conv=notrunc
	actual=$(od -An -tx1 -j440 -N4 "$out.wic" | tr -s ' ' | sed 's/^ //;s/ $//')
	[ "$actual" = "34 12 cd ab" ] || bbfatal "Unexpected MBR disk-id bytes: $actual"
	if [ "${ALBOX_ROOTFS_LAYOUT}" = "duo" ]; then
		script="${WORKDIR}/albox-duo-finalize.sh"
		[ -f "$script" ] || bbfatal "Missing duo finalizer: $script"
		work="${WORKDIR}/duo-finalize"
		install -d "$work"
		sh "$script" p1 "$out.wic" "${IMAGE_ROOTFS}/boot" "$work/boot-stage" "$work" \
			"${ALBOX_BOOT_FSUUID}" boot "${ALBOX_DUO_BOOT_SIZE_MIB}" \
			"${ALBOX_SLOT_SIZE_MIB}" "${ALBOX_DUO_DATA_SIZE_MIB}"
	fi
	fi
}
