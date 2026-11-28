SUMMARY = "Solovox Z8Pro runtime configuration"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
SRC_URI = "file://interfaces file://dropbear.default file://fstab"

S = "${WORKDIR}"

do_install() {
	install -Dm0644 ${WORKDIR}/interfaces ${D}${sysconfdir}/network/interfaces
	install -Dm0644 ${WORKDIR}/dropbear.default ${D}${sysconfdir}/default/dropbear
	install -Dm0644 ${WORKDIR}/fstab ${D}${sysconfdir}/fstab
	printf 'solovox\n' > ${D}${sysconfdir}/hostname
}

FILES:${PN} = "${sysconfdir}/network/interfaces ${sysconfdir}/default/dropbear ${sysconfdir}/fstab ${sysconfdir}/hostname"
