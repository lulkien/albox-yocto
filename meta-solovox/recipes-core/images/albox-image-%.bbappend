FILESEXTRAPATHS:prepend:solovox-z8pro := "${THISDIR}/files:"
SRC_URI:append:solovox-z8pro = " file://albox-duo-finalize.sh file://extlinux-duo.conf"
require ${THISDIR}/solovox-image-common.inc
ALBOX_DUO_FILES_DIR = "${@d.getVar('FILESEXTRAPATHS').split(':')[0]}"

# Image recipes skip do_unpack, so stage the helpers in WORKDIR before rootfs.
albox_stage_duo_files() {
	install -m 0755 "${ALBOX_DUO_FILES_DIR}/albox-duo-finalize.sh" "${WORKDIR}/albox-duo-finalize.sh"
	install -m 0644 "${ALBOX_DUO_FILES_DIR}/extlinux-duo.conf" "${WORKDIR}/extlinux-duo.conf"
}
do_rootfs[prefuncs] += "albox_stage_duo_files"
