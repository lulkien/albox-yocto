SUMMARY = "Albox Wayland compositor proof of concept"
LICENSE = "Unlicense"
LIC_FILES_CHKSUM = "file://LICENSE;md5=d88e9e08385d2a17052dac348bde4bc1"

# Full git-archive of albox-compositor commit
# 6f4714dc4adc98c705e92b1f57ac5272a2c4543d (T723). The build container sees
# only this repository and the upstream GitHub remote is empty.
SRC_URI = "file://albox-compositor-${PV}.tar.gz"
SRC_URI[sha256sum] = "4bdae243a44417dbf9f112c8239da2a8b56f6dc84b17cfaf80b5cddb4c2b9ad5"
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
