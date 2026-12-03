FILESEXTRAPATHS:prepend:solovox-z8pro := "${THISDIR}/files:"
SRC_URI:append:solovox-z8pro = " file://albox-duo-finalize.sh file://extlinux-duo.conf"
ALBOX_DUO_FILES_DIR = "${@d.getVar('FILESEXTRAPATHS').split(':')[0]}"

# Image recipes skip do_unpack, so stage the helpers in WORKDIR before rootfs.
albox_stage_duo_files() {
	install -m 0755 "${ALBOX_DUO_FILES_DIR}/albox-duo-finalize.sh" "${WORKDIR}/albox-duo-finalize.sh"
	install -m 0644 "${ALBOX_DUO_FILES_DIR}/extlinux-duo.conf" "${WORKDIR}/extlinux-duo.conf"
}
do_rootfs[prefuncs] += "albox_stage_duo_files"

ALBOX_FLASH_INITRAMFS = "${DEPLOY_DIR_IMAGE}/albox-flash-initramfs-${MACHINE}.cpio.gz"
ALBOX_SINGLE_FLASH_PACKAGES = "${@'albox-flash util-linux-findmnt' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single' else ''}"
ALBOX_SINGLE_FLASH_DEPEND = "${@'albox-flash-initramfs:do_image_complete' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single' else ''}"
ALBOX_SINGLE_FLASH_POSTPROCESS = "${@'albox_install_flash_initramfs;' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'single' else ''}"
ALBOX_DUO_UPGRADE_PACKAGES = "${@'albox-upgrade' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'duo' else ''}"
ALBOX_DUO_PREPROCESS = "${@'albox_install_duo_selector; albox_set_duo_fstab;' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'duo' else ''}"
ALBOX_MP_INITRAMFS_DEPEND = "${@'albox-mp-initramfs:do_image_complete' if d.getVar('PN') == 'albox-image-graphics-mp' else ''}"
ALBOX_MP_POSTPROCESS = "${@'albox_install_mp_initramfs;' if d.getVar('PN') == 'albox-image-graphics-mp' else ''}"

IMAGE_INSTALL:append:solovox-z8pro = " ${ALBOX_SINGLE_FLASH_PACKAGES} ${ALBOX_DUO_UPGRADE_PACKAGES}"

do_rootfs[depends] += " ${ALBOX_SINGLE_FLASH_DEPEND} ${ALBOX_MP_INITRAMFS_DEPEND}"

# Keep the duo selector and its fstab ahead of MP's read-only rewrite.
ROOTFS_POSTPROCESS_COMMAND:prepend = "${ALBOX_DUO_PREPROCESS}"
ROOTFS_POSTPROCESS_COMMAND += " ${ALBOX_SINGLE_FLASH_POSTPROCESS} ${ALBOX_MP_POSTPROCESS} albox_record_build_stamp;"

albox_install_mp_initramfs() {
	archive="${DEPLOY_DIR_IMAGE}/albox-mp-initramfs-${MACHINE}.cpio.gz"
	[ -f "$archive" ] || bbfatal "Missing MP initramfs: $archive"
	install -d ${IMAGE_ROOTFS}/boot
	install -m 0644 "$archive" ${IMAGE_ROOTFS}/boot/albox-mp-initramfs.cpio.gz
	conf="${IMAGE_ROOTFS}/boot/extlinux/extlinux.conf"
	[ -f "$conf" ] || bbfatal "MP extlinux selector missing"
	awk '
		/^LABEL bsp([[:space:]]|-|$)/ { selected=1; count++; print; next }
		/^LABEL / { selected=0 }
		selected && /^[[:space:]]*FDT / { print; print "  INITRD /boot/albox-mp-initramfs.cpio.gz"; next }
		selected && /^[[:space:]]*APPEND / { gsub(/ rw /, " ro "); if ($0 !~ / ro /) exit 1 }
		{ print }
		END { if (count < 1 || count > 2) exit 1 }
	' "$conf" > "$conf.mp" || bbfatal "MP extlinux anchor changed"
	mv "$conf.mp" "$conf"
	[ -L ${IMAGE_ROOTFS}/etc/rcS.d/S06grow-data ] || bbfatal "MP grow-data rcS anchor changed"
	rm ${IMAGE_ROOTFS}/etc/rcS.d/S06grow-data
}

albox_install_duo_selector() {
	[ -f "${WORKDIR}/extlinux-duo.conf" ] || bbfatal "Missing duo extlinux template"
	install -d ${IMAGE_ROOTFS}/boot/extlinux
	install -m 0644 "${WORKDIR}/extlinux-duo.conf" ${IMAGE_ROOTFS}/boot/extlinux/extlinux.conf
}

albox_set_duo_fstab() {
	fstab="${IMAGE_ROOTFS}/etc/fstab"
	[ -f "$fstab" ] || bbfatal "Missing rootfs fstab for duo selector"
	head -n 1 "$fstab" | grep -q ' / ext4 ' || bbfatal "Unexpected rootfs fstab for duo selector"
	sed -i '1s|^[^ ]* |PARTUUID=abcd1234-02 |' "$fstab"
}

albox_install_flash_initramfs() {
	[ -f "${ALBOX_FLASH_INITRAMFS}" ] || bbfatal "Missing flash initramfs: ${ALBOX_FLASH_INITRAMFS}"
	install -d ${IMAGE_ROOTFS}/boot
	install -m 0644 "${ALBOX_FLASH_INITRAMFS}" ${IMAGE_ROOTFS}/boot/albox-flash-initramfs.cpio.gz
}

albox_record_build_stamp() {
	stamp="${IMAGE_VERSION_SUFFIX}"
	printf '%s\n' "${stamp#-}" > ${IMAGE_ROOTFS}/etc/albox-build
}
