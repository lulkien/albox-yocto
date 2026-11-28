SUMMARY = "Prebuilt Allwinner H618 U-Boot for the Solovox Z8Pro"
LICENSE = "CLOSED"
inherit deploy
COMPATIBLE_MACHINE = "^solovox-z8pro$"
SRC_URI = "https://raw.githubusercontent.com/ophub/u-boot/main/u-boot/allwinner/x98h/u-boot-sunxi-with-spl.bin;downloadfilename=u-boot-sunxi-with-spl.bin"
SRC_URI[sha256sum] = "4c6afa2ef90610318dbd4f9a201a432610eb0eb025afd06e8d7bf69c17309e96"

S = "${WORKDIR}"
PROVIDES += "virtual/bootloader"
PACKAGES = "${PN}"
ALLOW_EMPTY:${PN} = "1"

do_compile[noexec] = "1"
do_install[noexec] = "1"

do_deploy() {
	install -Dm0644 ${WORKDIR}/u-boot-sunxi-with-spl.bin ${DEPLOYDIR}/u-boot-sunxi-with-spl.bin
}
addtask deploy after do_install before do_build
