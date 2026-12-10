SUMMARY = "Solovox Z8Pro infrared keymap and boot-time decoder setup"
LICENSE = "CLOSED"

SRC_URI = " \
    file://solovox-z8pro.toml \
    file://rc_maps.cfg \
    file://ir-keytable \
"

S = "${WORKDIR}"

PACKAGE_ARCH = "${MACHINE_ARCH}"
COMPATIBLE_MACHINE = "solovox-z8pro"

do_install() {
    install -d ${D}${sysconfdir}/rc_keymaps
    install -d ${D}${sysconfdir}/init.d
    install -d ${D}${sysconfdir}/rc5.d
    install -m 0644 ${WORKDIR}/solovox-z8pro.toml ${D}${sysconfdir}/rc_keymaps/solovox-z8pro.toml
    install -m 0644 ${WORKDIR}/rc_maps.cfg ${D}${sysconfdir}/rc_maps.cfg
    install -m 0755 ${WORKDIR}/ir-keytable ${D}${sysconfdir}/init.d/ir-keytable
    ln -s ../init.d/ir-keytable ${D}${sysconfdir}/rc5.d/S80ir-keytable
}

CONFFILES:${PN} = "${sysconfdir}/rc_maps.cfg ${sysconfdir}/rc_keymaps/solovox-z8pro.toml"
FILES:${PN} = "${sysconfdir}/rc_maps.cfg ${sysconfdir}/rc_keymaps/solovox-z8pro.toml ${sysconfdir}/init.d/ir-keytable ${sysconfdir}/rc5.d/S80ir-keytable"
