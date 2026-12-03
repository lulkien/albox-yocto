SUMMARY = "Albox full-root overlay early init"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
FILESEXTRAPATHS:prepend := "${THISDIR}/../images/files:"
SRC_URI = "file://albox-mp-init"
S = "${WORKDIR}"
do_install() {
	install -m 0755 ${WORKDIR}/albox-mp-init ${D}/init
}
FILES:${PN} = "/init"
RDEPENDS:${PN} = "busybox"
