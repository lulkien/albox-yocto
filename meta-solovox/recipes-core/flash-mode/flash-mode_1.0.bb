SUMMARY = "Solovox flash-mode RAM boot init"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^solovox-z8pro$"

SRC_URI = "file://init \
           file://albox-flash-lib.sh \
           file://albox-flash-writer.sh \
           file://albox-flash-stream.c \
           "

S = "${WORKDIR}"

do_compile() {
	${CC} ${CFLAGS} ${LDFLAGS} -Wall -Wextra -Werror ${WORKDIR}/albox-flash-stream.c -o ${B}/albox-flash-stream
}

do_install() {
	install -d ${D}${sbindir}
	install -m 0755 ${WORKDIR}/init ${D}/init
	install -m 0755 ${WORKDIR}/albox-flash-lib.sh ${D}${sbindir}/albox-flash-lib.sh
	install -m 0755 ${WORKDIR}/albox-flash-writer.sh ${D}${sbindir}/albox-flash-writer.sh
	install -m 0755 ${B}/albox-flash-stream ${D}${sbindir}/albox-flash-stream
}

FILES:${PN} = "/init ${sbindir}/albox-flash-lib.sh ${sbindir}/albox-flash-writer.sh ${sbindir}/albox-flash-stream"
RDEPENDS:${PN} += "busybox util-linux-blkid util-linux-blockdev"
