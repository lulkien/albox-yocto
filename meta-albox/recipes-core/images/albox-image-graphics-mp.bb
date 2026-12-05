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
ALBOX_BOOT_PROFILE = "mp"

# T631: intentional default root password (1234), to be replaced by a generated one later
inherit extrausers
EXTRA_USERS_PARAMS = "usermod -p '\$6\$oT5HY/M1IMCeNuPb\$0iXILTNgzSBPqczO0Rvz1tH5JzbCaU9CUlMTLBAZclkceWa7bpuQxlSXgnHlMKvlxIMNpt58Qa0uVluR7Be9l/' root;"

# The shared include installs the overlay profile, root policy, and lower ID.
ROOTFS_POSTPROCESS_COMMAND:append = " albox_mp_install_opkg_guard; albox_mp_disable_dropbear_boot;"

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
