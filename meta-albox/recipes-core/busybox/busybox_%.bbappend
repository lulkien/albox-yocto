FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

do_install:append() {
	# The distro omits sysvinit, so update-rc.d does not create the coldplug link.
	if [ "${VIRTUAL-RUNTIME_dev_manager}" = "busybox-mdev" ] && [ -x ${D}${sysconfdir}/init.d/mdev ]; then
		install -d ${D}${sysconfdir}/rcS.d
		ln -snf ../init.d/mdev ${D}${sysconfdir}/rcS.d/S04mdev
	fi
}

FILES:${PN}-mdev:append = " ${sysconfdir}/rcS.d/S04mdev"
