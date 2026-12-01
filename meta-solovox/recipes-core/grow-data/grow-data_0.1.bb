SUMMARY = "Grow the labeled data partition to fill the card at first boot"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

SRC_URI = "file://grow-data \
           file://mdev.default \
           "

S = "${WORKDIR}"

INITSCRIPT_NAME = "grow-data"
INITSCRIPT_PARAMS = "defaults 06"

do_install() {
	install -d ${D}${sysconfdir}/init.d
	install -m 0755 ${WORKDIR}/grow-data ${D}${sysconfdir}/init.d/grow-data
	install -d ${D}${sysconfdir}/rcS.d
	ln -snf ../init.d/grow-data ${D}${sysconfdir}/rcS.d/S06grow-data
	install -d ${D}${sysconfdir}/default
	install -m 0644 ${WORKDIR}/mdev.default ${D}${sysconfdir}/default/mdev
}

FILES:${PN} += "${sysconfdir}/init.d/grow-data ${sysconfdir}/rcS.d/S06grow-data ${sysconfdir}/default/mdev"
CONFFILES:${PN} = "${sysconfdir}/default/mdev"
