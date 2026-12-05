SUMMARY = "Albox embedded Linux graphics image for mass production"
LICENSE = "MIT"
require recipes-core/images/albox-image-common.inc
require recipes-core/images/albox-image-graphics-common.inc

# T629: SSH for bring-up; revisit before release
IMAGE_INSTALL:append:solovox-z8pro = " sgc-examples update-rc.d base-passwd shadow ${VIRTUAL-RUNTIME_update-alternatives} dropbear"
IMAGE_FEATURES += "read-only-rootfs package-management"
ROOTFS_RO_UNNEEDED = ""
ALBOX_MP_APP_FEED_URI ??= "http://10.21.50.2:8081/mp-apps"
PACKAGE_FEED_URIS = "${ALBOX_MP_APP_FEED_URI}"

FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
ALBOX_MP_SOURCE_DIR := "${THISDIR}/files"
ALBOX_MP_ID_SLOT = "${@'duo' if d.getVar('ALBOX_ROOTFS_LAYOUT') == 'duo' else 'single'}"
SRC_URI:append = " file://albox-root-mount-policy file://albox-mp-lower-id.py file://albox-mp-reset file://albox-mp-opkg"

# T631: intentional default root password (1234), to be replaced by a generated one later
inherit extrausers
EXTRA_USERS_PARAMS = "usermod -p '\$6\$oT5HY/M1IMCeNuPb\$0iXILTNgzSBPqczO0Rvz1tH5JzbCaU9CUlMTLBAZclkceWa7bpuQxlSXgnHlMKvlxIMNpt58Qa0uVluR7Be9l/' root;"

# Append after read_only_rootfs_hook, which rewrites BusyBox's root remount.
ROOTFS_POSTPROCESS_COMMAND:append = " albox_mp_read_only_rootfs; albox_mp_install_opkg_guard; albox_mp_disable_dropbear_boot;"

# image.bbclass appends reproducible_final_image_task during inherit, so this
# helper runs after the final mtime pass; mtime is excluded from the ID digest.
IMAGE_PREPROCESS_COMMAND:append = " albox_mp_write_lower_id;"
do_image[file-checksums] += "${ALBOX_MP_SOURCE_DIR}/albox-mp-lower-id.py:True"

albox_mp_write_lower_id() {
	helper="${ALBOX_MP_SOURCE_DIR}/albox-mp-lower-id.py"
	id=$(python3 "$helper" "${IMAGE_ROOTFS}" "${ALBOX_MP_ID_SLOT}") || bbfatal "MP lower ID hash failed"
	printf '%s\n' "$id" > "${IMAGE_ROOTFS}/etc/albox-mp-lower-id" || bbfatal "Cannot write MP lower ID"
	if [ -n "$REPRODUCIBLE_TIMESTAMP_ROOTFS" ]; then
		touch -h --date=@"$REPRODUCIBLE_TIMESTAMP_ROOTFS" "${IMAGE_ROOTFS}/etc/albox-mp-lower-id"
	fi
}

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
	install -d "$root/sbin" "$root/mnt/data" "$root/mnt/albox-lower" "$root/home" "$root/root" "$root/proc" "$root/sys" "$root/dev/pts" "$root/run"
	ln -snf /run/resolv.conf "$root/etc/resolv.conf"
	install -m 0755 "${ALBOX_MP_SOURCE_DIR}/albox-root-mount-policy" "$root/sbin/albox-root-mount-policy"
	install -m 0755 "${ALBOX_MP_SOURCE_DIR}/albox-mp-reset" "$root/sbin/albox-mp-reset"
	[ ! -f "$root/etc/default/rcS" ] || sed -i 's/^ROOTFS_READ_ONLY=.*/ROOTFS_READ_ONLY=yes/' "$root/etc/default/rcS"
	[ -e "$root/dev/console" ] || mknod -m 600 "$root/dev/console" c 5 1
}

albox_mp_install_opkg_guard() {
	root=${IMAGE_ROOTFS}
	wrapper="$root/usr/bin/opkg"
	real="$root/usr/libexec/albox-mp/opkg"
	[ -f "$wrapper" ] || bbfatal "MP opkg binary missing"
	install -d "$root/usr/libexec/albox-mp"
	mv "$wrapper" "$real"
	install -m 0755 "${ALBOX_MP_SOURCE_DIR}/albox-mp-opkg" "$wrapper"
}

albox_mp_disable_dropbear_boot() {
	rm -f "${IMAGE_ROOTFS}"/etc/rc*.d/*dropbear*
}
