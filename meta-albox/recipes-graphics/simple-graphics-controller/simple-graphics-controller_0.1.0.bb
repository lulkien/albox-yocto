SUMMARY = "Solovox display and input lease service"
LICENSE = "Unlicense"
LIC_FILES_CHKSUM = "file://LICENSE;md5=a6028b38b434d00beb5fdbe6eb24504b"
SRC_URI = "git://github.com/sgc-project/simple-graphics-controller.git;protocol=https;branch=master;name=controller \
           git://github.com/sgc-project/simple-graphics-protocol.git;protocol=https;branch=master;name=simple-graphics-protocol;destsuffix=simple-graphics-protocol \
           file://simple-graphics-controller"
SRCREV_controller = "8a4562a02b7fd3b5a9595e1cbf68b3a8f6a27a02"
SRCREV_simple-graphics-protocol = "2ed4c588a7e8a9113fa6e0830b3c54af4e747f5c"
SRCREV_FORMAT = "controller_protocol"

# The upstream standalone musl linker name is not the Yocto cross linker.
do_configure:append() {
    sed -i '/^\[target\.aarch64-unknown-linux-musl\]/,/^\[/{ /^linker = /d; }' ${S}/.cargo/config.toml
}
S = "${WORKDIR}/git"

inherit cargo cargo-update-recipe-crates

require simple-graphics-controller-crates.inc

do_install:append() {
    install -D -m 0755 ${WORKDIR}/simple-graphics-controller ${D}${sysconfdir}/init.d/simple-graphics-controller
    install -d ${D}${sysconfdir}/rc5.d
    ln -s ../init.d/simple-graphics-controller ${D}${sysconfdir}/rc5.d/S90simple-graphics-controller
}

FILES:${PN} += "${sysconfdir}/init.d/simple-graphics-controller ${sysconfdir}/rc5.d/S90simple-graphics-controller"
