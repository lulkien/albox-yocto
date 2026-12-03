SUMMARY = "Solovox root and data discovery for MP initramfs"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^solovox-z8pro$"
FILESEXTRAPATHS:prepend := "${THISDIR}/../images/files/mp-initramfs:"
SRC_URI = "file://discover-root"
S = "${WORKDIR}"
do_install() {
	install -d ${D}${sbindir}
	install -m 0755 ${WORKDIR}/discover-root ${D}${sbindir}/discover-root
}
FILES:${PN} = "${sbindir}/discover-root"
RDEPENDS:${PN} = "util-linux-blkid"
