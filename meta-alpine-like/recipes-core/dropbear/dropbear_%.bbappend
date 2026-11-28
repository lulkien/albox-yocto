FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

do_install:append() {
	install -d ${D}${sysconfdir}/rc5.d
	ln -snf ../init.d/dropbear ${D}${sysconfdir}/rc5.d/S50dropbear
}

FILES:${PN} += "${sysconfdir}/rc5.d/S50dropbear"
