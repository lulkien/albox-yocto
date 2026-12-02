SUMMARY = "Solovox flash-mode arming tool"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^solovox-z8pro$"

SRC_URI = "file://albox-flash \
           file://albox-flash-lib.sh \
           "

S = "${WORKDIR}"

do_install() {
	install -d ${D}${sbindir}
	install -m 0755 ${WORKDIR}/albox-flash ${D}${sbindir}/albox-flash
	install -m 0755 ${WORKDIR}/albox-flash-lib.sh ${D}${sbindir}/albox-flash-lib.sh
}

FILES:${PN} = "${sbindir}/albox-flash ${sbindir}/albox-flash-lib.sh"
RDEPENDS:${PN} += "albox-common-writer util-linux-blkid util-linux-blockdev util-linux-findmnt"
