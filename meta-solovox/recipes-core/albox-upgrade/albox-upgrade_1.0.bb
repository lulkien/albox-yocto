SUMMARY = "Placeholder for the Solovox duo online slot updater"
DESCRIPTION = "Fail-closed stub; T586 replaces it with the albox-upgrade tool."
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
