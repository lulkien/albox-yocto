SUMMARY = "C ABI for libsgc (static archive and headers)"
LICENSE = "Unlicense"
LIC_FILES_CHKSUM = "file://server/LICENSE;md5=a6028b38b434d00beb5fdbe6eb24504b"

SRC_URI = "git://github.com/sg-project/simple-graphics.git;protocol=https;branch=main"
SRCREV = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be"

S = "${WORKDIR}/git"
CARGO_BUILD_FLAGS:append = " -p libsgc-c"

inherit cargo cargo-update-recipe-crates

require libsgc-c-crates.inc

# The upstream standalone musl linker name is not the Yocto cross linker.
do_configure:append() {
    sed -i '/^\[target\.aarch64-unknown-linux-musl\]/,/^\[/{ /^linker = /d; }' ${S}/.cargo/config.toml
}

do_install() {
    install -d ${D}${libdir} ${D}${includedir} ${D}${libdir}/pkgconfig
    install -m 0644 ${B}/target/${RUST_HOST_SYS}/release/libsgc.a ${D}${libdir}/libsgc.a
    install -m 0644 ${S}/crates/libsgc-c/include/libsgc.h ${D}${includedir}/libsgc.h
    install -m 0644 ${S}/crates/libsgc-c/include/sgc.hpp ${D}${includedir}/sgc.hpp
    cat > ${D}${libdir}/pkgconfig/libsgc.pc <<EOF
prefix=${prefix}
exec_prefix=${exec_prefix}
libdir=${libdir}
includedir=${includedir}

Name: libsgc
Description: C ABI for libsgc
Version: ${PV}
Libs: -L\${libdir} -lsgc -lpthread -ldl -lm
Cflags: -I\${includedir}
EOF
}

ALLOW_EMPTY:${PN} = "1"
