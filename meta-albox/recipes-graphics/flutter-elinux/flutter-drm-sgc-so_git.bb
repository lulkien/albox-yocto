DESCRIPTION = "Flutter Embedder with DRM SGC Backend as shared object (.so)."
CVE_PRODUCT = "flutter_elinux_sgc.so"

require recipes-graphics/flutter-elinux/flutter-elinux.inc

SRC_REPO = "github.com/sg-project/flutter-embedded-linux.git"
SRC_REPO_BRANCH = "dev/sgc"
SRCREV = "c1d4ac6f60f3cf5c020ac3d79f0bce2c6f7c89e7"

DEPENDS += "libdrm virtual/libgbm libsgc-c"

PACKAGECONFIG:remove = "libuv systemd"
RDEPENDS:${PN}:remove = "libuv"

EXTRA_OECMAKE += "-DBUILD_ELINUX_SO=ON -DBACKEND_TYPE=DRM-SGC"

LDFLAGS:append = " -Wl,-rpath,${datadir}/flutter/${FLUTTER_SDK_VERSION}/release/lib"

do_install() {
    install -d ${D}${libdir}
    install -m 0755 ${B}/libflutter_elinux_sgc.so ${D}${libdir}/
    if [ -d ${S}/src/flutter/shell/platform/linux_embedded/public ]; then
        install -d ${D}${includedir}/flutter_elinux
        install -m 0644 ${S}/src/flutter/shell/platform/linux_embedded/public/*.h ${D}${includedir}/flutter_elinux/
    fi
}

SOLIBS = ".so"
FILES_SOLIBSDEV = ""
FILES:${PN} = "${libdir}"
