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

build_boot_partition() {
	wic=$1
	boot_root=$2
	stage=$3
	work=$4
	uuid=$5
	label=$6
	boot_mib=$7
	slot_mib=$8
	data_mib=$9

	check_wic "$wic" "$boot_mib" "$slot_mib" "$data_mib"
	conf="$boot_root/boot/extlinux/extlinux.conf"
	[ -f "$conf" ] || fail "missing $conf"
	default=$(awk '$1 == "DEFAULT" { print $2; exit }' "$conf")
	[ "$default" = "bsp-A" ] || fail "extlinux default is ${default:-none}, expected bsp-A"
	grep -q 'root=PARTUUID=abcd1234-02 ' "$conf" || fail "extlinux has no rootfs-A entry"
	grep -q 'root=PARTUUID=abcd1234-03 ' "$conf" || fail "extlinux has no rootfs-B entry"
	boot_files "$conf" > "$work/boot-refs"
	[ -s "$work/boot-refs" ] || fail "extlinux references no boot files"
	while read -r ref; do
		rel=${ref#/}
		[ -f "$boot_root/$rel" ] || fail "extlinux references missing $ref"
	done < "$work/boot-refs"

	rm -rf "$stage"
	mkdir -p "$stage/boot" "$stage/extlinux"
	cp -a "$boot_root/boot/." "$stage/boot/"
	cp -a "$conf" "$stage/extlinux/extlinux.conf"
	image="$work/duo-boot.ext4"
	rm -f "$image"
	truncate -s $((boot_mib * 1048576)) "$image"
	mkfs.ext4 -q -F -b 4096 -L "$label" -U "$uuid" -d "$stage" "$image"
	[ "$(stat -c %s "$image")" -eq $((boot_mib * 1048576)) ] || fail "p1 filesystem size mismatch"
	[ "$(fs_value "$image" 'Filesystem volume name')" = "$label" ] || fail "p1 label mismatch"
	[ "$(fs_value "$image" 'Filesystem UUID')" = "$uuid" ] || fail "p1 UUID mismatch"

	files=0
	for file in $(cd "$stage" && find . -type f | sed 's|^\./||'); do
		debugfs -R "cat /$file" "$image" > "$work/boot-verify" 2>/dev/null || fail "cannot read /$file from p1"
		cmp -s "$stage/$file" "$work/boot-verify" || fail "p1 copy of /$file differs"
		files=$((files + 1))
	done
	[ "$files" -ge 3 ] || fail "p1 has only $files boot files"

	fallocate --punch-hole --offset $((2048 * 512)) --length $((boot_mib * 1048576)) "$wic" ||
		fail "cannot punch p1 holes in WIC"
	dd if="$image" of="$wic" bs=512 seek=2048 conv=sparse,notrunc status=none
	check_wic "$wic" "$boot_mib" "$slot_mib" "$data_mib"
	printf 'duo-finalize: p1=%d bytes, %d boot files, A selected\n' $((boot_mib * 1048576)) "$files"
}

build_slot_payloads() {
	a_image=$1
	deploy=$2
	work=$3
	a_base=$4
	b_base=$5
	a_link=$6
	b_link=$7
	a_uuid=$8
	b_uuid=$9
	a_label=${10}
	b_label=${11}
	slot_bytes=${12}
	mp_mode=${13:-}
	hash_helper=${14:-}

	[ -f "$a_image" ] || fail "missing A payload: $a_image"
	[ "$(stat -c %s "$a_image")" -eq "$slot_bytes" ] || fail "A payload is not ${slot_bytes} bytes"
	[ "$(fs_value "$a_image" 'Filesystem volume name')" = "$a_label" ] || fail "A label mismatch"
	[ "$(fs_value "$a_image" 'Filesystem UUID')" = "$a_uuid" ] || fail "A UUID mismatch"

	a_id=
	if [ "$mp_mode" = mp ]; then
		[ -f "$hash_helper" ] || fail "missing MP lower-ID helper: $hash_helper"
		a_id=$(debugfs -R 'cat /etc/albox-mp-lower-id' "$a_image" 2>/dev/null)
		printf '%s\n' "$a_id" | grep -Eq '^A-[0-9a-f]{64}$' ||
			fail "MP A payload has no valid A-<digest> lower ID: ${a_id:-missing}"
	fi

	a_copy="$work/rootfs-A.img"
	b_copy="$work/rootfs-B.img"
	rm -f "$a_copy" "$b_copy"
	cp --sparse=always "$a_image" "$a_copy"
	cp --sparse=always "$a_image" "$b_copy"

	a_fstab=$(debugfs -R 'cat /etc/fstab' "$a_copy" 2>/dev/null)
	[ -n "$a_fstab" ] || fail "A rootfs has no /etc/fstab"
	printf '%s\n' "$a_fstab" | sed '1s|^[^ ]* |PARTUUID=abcd1234-03 |' > "$work/fstab-B"
	printf 'rm /etc/fstab\nwrite %s /etc/fstab\n' "$work/fstab-B" > "$work/debugfs-B"
	debugfs -w -f "$work/debugfs-B" "$b_copy" >/dev/null 2>&1 || fail "cannot rewrite B fstab"
	tune2fs -f -L "$b_label" -U "$b_uuid" "$b_copy" >/dev/null 2>&1 || fail "cannot set B filesystem identity"

	[ "$(fs_value "$b_copy" 'Filesystem volume name')" = "$b_label" ] || fail "B label mismatch"
	[ "$(fs_value "$b_copy" 'Filesystem UUID')" = "$b_uuid" ] || fail "B UUID mismatch"
	if [ "$(fs_value "$b_copy" 'Filesystem UUID')" = "$(fs_value "$a_copy" 'Filesystem UUID')" ]; then
		fail "A/B UUIDs are identical"
	fi
	b_fstab=$(debugfs -R 'cat /etc/fstab' "$b_copy" 2>/dev/null)
	case "$b_fstab" in
		*abcd1234-03*) ;;
		*) fail "B fstab does not resolve B: $b_fstab" ;;
	esac
	case "$b_fstab" in
		*abcd1234-02*) fail "B fstab still points at A: $b_fstab" ;;
	esac

	b_id=
	if [ "$mp_mode" = mp ]; then
		b_tree="$work/rootfs-B-tree"
		rm -rf "$b_tree"
		mkdir -p "$b_tree" || fail "cannot create B tree staging"
		debugfs -R "rdump / $b_tree" "$b_copy" >/dev/null 2>&1 || fail "cannot export B tree before ID generation"
		rm -f "$b_tree/etc/albox-mp-lower-id"
		b_id=$(python3 "$hash_helper" "$b_tree" B) || fail "B lower-ID hash failed"
		printf '%s\n' "$b_id" | grep -Eq '^B-[0-9a-f]{64}$' || fail "invalid generated B lower ID: ${b_id:-missing}"
		[ "$b_id" != "$a_id" ] || fail "A/B lower IDs are identical"
		printf '%s\n' "$b_id" > "$work/lower-id-B"
		printf 'rm /etc/albox-mp-lower-id\nwrite %s /etc/albox-mp-lower-id\n' "$work/lower-id-B" > "$work/debugfs-id-B"
		debugfs -w -f "$work/debugfs-id-B" "$b_copy" >/dev/null 2>&1 || fail "cannot write B lower ID"
	fi
	e2fsck -fy "$b_copy" >/dev/null 2>&1 || fail "B filesystem check failed"

	for slot in A B; do
		if [ "$slot" = A ]; then
			source=$a_copy
			base=$a_base
			link=$a_link
		else
			source=$b_copy
			base=$b_base
			link=$b_link
		fi
		rm -f "$deploy/$base.rootfs.gz" "$deploy/$base.rootfs.bmap"
		gzip -f -9 -n -c --rsyncable "$source" > "$deploy/$base.rootfs.gz"
		bmaptool create -o "$deploy/$base.rootfs.bmap" "$source"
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
	done
	if [ "$mp_mode" = mp ]; then
		final_a=$(debugfs -R 'cat /etc/albox-mp-lower-id' "$a_copy" 2>/dev/null)
		final_b=$(debugfs -R 'cat /etc/albox-mp-lower-id' "$b_copy" 2>/dev/null)
		[ "$final_a" = "$a_id" ] || fail "final A lower ID changed"
		[ "$final_b" = "$b_id" ] || fail "final B lower ID changed"
		[ "$final_a" != "$final_b" ] || fail "final A/B lower IDs are identical"
		printf 'duo-finalize: MP lower IDs A=%s B=%s\n' "$final_a" "$final_b"
	fi
	printf 'duo-finalize: A/B payloads %d bytes, bmap+gzip pairs deployed\n' "$slot_bytes"
}

case ${1:-} in
	check-wic)
		check_wic "$2" "$3" "$4" "$5"
		;;
	p1)
		build_boot_partition "$2" "$3" "$4" "$5" "$6" "$7" "$8" "$9" "${10}"
		;;
	payloads)
		build_slot_payloads "$2" "$3" "$4" "$5" "$6" "$7" "$8" "$9" "${10}" "${11}" "${12}" "${13}" "${14:-}" "${15:-}"
		;;
	*)
		fail "usage: $0 check-wic|p1|payloads ..."
		;;
esac
