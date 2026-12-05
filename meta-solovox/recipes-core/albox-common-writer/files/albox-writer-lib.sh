ALBOX_SLOT_SIZE_FILE=${ALBOX_SLOT_SIZE_FILE:-/etc/albox-slot-size-bytes}
if [ -z "${ALBOX_IMAGE_SIZE:-}" ] && [ -r "$ALBOX_SLOT_SIZE_FILE" ]; then
	IFS= read -r ALBOX_IMAGE_SIZE < "$ALBOX_SLOT_SIZE_FILE" || ALBOX_IMAGE_SIZE=
fi
case "${ALBOX_IMAGE_SIZE:-}" in
	''|*[!0-9]*) ALBOX_IMAGE_SIZE=0 ;;
esac
ALBOX_BMAP_ZEROS=0000000000000000000000000000000000000000000000000000000000000000
WRITER_BLOCK_SIZE=4096
WRITER_BLOCKS=$((ALBOX_IMAGE_SIZE / WRITER_BLOCK_SIZE))
WRITER_UUID=9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90
STREAM_HELPER=${ALBOX_STREAM_HELPER:-/usr/sbin/albox-flash-stream}

SYSFS=${ALBOX_SYSFS:-/sys}
DEV=${ALBOX_DEV:-/dev}
MOUNTS=${ALBOX_MOUNTS:-${ALBOX_PROC:-/proc}/mounts}

valid_hex64() {
	printf '%s\n' "${1-}" | grep -Eq '^[0-9a-fA-F]{64}$'
}

url_stamp() {
	printf '%s\n' "${1-}" | sed -n 's/.*-\([0-9]\{14\}\)\.rootfs\.gz$/\1/p'
}

bmap_url_for() {
	printf '%s\n' "${1%.rootfs.gz}.rootfs.bmap"
}

build_stamp_ok() {
	url=$1
	mountpoint=$2
	stamp=$(url_stamp "$url")
	[ -n "$stamp" ] || return 1
	actual=$(cat "$mountpoint/etc/albox-build" 2>/dev/null) || return 1
	[ "$actual" = "$stamp" ] || return 1
	return 0
}

partition_cid() {
	disk=$1
	tr -d '[:space:]' < "$SYSFS/block/$disk/device/cid" 2>/dev/null || printf ''
}

partition_present() {
	device=$1
	[ -e "$device" ] || [ "${ALBOX_TEST:-0}" = 1 ] && [ -e "$device" ]
}

collect_disk_identities() {
	DISK_IDS=
	for part in "$DEV/$DISK" $(partition_devices); do
		DISK_IDS="$DISK_IDS
$part"
		resolved=$(readlink -f "$part" 2>/dev/null || printf '%s\n' "$part")
		[ "$resolved" = "$part" ] || DISK_IDS="$DISK_IDS
$resolved"
		for key in PARTUUID LABEL UUID; do
			if [ "$key" = PARTUUID ]; then
				value=$(blkid -s PARTUUID -o value "$part" 2>/dev/null | tr 'A-Z' 'a-z') || continue
			else
				value=$(blkid -p -s "$key" -o value "$part" 2>/dev/null | tr 'A-Z' 'a-z') || continue
			fi
			[ -n "$value" ] || continue
			name=$(printf '%s\n' "$key" | tr 'A-Z' 'a-z')
			DISK_IDS="$DISK_IDS
$name=$value"
		done
	done
}

mount_table_has_target() {
	while read -r source mountpoint rest; do
		[ -n "${source:-}" ] || continue
		[ "${mountpoint:-}" = / ] && continue
		case "$source" in
			/dev/*)
				mapped="$DEV/${source#/dev/}"
				resolved=$(readlink -f "$mapped" 2>/dev/null || printf '%s\n' "$mapped")
				for id in $DISK_IDS; do
					case "$resolved" in
						"$id"|"$id"/*) return 0 ;;
					esac
					[ "${source##*/}" = "${id##*/}" ] && return 0
				done
				;;
			LABEL=*|PARTUUID=*|UUID=*)
				source=$(printf '%s\n' "$source" | tr 'A-Z' 'a-z')
				for id in $DISK_IDS; do
					[ "$source" = "$id" ] && return 0
				done
				;;
		esac
	done < "$MOUNTS"
	return 1
}

bmap_validate() {
	[ -r "$1" ] || return 1
	grep -q '^<bmap version="2\.0">$' "$1" || return 1
	grep -q '<ChecksumType> sha256 </ChecksumType>' "$1" || return 1
	size=$(sed -n 's|.*<ImageSize>[[:space:]]*\([0-9][0-9]*\)[[:space:]]*</ImageSize>.*|\1|p' "$1")
	[ "$size" = "$ALBOX_IMAGE_SIZE" ] || return 1
	checksum=$(sed -n 's|.*<BmapFileChecksum>[[:space:]]*\([0-9a-fA-F][0-9a-fA-F]*\)[[:space:]]*</BmapFileChecksum>.*|\1|p' "$1")
	valid_hex64 "$checksum" || return 1
	grep -q '<Range chksum=' "$1" || return 1
	sed "s/\(<BmapFileChecksum>[[:space:]]*\)[0-9a-fA-F][0-9a-fA-F]*/\1$ALBOX_BMAP_ZEROS/" "$1" > "$2" || return 1
	computed=$(sha256sum "$2" | awk '{print $1}') || return 1
	checksum=$(printf '%s\n' "$checksum" | tr 'A-Z' 'a-z')
	[ "$computed" = "$checksum" ] || return 1
	printf '%s\n' "$checksum"
}

bmap_ranges_file() {
	bmap=$1
	out=$2
	[ -r "$bmap" ] || return 1
	[ "$(grep -c '^<bmap version="2\.0">$' "$bmap")" = 1 ] || return 1
	[ "$(grep -c '<ChecksumType> sha256 </ChecksumType>' "$bmap")" = 1 ] || return 1
	size=$(sed -n 's|.*<ImageSize>[[:space:]]*\([0-9][0-9]*\)[[:space:]]*</ImageSize>.*|\1|p' "$bmap")
	block=$(sed -n 's|.*<BlockSize>[[:space:]]*\([0-9][0-9]*\)[[:space:]]*</BlockSize>.*|\1|p' "$bmap")
	blocks=$(sed -n 's|.*<BlocksCount>[[:space:]]*\([0-9][0-9]*\)[[:space:]]*</BlocksCount>.*|\1|p' "$bmap")
	mapped=$(sed -n 's|.*<MappedBlocksCount>[[:space:]]*\([0-9][0-9]*\)[[:space:]]*</MappedBlocksCount>.*|\1|p' "$bmap")
	[ "$size" = "$ALBOX_IMAGE_SIZE" ] || return 1
	[ "$block" = "$WRITER_BLOCK_SIZE" ] || return 1
	[ "$blocks" = "$WRITER_BLOCKS" ] || return 1
	case "$mapped" in
		''|*[!0-9]*) return 1 ;;
	esac
	[ "$mapped" -ge 1 ] && [ "$mapped" -le "$WRITER_BLOCKS" ] || return 1
	parsed=$(sed -n \
		-e 's/^[[:space:]]*<Range chksum="\([0-9a-fA-F][0-9a-fA-F]*\)">[[:space:]]*\([0-9][0-9]*\)-\([0-9][0-9]*\)[[:space:]]*<\/Range>[[:space:]]*$/\1 \2 \3/p' \
		-e 's/^[[:space:]]*<Range chksum="\([0-9a-fA-F][0-9a-fA-F]*\)">[[:space:]]*\([0-9][0-9]*\)[[:space:]]*<\/Range>[[:space:]]*$/\1 \2 \2/p' \
		"$bmap") || return 1
	[ "$(printf '%s\n' "$parsed" | grep -c .)" = "$(grep -c '<Range' "$bmap")" ] || return 1
	printf '%s\n' "$parsed" | awk -v mapped="$mapped" -v blocks="$WRITER_BLOCKS" '
		{
			if (NF != 3 || length($1) != 64 || $1 !~ /^[0-9a-fA-F]+$/ ||
			    $2 !~ /^[0-9]+$/ || $3 !~ /^[0-9]+$/) { bad = 1; next }
			first = $2 + 0
			last = $3 + 0
			if (first > last || last >= blocks || (NR > 1 && first <= previous)) {
				bad = 1
				next
			}
			previous = last
			count += last - first + 1
			print first, last, tolower($1)
		}
		END { if (bad || NR == 0 || count != mapped) exit 1 }
	' > "$out" || return 1
	return 0
}

writer_step() {
	printf '%s\n' "$1" > "$2/write.step"
	printf '%s\n' "${3-}" > "$2/write.detail"
}

status_value() {
	value=$(cat "$1" 2>/dev/null) || value=unknown
	printf '%s' "$value" | tr -d ' \t\r\n'
}

pipeline_detail() {
	work=$1
	wget_rc=$(status_value "$work/wget.status")
	gunzip_rc=$(status_value "$work/gunzip.status")
	writer_rc=$(status_value "$work/writer.status")
	sync_rc=$(status_value "$work/sync.status")
	stream_bytes=$(status_value "$work/stream.bytes")
	mapped_bytes=$(status_value "$work/stream.mapped")
	case "$stream_bytes" in
		''|*[!0-9]*) stream_bytes=unknown ;;
	esac
	case "$mapped_bytes" in
		''|*[!0-9]*) mapped_bytes=unknown ;;
	esac
	if [ "$writer_rc" = 0 ]; then
		copied=$mapped_bytes
	else
		copied=unknown
	fi
	printf 'wget=%s gunzip=%s writer=%s sync=%s copied=%s stream_bytes=%s mapped_bytes=%s' \
		"$wget_rc" "$gunzip_rc" "$writer_rc" "$sync_rc" "$copied" "$stream_bytes" "$mapped_bytes"
}

write_slot() {
	url=$1
	target=$2
	ranges=$3
	work=$4
	mapped_blocks=$(awk 'BEGIN { n = 0 } { n += $2 - $1 + 1 } END { print n }' "$ranges") || {
		writer_step ranges "$work" "cannot count mapped blocks"
		return 1
	}
	for stage in wget gunzip writer sync; do
		printf 'pending\n' > "$work/$stage.status"
	done
	: > "$work/stream.bytes"
	: > "$work/stream.mapped"
	: > "$work/write.detail"
	(
		wget -q -O- "$url"
		printf '%s\n' "$?" > "$work/wget.status"
	) | (
		gunzip -c
		printf '%s\n' "$?" > "$work/gunzip.status"
	) | (
		ALBOX_IMAGE_SIZE="$ALBOX_IMAGE_SIZE" \
		ALBOX_MAPPED_BLOCKS="$mapped_blocks" \
			"$STREAM_HELPER" "$work/stream.bytes" "$ranges" "$target" "$work/stream.mapped"
		printf '%s\n' "$?" > "$work/writer.status"
	)
	stream_bytes=$(status_value "$work/stream.bytes")
	case "$stream_bytes" in
		''|*[!0-9]*) stream_bytes=unknown ;;
	esac
	writer_rc=$(status_value "$work/writer.status")
	if [ "$writer_rc" != 0 ] && { [ "$stream_bytes" = unknown ] ||
	   { [ "$stream_bytes" = 0 ] && [ "$(status_value "$work/gunzip.status")" = 141 ]; }; }; then
		writer_step writer "$work" "$(pipeline_detail "$work")"
		return 1
	fi
	if [ "$stream_bytes" != unknown ] && [ "$stream_bytes" -gt "$ALBOX_IMAGE_SIZE" ] &&
	   [ "$writer_rc" != 0 ]; then
		writer_step writer "$work" "$(pipeline_detail "$work")"
		return 1
	fi
	for stage in wget gunzip writer; do
		rc=$(status_value "$work/$stage.status")
		if [ "$rc" != 0 ]; then
			writer_step "$stage" "$work" "$(pipeline_detail "$work")"
			return 1
		fi
	done
	if [ "$stream_bytes" = unknown ] || [ "$stream_bytes" -lt "$ALBOX_IMAGE_SIZE" ]; then
		writer_step stream-size "$work" "$(pipeline_detail "$work") expected=$ALBOX_IMAGE_SIZE"
		return 1
	fi
	if [ "$stream_bytes" -gt "$ALBOX_IMAGE_SIZE" ]; then
		writer_step stream-overlong "$work" "$(pipeline_detail "$work") expected_stream=$ALBOX_IMAGE_SIZE"
		return 1
	fi
	expected_mapped=$((mapped_blocks * WRITER_BLOCK_SIZE))
	mapped_bytes=$(status_value "$work/stream.mapped")
	if [ "$mapped_bytes" != "$expected_mapped" ]; then
		writer_step mapped-size "$work" "$(pipeline_detail "$work") expected_mapped=$expected_mapped"
		return 1
	fi
	if sync; then
		printf '0\n' > "$work/sync.status"
	else
		rc=$?
		printf '%s\n' "$rc" > "$work/sync.status"
		writer_step sync "$work" "rc=$rc $(pipeline_detail "$work")"
		return 1
	fi
	if blockdev --flushbufs "$target"; then
		:
	else
		rc=$?
		writer_step flushbufs "$work" "rc=$rc device=$target"
		return 1
	fi
	return 0
}

verify_slot() {
	target=$1
	ranges=$2
	work=$3
	expected_label=${4-rootfs}
	expected_uuid=${5-$WRITER_UUID}
	: > "$work/write.detail"
	while read -r first last chksum; do
		[ -n "${first:-}" ] || continue
		actual=$({
			dd if="$target" bs=4096 skip="$first" count=$((last - first + 1)) 2>"$work/range.log"
			printf '%s\n' "$?" > "$work/range.rc"
		} | sha256sum | awk '{print $1}')
		rc=$(status_value "$work/range.rc")
		if [ "$rc" != 0 ] || [ "$actual" != "$chksum" ]; then
			writer_step range "$work" "first=$first last=$last expected=$chksum actual=${actual:-none} read_error=$([ "$rc" = 0 ] && printf no || printf yes)"
			return 1
		fi
	done < "$ranges"
	if [ -z "$expected_label" ] && [ -z "$expected_uuid" ]; then
		fstype=$(blkid -p -s TYPE -o value "$target" 2>/dev/null) || fstype=
		if [ "$fstype" != ext4 ]; then
			writer_step filesystem "$work" "type=${fstype:-none} expected_type=ext4"
			return 1
		fi
		return 0
	fi
	label=$(blkid -p -s LABEL -o value "$target" 2>/dev/null) || label=
	uuid=$(blkid -p -s UUID -o value "$target" 2>/dev/null | tr 'A-Z' 'a-z') || uuid=
	if [ "$label" != "$expected_label" ] || [ "$uuid" != "$expected_uuid" ]; then
		writer_step filesystem "$work" "label=${label:-none} expected_label=$expected_label uuid=${uuid:-none} expected_uuid=$expected_uuid"
		return 1
	fi
	return 0
}

write_p1() {
	write_slot "$1" "$2" "$3" "$4"
}

verify_p1() {
	verify_slot "$1" "$2" "$3" rootfs "$WRITER_UUID"
}
