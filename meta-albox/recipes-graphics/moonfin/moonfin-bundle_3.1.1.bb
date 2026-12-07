SUMMARY = "Moonfin Jellyfin/Emby Flutter client bundle for Albox"
DESCRIPTION = "Moonfin 3.1.1 Flutter bundle packaged for opkg and albox-install."
HOMEPAGE = "https://github.com/Moonfin-Client/Moonfin-Core"
LICENSE = "GPL-3.0-only"
LIC_FILES_CHKSUM = "file://LICENSE;md5=1ebbd3e34237af26da5dc08a4e440464"

SRC_URI = " \
    git://github.com/Moonfin-Client/Moonfin-Core.git;protocol=https;branch=main;name=moonfin \
    file://pubspec_stub.patch \
    file://pdfrx_stub/pubspec.yaml;subdir=pdfrx_stub \
    file://pdfrx_stub/lib/pdfrx.dart;subdir=pdfrx_stub/lib \
"
SRCREV_moonfin = "d71d84604fbacfb5f2deb0589b1486cb22f43244"

S = "${WORKDIR}/git"
PV = "3.1.1"

python do_patch:append() {
    import os
    import shutil

    workdir = d.getVar('WORKDIR')
    source = d.getVar('S')
    stub = os.path.join(source, 'pdfrx_stub')
    os.makedirs(os.path.join(stub, 'lib'), exist_ok=True)
    shutil.copy(os.path.join(workdir, 'pdfrx_stub', 'pdfrx_stub', 'pubspec.yaml'),
                os.path.join(stub, 'pubspec.yaml'))
    shutil.copy(os.path.join(workdir, 'pdfrx_stub', 'lib', 'pdfrx_stub', 'lib', 'pdfrx.dart'),
                os.path.join(stub, 'lib', 'pdfrx.dart'))
}

PUBSPEC_APPNAME = "moonfin"
FLUTTER_PREBUILD_CMD = "flutter gen-l10n"
PUBSPEC_IGNORE_LOCKFILE = "1"

ALBOX_APP_NAME = "moonfin"
ALBOX_APP_TITLE = "Moonfin"
ALBOX_FLUTTER_RUNNER = "moonfin-runner"
ALBOX_FLUTTER_RUNNER_PKG = "moonfin-runner"

ALBOX_APP_PREFIX = "/usr/apps"
inherit albox-flutter-app
ALBOX_APP_COMMAND = "${ALBOX_FLUTTER_RUNNER} -b $\{ALBOX_APP_DIR}"
ALBOX_APP_ENV = "HOME=${ALBOX_DATA_DIR} XDG_DATA_HOME=${ALBOX_DATA_DIR} XDG_CONFIG_HOME=${ALBOX_DATA_DIR} XDG_CACHE_HOME=${ALBOX_DATA_DIR}"

RDEPENDS:${PN} += "flutter-engine"

PKG:${PN} = "moonfin"
FILES:${PN} = "${ALBOX_APP_DIR}"

do_install:append() {
    rm -f ${D}${ALBOX_APP_DIR}/lib/libflutter_engine.so
    rm -f ${D}${ALBOX_APP_DIR}/data/icudtl.dat
    cp ${STAGING_DIR_TARGET}${datadir}/flutter/${FLUTTER_SDK_VERSION}/${FLUTTER_RUNTIME_MODE}/data/icudtl.dat \
        ${D}${ALBOX_APP_DIR}/data/icudtl.dat
}
