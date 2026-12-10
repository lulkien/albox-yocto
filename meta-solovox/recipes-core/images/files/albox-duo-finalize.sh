#!/bin/sh
# Build-time finalization of the Solovox duo disk. Runs outside the target
# rootfs with native e2fsprogs and bmaptool; it never touches a live card.
set -eu

fail() {
	echo "duo-finalize: $*" >&2
	exit 1
}

disk_id=abcd1234

check_wic() {
	wic=$1
	boot_mib=$2
	slot_mib=$3
	data_mib=$4
	[ -f "$wic" ] || fail "missing WIC: $wic"
	python3 - "$wic" "$disk_id" "$boot_mib" "$slot_mib" "$data_mib" <<'PY'
import struct
import sys

path, disk_id, boot_mib, slot_mib, data_mib = sys.argv[1:]
boot_mib, slot_mib, data_mib = int(boot_mib), int(slot_mib), int(data_mib)
with open(path, "rb") as source:
    source.seek(440)
    actual_id = "%08x" % struct.unpack("<I", source.read(4))[0]
    if actual_id != disk_id:
        raise SystemExit("duo-finalize: MBR ID %s, expected %s" % (actual_id, disk_id))
    source.seek(446)
    entries = []
    for _ in range(4):
        raw = source.read(16)
        start, sectors = struct.unpack_from("<II", raw, 8)
        entries.append((raw[0], raw[4], start, sectors))
    size = source.seek(0, 2)

boot_start = 2048
slot_sectors = slot_mib * 2048
expected = [
    (128, 131, boot_start, boot_mib * 2048),
    (0, 131, boot_start + boot_mib * 2048, slot_sectors),
    (0, 131, boot_start + (boot_mib + slot_mib) * 2048, slot_sectors),
    (0, 131, boot_start + (boot_mib + 2 * slot_mib) * 2048, data_mib * 2048),
]
for number, (want, actual) in enumerate(zip(expected, entries), 1):
    if want != actual:
        raise SystemExit("duo-finalize: p%d is %r, expected %r" % (number, actual, want))
last = expected[-1][2] + expected[-1][3]
if size < last * 512:
    raise SystemExit("duo-finalize: WIC size %d is shorter than p4 end %d" % (size, last * 512))
print("duo-finalize: MBR %s, p1 boot, p2 A, p3 B, p4 data" % disk_id)
PY
}

fs_value() {
	dumpe2fs -h "$1" 2>/dev/null | sed -n "s/^$2:  *//p"
}

boot_files() {
	awk '/^[[:space:]]*(LINUX|FDT|INITRD)[[:space:]]/ { print $2 }' "$1"
}

write_boot_cmd() {
	cat > "$1" <<'EOF'
setenv albox_slot ""
setenv albox_part ""
setenv albox_root ""
if load mmc 0:1 ${scriptaddr} /albox-slot; then
	if env import -t ${scriptaddr} ${filesize} albox_slot; then
		true
	fi
fi
if test "${albox_slot}" = "A"; then
	setenv albox_part "2"
	setenv albox_root "PARTUUID=abcd1234-02"
elif test "${albox_slot}" = "B"; then
	setenv albox_part "3"
	setenv albox_root "PARTUUID=abcd1234-03"
else
	echo "albox-boot: invalid or missing /albox-slot"
	reset
	while true; do
		sleep 1
	done
fi

setenv albox_kernel ""
setenv albox_fdt ""
setenv albox_initrd ""
setenv albox_bootargs_tail ""
if load mmc 0:${albox_part} ${scriptaddr} /boot/albox-slot-boot.env; then
	env import -t ${scriptaddr} ${filesize}
else
	echo "albox-boot: missing /boot/albox-slot-boot.env on p${albox_part}"
	reset
	while true; do
		sleep 1
	done
fi

if test -z "${albox_kernel}" || test -z "${albox_fdt}" || test -z "${albox_bootargs_tail}"; then
	echo "albox-boot: incomplete slot metadata on p${albox_part}"
	reset
	while true; do
		sleep 1
	done
fi

if load mmc 0:${albox_part} ${kernel_addr_r} ${albox_kernel}; then
	true
else
	echo "albox-boot: missing kernel ${albox_kernel} on p${albox_part}"
	reset
	while true; do
		sleep 1
	done
fi

if load mmc 0:${albox_part} ${fdt_addr_r} ${albox_fdt}; then
	true
else
	echo "albox-boot: missing fdt ${albox_fdt} on p${albox_part}"
	reset
	while true; do
		sleep 1
	done
fi

setenv albox_ramdisk_arg "-"
if test -n "${albox_initrd}"; then
	if load mmc 0:${albox_part} ${ramdisk_addr_r} ${albox_initrd}; then
		setenv albox_ramdisk_arg "${ramdisk_addr_r}:${filesize}"
	else
		echo "albox-boot: missing initrd ${albox_initrd} on p${albox_part}"
		reset
		while true; do
			sleep 1
		done
	fi
fi

setenv bootargs "root=${albox_root} ${albox_bootargs_tail}"
booti ${kernel_addr_r} ${albox_ramdisk_arg} ${fdt_addr_r}
echo "albox-boot: booti failed for slot ${albox_slot}"
reset
while true; do
	sleep 1
done
EOF
}

build_boot_partition() {
	wic=$1
	boot_root=$2
	stage=$3
	work=$4
	boot_mib=$5
	slot_mib=$6
	data_mib=$7

	check_wic "$wic" "$boot_mib" "$slot_mib" "$data_mib"
	meta="$boot_root/boot/albox-slot-boot.env"
	[ -f "$meta" ] || fail "missing $meta"
	for key in albox_kernel albox_fdt albox_bootargs_tail; do
		grep -Eq "^${key}=.+" "$meta" || fail "missing $key in $meta"
	done
	for key in albox_kernel albox_fdt albox_initrd; do
		ref=$(sed -n "s/^${key}=//p" "$meta" | head -n 1)
		if [ -n "$ref" ]; then
			rel=${ref#/}
			[ -f "$boot_root/$rel" ] || fail "slot metadata references missing $ref"
		fi
	done

	mkimage_bin=$(command -v uboot-mkimage || command -v mkimage || true)
	[ -n "$mkimage_bin" ] || fail "missing uboot-mkimage or mkimage"

	rm -rf "$stage"
	mkdir -p "$stage"
	write_boot_cmd "$work/boot.cmd"
	"$mkimage_bin" -C none -A arm64 -T script -d "$work/boot.cmd" "$stage/boot.scr" >/dev/null
	printf 'albox_slot=A\n' > "$stage/albox-slot"

	image="$work/duo-boot.ext4"
	rm -f "$image"
	truncate -s $((boot_mib * 1048576)) "$image"
	mkfs.ext4 -q -F -b 4096 -L boot -d "$stage" "$image"
	[ "$(stat -c %s "$image")" -eq $((boot_mib * 1048576)) ] || fail "p1 filesystem size mismatch"
	[ -n "$(fs_value "$image" 'Filesystem UUID')" ] || fail "p1 UUID missing"

	files=0
	for file in $(cd "$stage" && find . -type f | sed 's|^\./||' | sort); do
		debugfs -R "cat /$file" "$image" > "$work/boot-verify" 2>/dev/null || fail "cannot read /$file from p1"
		cmp -s "$stage/$file" "$work/boot-verify" || fail "p1 copy of /$file differs"
		files=$((files + 1))
	done
	[ "$files" -eq 2 ] || fail "p1 has $files files, expected 2 (boot.scr and albox-slot)"

	fallocate --punch-hole --offset $((2048 * 512)) --length $((boot_mib * 1048576)) "$wic" ||
		fail "cannot punch p1 holes in WIC"
	dd if="$image" of="$wic" bs=512 seek=2048 conv=sparse,notrunc status=none
	check_wic "$wic" "$boot_mib" "$slot_mib" "$data_mib"
	printf 'duo-finalize: p1=%d bytes, %d boot files (boot.scr + albox-slot), A selected\n' $((boot_mib * 1048576)) "$files"
}

build_slot_payload() {
	image=$1
	deploy=$2
	work=$3
	base=$4
	link=$5
	slot_bytes=$6
	boot_profile=${7:-}

	[ -f "$image" ] || fail "missing duo rootfs payload: $image"
	[ "$(stat -c %s "$image")" -eq "$slot_bytes" ] || fail "duo payload is not ${slot_bytes} bytes"
	[ -n "$(fs_value "$image" 'Filesystem UUID')" ] || fail "duo payload UUID missing"

	layout=$(debugfs -R 'cat /etc/albox-rootfs-layout' "$image" 2>/dev/null || true)
	[ "$layout" = "duo" ] || fail "duo payload /etc/albox-rootfs-layout is ${layout:-missing}, expected duo"

	fstab=$(debugfs -R 'cat /etc/fstab' "$image" 2>/dev/null || true)
	[ -n "$fstab" ] || fail "duo payload has no /etc/fstab"
	printf '%s\n' "$fstab" | awk 'NR==1 { exit ($1 == "/dev/root" && $2 == "/" && $3 == "ext4") ? 0 : 1 }' ||
		fail "duo payload fstab line 1 is not /dev/root / ext4: $fstab"
	case "$fstab" in
		*abcd1234-02*|*abcd1234-03*) fail "duo payload fstab still references slot PARTUUID: $fstab" ;;
	esac

	lower_id=
	case "$boot_profile" in mp|dev)
		lower_id=$(debugfs -R 'cat /etc/albox-mp-lower-id' "$image" 2>/dev/null || true)
		printf '%s\n' "$lower_id" | grep -Eq '^duo-[0-9a-f]{64}$' ||
			fail "$boot_profile duo payload has no valid duo-<digest> lower ID: ${lower_id:-missing}"
		;;
	'') ;;
	*) fail "unknown overlay boot profile: $boot_profile" ;;
	esac

	e2fsck -fn "$image" >/dev/null 2>&1 || fail "duo payload filesystem check failed"

	rm -f "$deploy/$base.rootfs.gz" "$deploy/$base.rootfs.bmap"
	gzip -f -9 -n -c --rsyncable "$image" > "$deploy/$base.rootfs.gz"
	bmaptool create -o "$deploy/$base.rootfs.bmap" "$image"
	ln -sfn "$base.rootfs.gz" "$deploy/$link.rootfs.gz"
	ln -sfn "$base.rootfs.bmap" "$deploy/$link.rootfs.bmap"
	python3 - "$deploy/$base.rootfs.bmap" "$slot_bytes" <<'PY'
import sys
import xml.etree.ElementTree as ET

bmap, expected = sys.argv[1], int(sys.argv[2])
root = ET.parse(bmap).getroot()
for name in ("ImageSize", "BlockSize", "BlocksCount"):
    if root.findtext(name) is None:
        raise SystemExit("duo-finalize: %s missing in %s" % (name, bmap))
if int(root.findtext("ImageSize")) != expected:
    raise SystemExit("duo-finalize: %s ImageSize %s, expected %d" % (bmap, root.findtext("ImageSize"), expected))
if int(root.findtext("BlockSize")) != 4096:
    raise SystemExit("duo-finalize: %s BlockSize is not 4096" % bmap)
if int(root.findtext("BlocksCount")) != expected // 4096:
    raise SystemExit("duo-finalize: %s BlocksCount mismatch" % bmap)
PY
	if [ -n "$boot_profile" ]; then
		printf 'duo-finalize: %s lower ID=%s\n' "$boot_profile" "$lower_id"
	fi
	printf 'duo-finalize: slot-neutral payload %d bytes, bmap+gzip pair deployed\n' "$slot_bytes"
}

case ${1:-} in
	check-wic)
		check_wic "$2" "$3" "$4" "$5"
		;;
	p1)
		build_boot_partition "$2" "$3" "$4" "$5" "$6" "$7" "$8"
		;;
	payload)
		build_slot_payload "$2" "$3" "$4" "$5" "$6" "$7" "${8:-}"
		;;
	*)
		fail "usage: $0 check-wic|p1|payload ..."
		;;
esac
