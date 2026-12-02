SUMMARY = "Solovox flash-mode RAM boot init"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^solovox-z8pro$"

SRC_URI = "file://init \
           file://albox-flash-lib.sh \
           file://albox-flash-writer.sh \
           "

S = "${WORKDIR}"

do_install() {
	install -d ${D}${sbindir}
	install -m 0755 ${WORKDIR}/init ${D}/init
	install -m 0755 ${WORKDIR}/albox-flash-lib.sh ${D}${sbindir}/albox-flash-lib.sh
	install -m 0755 ${WORKDIR}/albox-flash-writer.sh ${D}${sbindir}/albox-flash-writer.sh
}

FILES:${PN} = "/init ${sbindir}/albox-flash-lib.sh ${sbindir}/albox-flash-writer.sh"
RDEPENDS:${PN} += "albox-common-writer busybox util-linux-blkid util-linux-blockdev"
