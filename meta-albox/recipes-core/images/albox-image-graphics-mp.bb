SUMMARY = "Albox embedded Linux graphics image for mass production"
LICENSE = "MIT"
require recipes-core/images/albox-image-common.inc
require recipes-core/images/albox-image-graphics-common.inc

IMAGE_INSTALL:append:solovox-z8pro = " sgc-examples"
IMAGE_FEATURES += "read-only-rootfs"
IMAGE_FEATURES:remove = "package-management"

FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
ALBOX_MP_SOURCE_DIR := "${THISDIR}/files"
SRC_URI:append = " file://albox-root-mount-policy"

# Append after read_only_rootfs_hook, which rewrites BusyBox's root remount.
ROOTFS_POSTPROCESS_COMMAND:append = " albox_mp_read_only_rootfs;"

albox_mp_read_only_rootfs() {
	root=${IMAGE_ROOTFS}
	inittab="$root/etc/inittab"
	fstab="$root/etc/fstab"
	[ -f "$inittab" ] || bbfatal "MP requires BusyBox inittab"
	[ -f "$fstab" ] || bbfatal "MP requires root fstab"
	[ "$(grep -Fc '::sysinit:/bin/mount -o remount,ro /' "$inittab")" -eq 1 ] || bbfatal "MP BusyBox root remount anchor changed"
	[ "$(grep -Fc '::sysinit:/bin/mount -a' "$inittab")" -eq 1 ] || bbfatal "MP BusyBox mount -a anchor changed"
	sed -i 's|^::sysinit:/bin/mount -o remount,ro /$|::sysinit:/sbin/albox-root-mount-policy|; /::sysinit:\/bin\/mount -a/a ::sysinit:/sbin/albox-root-mount-policy' "$inittab"
	awk 'BEGIN { root=0; data=0 } $2 == "/" { if ($3 != "ext4") exit 1; $4="noauto,ro"; $5=0; $6=0; root++ } $2 == "/mnt/data" { if ($3 != "ext4") exit 1; $4="defaults,noauto,nodev,nosuid"; data++ } { print } END { if (root != 1 || data != 1) exit 1 }' "$fstab" > "$fstab.mp" || bbfatal "MP fstab anchors changed"
	mv "$fstab.mp" "$fstab"
	install -d "$root/sbin" "$root/mnt/data" "$root/mnt/albox-lower" "$root/home" "$root/root" "$root/proc" "$root/sys" "$root/dev/pts"
	install -m 0755 "${ALBOX_MP_SOURCE_DIR}/albox-root-mount-policy" "$root/sbin/albox-root-mount-policy"
	[ ! -f "$root/etc/default/rcS" ] || sed -i 's/^ROOTFS_READ_ONLY=.*/ROOTFS_READ_ONLY=yes/' "$root/etc/default/rcS"
	[ -e "$root/dev/console" ] || mknod -m 600 "$root/dev/console" c 5 1
}
