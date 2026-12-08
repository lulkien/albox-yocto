SUMMARY = "Albox TV-box launcher"
LICENSE = "CLOSED"

SRC_URI = "git://git@github.com/sg-project/albox-launcher.git;protocol=ssh;branch=main;name=launcher;destsuffix=git \
           git://github.com/sg-project/slint.git;protocol=https;nobranch=1;name=slint;destsuffix=slint \
           file://albox-launcher"
SRCREV_launcher = "a0f20dc37ea1fdb4e75f541beedb3236e3371778"
# TODO(T704): re-pin to 6efbc77e4c6df519f8e27781cbe7ad4faa805462 once it is pushed to sg-project/albox-launcher main.
SRCREV_slint = "6ad7b01768df168db6ae7d2ae76fcdae76db9200"
SRCREV_FORMAT = "launcher_slint"

S = "${WORKDIR}/git"

PACKAGECONFIG ??= "software"
PACKAGECONFIG[software] = "--features renderer-software,,,"
PACKAGECONFIG[femtovg] = "--features renderer-femtovg,,libdrm virtual/libgbm virtual/egl virtual/libgles2,libdrm libgbm libegl-mesa libgles2-mesa mesa-megadriver"
CARGO_BUILD_FLAGS:append = " --no-default-features"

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

    pc = (d.getVar("PACKAGECONFIG") or "").split()
    renderers = [x for x in ("software", "femtovg") if x in pc]
    if len(renderers) != 1:
        bb.fatal("albox-launcher PACKAGECONFIG must enable exactly one of 'software' or 'femtovg', got: %s" % (" ".join(pc) or "<empty>"))
}

do_install:append() {
    install -D -m 0644 ${S}/data/tiles.toml ${D}${datadir}/albox-launcher/tiles.toml
    install -D -m 0755 ${WORKDIR}/albox-launcher ${D}${sysconfdir}/init.d/albox-launcher
    install -d ${D}${sysconfdir}/rc5.d
    ln -s ../init.d/albox-launcher ${D}${sysconfdir}/rc5.d/S91albox-launcher
}

FILES:${PN} += "${datadir}/albox-launcher/tiles.toml ${sysconfdir}/init.d/albox-launcher ${sysconfdir}/rc5.d/S91albox-launcher"
