SUMMARY = "Albox TV-box launcher"
LICENSE = "CLOSED"

SRC_URI = "git://git@github.com/sg-project/albox-launcher.git;protocol=ssh;branch=main;name=launcher;destsuffix=git \
           git://github.com/sg-project/slint.git;protocol=https;nobranch=1;name=slint;destsuffix=slint \
           file://albox-launcher \
           file://0001-scan-user-apps.patch"
SRCREV_launcher = "496649beaf9225e17562b15cd10452f50239ecda"
SRCREV_slint = "6ad7b01768df168db6ae7d2ae76fcdae76db9200"
SRCREV_FORMAT = "launcher_slint"

S = "${WORKDIR}/git"

DEPENDS += "libinput libxkbcommon pkgconfig-native"
RDEPENDS:${PN} += "libinput libxkbcommon simple-graphics-controller"

inherit cargo cargo-update-recipe-crates

require albox-launcher-crates.inc

do_configure:append() {
    sed -i \
        -e 's#slint = { git = "https://github.com/sg-project/slint", rev = "6ad7b01768df168db6ae7d2ae76fcdae76db9200",#slint = { path = "../slint/api/rs/slint",#' \
        -e 's#slint-build = { git = "https://github.com/sg-project/slint", rev = "6ad7b01768df168db6ae7d2ae76fcdae76db9200" }#slint-build = { path = "../slint/api/rs/build" }#' \
        ${S}/Cargo.toml
    sed -i '/^source = "git+https:\/\/github.com\/sg-project\/slint?/d' ${S}/Cargo.lock
}

python __anonymous() {
    postfuncs = (d.getVarFlag("do_configure", "postfuncs") or "").split()
    if "cargo_common_do_patch_paths" in postfuncs:
        postfuncs.remove("cargo_common_do_patch_paths")
    d.setVarFlag("do_configure", "postfuncs", " ".join(postfuncs))
}

do_install:append() {
    install -D -m 0644 ${S}/data/tiles.toml ${D}${datadir}/albox-launcher/tiles.toml
    install -D -m 0755 ${WORKDIR}/albox-launcher ${D}${sysconfdir}/init.d/albox-launcher
    install -d ${D}${sysconfdir}/rc5.d
    ln -s ../init.d/albox-launcher ${D}${sysconfdir}/rc5.d/S91albox-launcher
}

FILES:${PN} += "${datadir}/albox-launcher/tiles.toml ${sysconfdir}/init.d/albox-launcher ${sysconfdir}/rc5.d/S91albox-launcher"
