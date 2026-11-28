# This fixed little-endian MBR signature matches the root PARTUUID in extlinux.
# IMAGE_CMD:wic runs before image_types_wic creates the compressed wic.gz output.
IMAGE_CMD:wic:append () {
	if [ "${USING_WIC}" = "1" ]; then
	[ "${SOLOVOX_MBR_DISKID}" = "abcd1234" ] || bbfatal "Unexpected SOLOVOX_MBR_DISKID: ${SOLOVOX_MBR_DISKID}"
	printf '\064\022\315\253' | dd of="$out.wic" bs=1 seek=440 count=4 conv=notrunc
	actual=$(od -An -tx1 -j440 -N4 "$out.wic" | tr -s ' ' | sed 's/^ //;s/ $//')
	[ "$actual" = "34 12 cd ab" ] || bbfatal "Unexpected MBR disk-id bytes: $actual"
	fi
}
