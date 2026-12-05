DESCRIPTION = "Flutter Embedder with DRM SGC Backend."
CVE_PRODUCT = "flutter-drm-sgc-backend"

require recipes-graphics/flutter-elinux/flutter-elinux.inc

SRC_REPO = "github.com/sg-project/flutter-embedded-linux.git"
SRC_REPO_BRANCH = "dev/sgc"
SRCREV = "c1d4ac6f60f3cf5c020ac3d79f0bce2c6f7c89e7"

DEPENDS += "libdrm virtual/libgbm libsgc-c"

PACKAGECONFIG:remove = "libuv systemd"
RDEPENDS:${PN}:remove = "libuv"

LDFLAGS:append = " -Wl,-rpath,${datadir}/flutter/${FLUTTER_SDK_VERSION}/release/lib"

do_install() {
    install -D -m 0755 ${B}/flutter-drm-sgc-backend \
        ${D}${bindir}/flutter-drm-sgc-backend
}

FILES:${PN} = "${bindir}"
