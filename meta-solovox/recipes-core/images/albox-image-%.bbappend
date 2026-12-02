ALBOX_FLASH_INITRAMFS = "${DEPLOY_DIR_IMAGE}/albox-flash-initramfs-${MACHINE}.cpio.gz"
ALBOX_SINGLE_FLASH_PACKAGES = "${@'albox-flash util-linux-findmnt' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single' else ''}"
ALBOX_SINGLE_FLASH_DEPEND = "${@'albox-flash-initramfs:do_image_complete' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single' else ''}"
ALBOX_SINGLE_FLASH_POSTPROCESS = "${@'albox_install_flash_initramfs;' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single' else ''}"

IMAGE_INSTALL:append:solovox-z8pro = " ${ALBOX_SINGLE_FLASH_PACKAGES}"

do_rootfs[depends] += " ${ALBOX_SINGLE_FLASH_DEPEND}"

ROOTFS_POSTPROCESS_COMMAND += " ${ALBOX_SINGLE_FLASH_POSTPROCESS} albox_record_build_stamp;"

albox_install_flash_initramfs() {
	[ -f "${ALBOX_FLASH_INITRAMFS}" ] || bbfatal "Missing flash initramfs: ${ALBOX_FLASH_INITRAMFS}"
	install -d ${IMAGE_ROOTFS}/boot
	install -m 0644 "${ALBOX_FLASH_INITRAMFS}" ${IMAGE_ROOTFS}/boot/albox-flash-initramfs.cpio.gz
}

albox_record_build_stamp() {
	stamp="${IMAGE_VERSION_SUFFIX}"
	printf '%s\n' "${stamp#-}" > ${IMAGE_ROOTFS}/etc/albox-build
}
