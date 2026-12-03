SUMMARY = "Albox full-root overlay early init"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
FILESEXTRAPATHS:prepend := "${THISDIR}/../images/files:"
SRC_URI = "file://albox-mp-init file://albox-mp-overlay-state"
S = "${WORKDIR}"
do_install() {
	install -d ${D}/sbin
	install -m 0755 ${WORKDIR}/albox-mp-init ${D}/init
	install -m 0755 ${WORKDIR}/albox-mp-overlay-state ${D}/sbin/albox-mp-overlay-state
}
FILES:${PN} = "/init /sbin/albox-mp-overlay-state"
RDEPENDS:${PN} = "busybox"
