# Extract the fixed-size root partition from the final Solovox single-layout
# WIC image. The disk ID class patches the WIC first; this class never writes the WIC.
IMAGE_TYPEDEP:rootfs = "wic"
ALBOX_P1_SECTORS = "${@int(d.getVar('ALBOX_SLOT_SIZE_BYTES')) // 512}"

IMAGE_CMD:rootfs () {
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
}
