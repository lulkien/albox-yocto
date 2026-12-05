FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI:append:solovox-z8pro = " file://dropbear-overlay-guard"

do_install:append() {
	install -d ${D}${sysconfdir}/rc5.d
	ln -snf ../init.d/dropbear ${D}${sysconfdir}/rc5.d/S50dropbear
}

FILES:${PN} += "${sysconfdir}/rc5.d/S50dropbear"

do_install:append:solovox-z8pro() {
	patch -d ${D}${sysconfdir}/init.d -p0 < ${WORKDIR}/dropbear-overlay-guard
}
