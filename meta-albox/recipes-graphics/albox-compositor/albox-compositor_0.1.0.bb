SUMMARY = "Albox Wayland compositor proof of concept"
LICENSE = "Unlicense"
LIC_FILES_CHKSUM = "file://LICENSE;md5=d88e9e08385d2a17052dac348bde4bc1"

# Full git-archive of albox-compositor commit
# ff91b5ac2e2f5e6a4269ced0e8e9156944334cdc (T723). The build container sees
# only this repository and the upstream GitHub remote is empty.
SRC_URI = "file://albox-compositor-${PV}.tar.gz"
SRC_URI[sha256sum] = "af2149656350389e438d23bcef936f85681df4a3e8bba10690a2d778c005b145"
S = "${WORKDIR}/albox-compositor-${PV}"

inherit cargo pkgconfig cargo-update-recipe-crates

require albox-compositor-crates.inc

DEPENDS += "seatd libinput libdrm virtual/libgbm virtual/egl virtual/libgles2 wayland libxkbcommon"

CARGO_BUILD_FLAGS:append = " -p albox-compositor --no-default-features --features drm"

do_configure:append() {
    if [ -f ${S}/.cargo/config.toml ]; then
        sed -i '/^\[target\.aarch64-unknown-linux-musl\]/,/^\[/{ /^linker = /d; }' ${S}/.cargo/config.toml
    fi
}

do_install:append() {
    install -d ${D}${bindir}
    install -m 0755 ${B}/target/${TARGET_SYS}/release/albox-compositor ${D}${bindir}/albox-compositor
}

BBCLASSEXTEND = "native"
