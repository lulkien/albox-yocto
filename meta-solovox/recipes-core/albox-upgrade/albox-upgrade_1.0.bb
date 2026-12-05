SUMMARY = "Solovox duo online inactive-slot updater"
DESCRIPTION = "Writes the inactive duo rootfs with the shared bmap writer, stages matching boot assets, then switches the selector last."
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^solovox-z8pro$"

SRC_URI = "file://albox-upgrade"

S = "${WORKDIR}"

do_install() {
	install -d ${D}${sbindir}
	install -m 0755 ${WORKDIR}/albox-upgrade ${D}${sbindir}/albox-upgrade
}

FILES:${PN} = "${sbindir}/albox-upgrade"
RDEPENDS:${PN} += "albox-common-writer e2fsprogs-tune2fs util-linux-blkid util-linux-blockdev util-linux-findmnt"
