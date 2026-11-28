FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

do_install:append() {
	install -d ${D}${sysconfdir}/rcS.d
	ln -snf ../init.d/networking ${D}${sysconfdir}/rcS.d/S40networking
}

FILES:${PN} += "${sysconfdir}/rcS.d/S40networking"
