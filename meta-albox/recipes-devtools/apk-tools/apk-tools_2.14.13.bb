SUMMARY = "Alpine Package Keeper (apk-tools)"
HOMEPAGE = "https://gitlab.alpinelinux.org/alpine/apk-tools"
LICENSE = "GPL-2.0-only"
LIC_FILES_CHKSUM = "file://LICENSE;md5=5430828348d2cf7d4b5e8395f774a68e"

DEPENDS = "openssl zlib"

inherit pkgconfig

SRC_URI = "git://gitlab.alpinelinux.org/alpine/apk-tools.git;protocol=https;branch=2.14-stable"
SRCREV = "179aba9f22c2e22d45b21bd68e9478fe06d8896a"

S = "${WORKDIR}/git"

EXTRA_OEMAKE = " \
    CC='${CC}' \
    AR='${AR}' \
    LD='${LD}' \
    PKG_CONFIG='pkg-config' \
    CFLAGS='${CFLAGS}' \
    LDFLAGS='${LDFLAGS}' \
    LUA=no \
    FULL_VERSION='${PV}' \
    SBINDIR='${base_sbindir}' \
    LIBDIR='${base_libdir}' \
    INCLUDEDIR='${includedir}' \
    PKGCONFIGDIR='${libdir}/pkgconfig' \
    DOCDIR='${docdir}' \
"

do_compile() {
    oe_runmake compile
}

do_install() {
    install -d ${D}${base_sbindir} ${D}${base_libdir} ${D}${includedir}/apk
    install -d ${D}${libdir}/pkgconfig ${D}${sysconfdir}/apk/keys
    install -d ${D}${localstatedir}/cache/apk ${D}/lib/apk/db

    install -m 0755 ${S}/src/apk ${D}${base_sbindir}/apk
    install -m 0755 ${S}/src/libapk.so.* ${D}${base_libdir}/
    ln -s libapk.so.2.14.10 ${D}${base_libdir}/libapk.so
    install -m 0644 ${S}/src/libapk.a ${D}${base_libdir}/
    install -m 0644 ${S}/src/*.h ${D}${includedir}/apk/
    install -m 0644 ${S}/src/apk.pc ${D}${libdir}/pkgconfig/apk.pc

    install -m 0644 /dev/null ${D}/lib/apk/db/installed
    install -m 0644 /dev/null ${D}/lib/apk/db/triggers
    install -m 0644 /dev/null ${D}${sysconfdir}/apk/world
}

FILES:${PN} += "${sysconfdir}/apk ${localstatedir}/cache/apk /lib/apk"
