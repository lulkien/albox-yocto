ALBOX_FLASH_INITRAMFS = "${DEPLOY_DIR_IMAGE}/albox-flash-initramfs-${MACHINE}.cpio.gz"

IMAGE_INSTALL:append:solovox-z8pro = " albox-flash util-linux-findmnt"

do_rootfs[depends] += "albox-flash-initramfs:do_image_complete"

ROOTFS_POSTPROCESS_COMMAND += " albox_install_flash_initramfs;"

albox_install_flash_initramfs() {
	[ -f "${ALBOX_FLASH_INITRAMFS}" ] || bbfatal "Missing flash initramfs: ${ALBOX_FLASH_INITRAMFS}"
	install -d ${IMAGE_ROOTFS}/boot
	install -m 0644 "${ALBOX_FLASH_INITRAMFS}" ${IMAGE_ROOTFS}/boot/albox-flash-initramfs.cpio.gz
}
