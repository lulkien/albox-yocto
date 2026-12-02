# Extract the fixed-size root partition from the final Solovox WIC image.
# The disk ID class patches the WIC first; this class never writes the WIC.
# In single layout p1 is the rootfs. In duo layout p2 is rootfs-A and p1 is
# the shared boot partition finalized by the disk ID class.
IMAGE_TYPEDEP:rootfs = "wic"
ALBOX_P1_SECTORS = "${@int(d.getVar('ALBOX_SLOT_SIZE_BYTES')) // 512}"
ALBOX_DUO_A_START_MIB = "${@1 + int(d.getVar('ALBOX_DUO_BOOT_SIZE_MIB'))}"
ALBOX_DUO_A_START_SECTORS = "${@(1 + int(d.getVar('ALBOX_DUO_BOOT_SIZE_MIB'))) * 2048}"

albox_extract_duo_rootfs() {
	wic="${IMGDEPLOYDIR}/${IMAGE_NAME}.wic"
	out="${IMGDEPLOYDIR}/${IMAGE_NAME}.rootfs"

	[ -f "$wic" ] || bbfatal "Missing WIC image: $wic"

	mbr=$(python3 -c 'import os,struct,sys; f=open(sys.argv[1],"rb"); f.seek(446+16); e=f.read(16); a,n=struct.unpack_from("<II",e,8); print(e[0],e[4],a,n,os.path.getsize(sys.argv[1]),(a+n)*512)' "$wic")
	read -r status ptype start sectors wic_size p2_end <<EOF
$mbr
EOF

	[ "$status" = "0" ] || bbfatal "p2 is active (MBR status $status)"
	[ "$ptype" = "131" ] || bbfatal "p2 type is not 0x83 (MBR type $ptype)"
	[ "$start" -eq ${ALBOX_DUO_A_START_SECTORS} ] || bbfatal "Unexpected p2 start LBA: $start"
	[ "$sectors" -eq ${ALBOX_P1_SECTORS} ] || bbfatal "Unexpected p2 sector count: $sectors"
	[ "$wic_size" -ge "$p2_end" ] || bbfatal "WIC is too small to contain p2: $wic_size < $p2_end"

	rm -f "$out"
	dd if="$wic" of="$out" bs=1M skip=${ALBOX_DUO_A_START_MIB} count=${ALBOX_SLOT_SIZE_MIB} conv=sparse status=none
	out_size=$(stat -c %s "$out")
	[ "$out_size" -eq ${ALBOX_SLOT_SIZE_BYTES} ] || bbfatal "Short p2 image extraction: $out_size"
}

IMAGE_CMD:rootfs () {
	if [ "${ALBOX_ROOTFS_LAYOUT}" = "duo" ]; then
		albox_extract_duo_rootfs
	else
		wic="${IMGDEPLOYDIR}/${IMAGE_NAME}.wic"
		out="${IMGDEPLOYDIR}/${IMAGE_NAME}.rootfs"

		[ -f "$wic" ] || bbfatal "Missing WIC image: $wic"

		mbr=$(python3 -c 'import os,struct,sys; f=open(sys.argv[1],"rb"); f.seek(446); e=f.read(16); a,n=struct.unpack_from("<II",e,8); print(e[0],e[4],a,n,os.path.getsize(sys.argv[1]),(a+n)*512)' "$wic")
		read -r status ptype start sectors wic_size p1_end <<EOF
$mbr
EOF

		[ "$status" = "128" ] || bbfatal "p1 is not active (MBR status $status)"
		[ "$ptype" = "131" ] || bbfatal "p1 type is not 0x83 (MBR type $ptype)"
		[ "$start" -eq 2048 ] || bbfatal "Unexpected p1 start LBA: $start"
		[ "$sectors" -eq ${ALBOX_P1_SECTORS} ] || bbfatal "Unexpected p1 sector count: $sectors"
		[ "$wic_size" -ge "$p1_end" ] || bbfatal "WIC is too small to contain p1: $wic_size < $p1_end"

		rm -f "$out"
		dd if="$wic" of="$out" bs=1M skip=1 count=${ALBOX_SLOT_SIZE_MIB} conv=sparse status=none
		out_size=$(stat -c %s "$out")
		[ "$out_size" -eq ${ALBOX_SLOT_SIZE_BYTES} ] || bbfatal "Short p1 image extraction: $out_size"
	fi
}
