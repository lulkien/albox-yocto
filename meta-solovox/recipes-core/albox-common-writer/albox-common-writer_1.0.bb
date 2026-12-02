SUMMARY = "Solovox shared bmap-aware slot writer"
DESCRIPTION = "Shared bmap validation, mapped slot write/read-back and build-stamp checks for albox-flash and albox-upgrade."
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^solovox-z8pro$"

SRC_URI = "file://albox-flash-stream.c \
           file://albox-writer-lib.sh \
           "

S = "${WORKDIR}"

do_compile() {
	${CC} ${CFLAGS} ${LDFLAGS} -Wall -Wextra -Werror ${WORKDIR}/albox-flash-stream.c -o ${B}/albox-flash-stream
}

do_install() {
	install -d ${D}${sbindir}
	install -m 0755 ${WORKDIR}/albox-writer-lib.sh ${D}${sbindir}/albox-writer-lib.sh
	install -m 0755 ${B}/albox-flash-stream ${D}${sbindir}/albox-flash-stream
}

FILES:${PN} = "${sbindir}/albox-writer-lib.sh ${sbindir}/albox-flash-stream"
RDEPENDS:${PN} += "busybox util-linux-blkid util-linux-blockdev"
