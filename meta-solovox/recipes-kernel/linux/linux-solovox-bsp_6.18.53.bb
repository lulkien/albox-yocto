SUMMARY = "Ophub Allwinner BSP kernel and H618 Z8Pro device trees"
LICENSE = "CLOSED"
inherit deploy
COMPATIBLE_MACHINE = "^solovox-z8pro$"
# The project ethfix .dtso is superseded by the pinned x98h-100mb DTB below;
# it stays in the layer so this change can be reverted with one recipe edit.
SRC_URI = "https://github.com/ophub/kernel/releases/download/kernel_stable/6.18.53.tar.gz;downloadfilename=6.18.53.tar.gz \
           https://raw.githubusercontent.com/ophub/amlogic-s9xxx-armbian/92b3255e030d19bb1c21f50f3b5a0794ab1155b5/build-armbian/armbian-files/platform-files/allwinner/bootfs/dtb/allwinner/sun50i-h618-x98h-100mb.dtb;downloadfilename=sun50i-h618-x98h-100mb.dtb;name=x98h100mb \
           file://extlinux.conf"
SRC_URI[sha256sum] = "269dd8ded019f829723968a236bac40335dc9488aac8f22cf1afd5b9f3a20bb7"
SRC_URI[x98h100mb.sha256sum] = "9d75d44c390b9b114a779bfffe741f662d9fd116d3014c988daa7e03181ec5ed"

S = "${WORKDIR}"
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
}

do_install() {
	install -d ${D}/boot/dtbs/allwinner ${D}/boot/extlinux ${D}/lib/modules
	install -m 0755 ${WORKDIR}/bsp/boot/vmlinuz-6.18.53-ophub ${D}/boot/vmlinuz-6.18.53-ophub
	cp -r --no-preserve=ownership ${WORKDIR}/bsp/dtbs/. ${D}/boot/dtbs/allwinner/
	install -m 0644 ${WORKDIR}/sun50i-h618-x98h-100mb.dtb ${D}/boot/dtbs/allwinner/sun50i-h618-z8pro-ethfix.dtb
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
