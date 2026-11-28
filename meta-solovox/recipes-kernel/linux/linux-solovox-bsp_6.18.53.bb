SUMMARY = "Ophub Allwinner BSP kernel and H618 Z8Pro device trees"
LICENSE = "CLOSED"
inherit deploy
COMPATIBLE_MACHINE = "^solovox-z8pro$"
SRC_URI = "https://github.com/ophub/kernel/releases/download/kernel_stable/6.18.53.tar.gz;downloadfilename=6.18.53.tar.gz \
           file://sun50i-h618-z8pro-ethfix.dtso \
           file://extlinux.conf"
SRC_URI[sha256sum] = "269dd8ded019f829723968a236bac40335dc9488aac8f22cf1afd5b9f3a20bb7"

S = "${WORKDIR}"
DEPENDS += "dtc-native"
PROVIDES += "virtual/kernel"
PACKAGES = "${PN}"
RPROVIDES:${PN} += "kernel kernel-base kernel-image kernel-modules"
INHIBIT_PACKAGE_STRIP = "1"
INHIBIT_PACKAGE_DEBUG_SPLIT = "1"
INSANE_SKIP:${PN} += "already-stripped arch ldflags"

do_unpack[cleandirs] += "${WORKDIR}/bsp"

do_compile() {
	mkdir -p ${WORKDIR}/bsp/boot ${WORKDIR}/bsp/dtbs ${WORKDIR}/bsp/modules
	for archive in boot-6.18.53-ophub.tar.gz dtb-allwinner-6.18.53-ophub.tar.gz modules-6.18.53-ophub.tar.gz; do
		[ -f ${WORKDIR}/6.18.53/$archive ] || bbfatal "Missing BSP archive: $archive"
	done
	tar -xzf ${WORKDIR}/6.18.53/boot-6.18.53-ophub.tar.gz -C ${WORKDIR}/bsp/boot
	tar -xzf ${WORKDIR}/6.18.53/dtb-allwinner-6.18.53-ophub.tar.gz -C ${WORKDIR}/bsp/dtbs
	tar -xzf ${WORKDIR}/6.18.53/modules-6.18.53-ophub.tar.gz -C ${WORKDIR}/bsp/modules
	${STAGING_BINDIR_NATIVE}/dtc -@ -I dts -O dtb -o ${WORKDIR}/sun50i-h618-z8pro-ethfix.dtbo ${WORKDIR}/sun50i-h618-z8pro-ethfix.dtso
	base=$(find ${WORKDIR}/bsp/dtbs -name sun50i-h618-x98h.dtb -print -quit)
	[ -n "$base" ] || bbfatal "Vendor H618 X98H DTB missing from BSP archive"
	${STAGING_BINDIR_NATIVE}/fdtoverlay -i "$base" -o ${WORKDIR}/sun50i-h618-z8pro-ethfix.dtb ${WORKDIR}/sun50i-h618-z8pro-ethfix.dtbo
	${STAGING_BINDIR_NATIVE}/dtc -I dtb -O dts ${WORKDIR}/sun50i-h618-z8pro-ethfix.dtb -o ${WORKDIR}/merged.dts
	grep -A4 'ethernet-phy@1' ${WORKDIR}/merged.dts | grep -q 'reg = <0x00>' || bbfatal "Z8Pro Ethernet PHY overlay did not set MDIO address 0"
}

do_install() {
	install -d ${D}/boot/dtbs/allwinner ${D}/boot/extlinux ${D}/lib/modules
	install -m 0755 ${WORKDIR}/bsp/boot/vmlinuz-6.18.53-ophub ${D}/boot/vmlinuz-6.18.53-ophub
	cp -r --no-preserve=ownership ${WORKDIR}/bsp/dtbs/. ${D}/boot/dtbs/allwinner/
	install -m 0644 ${WORKDIR}/sun50i-h618-z8pro-ethfix.dtb ${D}/boot/dtbs/allwinner/
	install -m 0644 ${WORKDIR}/extlinux.conf ${D}/boot/extlinux/extlinux.conf
	cp -r --no-preserve=ownership ${WORKDIR}/bsp/modules/6.18.53-ophub ${D}/lib/modules/
	for link in build source; do
		if [ -L ${D}/lib/modules/6.18.53-ophub/$link ] && [ ! -e ${D}/lib/modules/6.18.53-ophub/$link ]; then
			rm -f ${D}/lib/modules/6.18.53-ophub/$link
		fi
	done
}

do_deploy() {
	install -Dm0755 ${D}/boot/vmlinuz-6.18.53-ophub ${DEPLOYDIR}/Image
	install -Dm0644 ${D}/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb ${DEPLOYDIR}/sun50i-h618-z8pro-ethfix.dtb
}
addtask deploy after do_install before do_build

FILES:${PN} = "/boot /lib/modules"
