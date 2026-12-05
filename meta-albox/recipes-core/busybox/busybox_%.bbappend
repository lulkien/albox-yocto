FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

SRC_URI:append = " file://mdev-input-udev-db.sh"

do_install:append() {
	# The distro omits sysvinit, so update-rc.d does not create the coldplug link.
	if [ "${VIRTUAL-RUNTIME_dev_manager}" = "busybox-mdev" ] && [ -x ${D}${sysconfdir}/init.d/mdev ]; then
		install -d ${D}${sysconfdir}/rcS.d
		ln -snf ../init.d/mdev ${D}${sysconfdir}/rcS.d/S04mdev
	fi

	if [ "${VIRTUAL-RUNTIME_dev_manager}" = "busybox-mdev" ]; then
		install -d ${D}${sysconfdir}/mdev
		install -m 0755 ${WORKDIR}/mdev-input-udev-db.sh ${D}${sysconfdir}/mdev/mdev-input-udev-db.sh

		anchor='input/event.* 0:0 0660 @/etc/mdev/find-touchscreen.sh'
		if ! grep -Fqx "$anchor" ${D}${sysconfdir}/mdev.conf; then
			bbfatal "Expected mdev.conf anchor not found: $anchor"
		fi
		sed -i '\|^input/event\.\* 0:0 0660 @/etc/mdev/find-touchscreen\.sh$|i -input/event.* 0:0 0660 */etc/mdev/mdev-input-udev-db.sh' ${D}${sysconfdir}/mdev.conf
	fi
}

FILES:${PN}-mdev:append = " ${sysconfdir}/rcS.d/S04mdev"
