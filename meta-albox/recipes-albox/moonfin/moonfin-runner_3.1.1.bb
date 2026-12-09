SUMMARY = "Moonfin Flutter runner with libmpv media_kit_video backend"
DESCRIPTION = "SGC DRM Flutter runner for Moonfin with a libmpv texture plugin."
LICENSE = "BSD-3-Clause"
LIC_FILES_CHKSUM = "file://LICENSE;md5=d45359c88eb146940e4bede4f08c821a"

require recipes-graphics/flutter-elinux/flutter-elinux.inc

SRC_URI += " \
    file://LICENSE \
    file://main.cc \
    file://flutter_window.h \
    file://flutter_window.cc \
    file://command_options.h \
    file://bundle_path.h \
    file://flutter_embedder_options.h \
    file://moonfin_video_plugin.h \
    file://moonfin_video_plugin.cc \
    file://generated_plugin_registrant.h \
    file://generated_plugin_registrant.cc \
    file://generated_plugins.cmake \
    file://user_config.cmake \
    file://user_build.cmake \
"

SRCREV = "c1d4ac6f60f3cf5c020ac3d79f0bce2c6f7c89e7"
SRC_REPO = "github.com/sg-project/flutter-embedded-linux.git"
SRC_REPO_BRANCH = "dev/sgc"

DEPENDS += "libdrm virtual/libgbm libsgc-c mpv alsa-lib sqlite3"

PACKAGECONFIG:remove = "libuv systemd"
RDEPENDS:${PN}:remove = "libuv"
RDEPENDS:${PN} += "mpv alsa-lib sqlite3 ${FLUTTER_ENGINE_PACKAGE}"

EXTRA_OECMAKE += "-D USER_PROJECT_PATH=${WORKDIR}/moonfin-runner"
LDFLAGS:append = " -Wl,-rpath,${datadir}/flutter/${FLUTTER_SDK_VERSION}/release/lib"

do_configure:prepend() {
    install -d ${WORKDIR}/moonfin-runner/cmake ${WORKDIR}/moonfin-runner/flutter
    install -m 0644 ${WORKDIR}/main.cc ${WORKDIR}/flutter_window.h ${WORKDIR}/flutter_window.cc \
        ${WORKDIR}/command_options.h ${WORKDIR}/bundle_path.h ${WORKDIR}/flutter_embedder_options.h \
        ${WORKDIR}/moonfin_video_plugin.h ${WORKDIR}/moonfin_video_plugin.cc \
        ${WORKDIR}/moonfin-runner
    install -m 0644 ${WORKDIR}/generated_plugin_registrant.h \
        ${WORKDIR}/generated_plugin_registrant.cc ${WORKDIR}/generated_plugins.cmake \
        ${WORKDIR}/moonfin-runner/flutter
    install -m 0644 ${WORKDIR}/user_config.cmake ${WORKDIR}/user_build.cmake \
        ${WORKDIR}/moonfin-runner/cmake
}

do_install() {
    install -D -m 0755 ${B}/moonfin-runner ${D}${bindir}/moonfin-runner
}

FILES:${PN} = "${bindir}"
