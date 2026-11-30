SUMMARY = "Albox embedded Linux graphics image for mass production"
LICENSE = "MIT"
require recipes-core/images/albox-image-common.inc
require recipes-core/images/albox-image-graphics-common.inc

IMAGE_INSTALL:append:solovox-z8pro = " sgc-examples"
IMAGE_FEATURES += "read-only-rootfs overlayfs-etc"
IMAGE_FEATURES:remove = "package-management"

# Bump this token for every MP p1 release. It identifies the configuration
# schema represented by the lower /etc; it is deliberately explicit rather
# than inferred from DISTRO_VERSION.
ALBOX_MP_GENERATION = "1"

# The kernel has no initramfs, so it cannot resolve a filesystem LABEL for /
# while mounting the root filesystem. Keep the stable PARTUUID for root there.
OVERLAYFS_ETC_MOUNT_POINT = "/etc"
OVERLAYFS_ETC_FSTYPE = "ext4"
# The preinit resolves the persistent partition by its filesystem label.
OVERLAYFS_ETC_DEVICE = "/dev/disk/by-label/data"
OVERLAYFS_ETC_CREATE_MOUNT_DIRS = "0"
OVERLAYFS_ETC_INIT_TEMPLATE = "${THISDIR}/files/overlayfs-etc-preinit.sh.in"

FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI:append = " file://overlayfs-etc-preinit.sh.in"

ROOTFS_POSTPROCESS_COMMAND:append = " albox_mp_read_only_rootfs;"

albox_mp_read_only_rootfs() {
	if [ -z "${ALBOX_MP_GENERATION}" ]; then
		bbfatal "ALBOX_MP_GENERATION must be set for MP images"
	fi
	case "${ALBOX_MP_GENERATION}" in
		*[!A-Za-z0-9._-]*|"") bbfatal "ALBOX_MP_GENERATION must be a safe token" ;;
	esac
	install -d ${IMAGE_ROOTFS}${sysconfdir}
	printf '%s\n' "${ALBOX_MP_GENERATION}" > ${IMAGE_ROOTFS}${sysconfdir}/albox-mp-generation
	install -d ${IMAGE_ROOTFS}/home ${IMAGE_ROOTFS}/root
	chmod 755 ${IMAGE_ROOTFS}/home
	chmod 700 ${IMAGE_ROOTFS}/root
	# The class template is mode 1: this wrapper runs before BusyBox init.
	install -d ${IMAGE_ROOTFS}${sysconfdir}/default
	if [ -f ${IMAGE_ROOTFS}${sysconfdir}/fstab ]; then
		sed -i '1s|^[^ ]* / ext4 .*|LABEL=rootfs / ext4 ro,noatime,errors=remount-ro 0 0|' ${IMAGE_ROOTFS}${sysconfdir}/fstab
	fi
	if [ -f ${IMAGE_ROOTFS}${sysconfdir}/default/rcS ]; then
		sed -i 's/^ROOTFS_READ_ONLY=.*/ROOTFS_READ_ONLY=yes/' ${IMAGE_ROOTFS}${sysconfdir}/default/rcS
	fi
	install -d ${IMAGE_ROOTFS}/proc ${IMAGE_ROOTFS}/sys ${IMAGE_ROOTFS}/dev/pts ${IMAGE_ROOTFS}/mnt/data
	if [ ! -e ${IMAGE_ROOTFS}/dev/console ]; then
		mknod -m 600 ${IMAGE_ROOTFS}/dev/console c 5 1
	fi
	rm -rf ${IMAGE_ROOTFS}/tmp
	ln -s ../var/volatile/tmp ${IMAGE_ROOTFS}/tmp
	# Preserve the BSP's extlinux content while changing only the root mode.
	if [ -f ${IMAGE_ROOTFS}/boot/extlinux/extlinux.conf ]; then
		sed -i '/^[[:space:]]*APPEND[[:space:]]/s/ rw / ro /' ${IMAGE_ROOTFS}/boot/extlinux/extlinux.conf
	fi
}
