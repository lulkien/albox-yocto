#!/bin/sh
set -u

LIB=${ALBOX_LIB:-/usr/sbin/albox-flash-lib.sh}
. "$LIB"

WRITER_BLOCK_SIZE=4096
WRITER_BLOCKS=262144
WRITER_UUID=9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90

writer_step() {
	printf '%s\n' "$1" > "$2/write.step"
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

write_p1() {
	url=$1
	p1=$2
	work=$3
	for stage in wget gunzip dd extra; do
		printf 'pending\n' > "$work/$stage.status"
	done
	: > "$work/dd.log"
	: > "$work/extra.log"
	(
		wget -q -O- "$url"
		printf '%s\n' "$?" > "$work/wget.status"
	) | (
		gunzip -c
		printf '%s\n' "$?" > "$work/gunzip.status"
	) | (
		dd of="$p1" bs=4096 count=262144 conv=fsync 2>"$work/dd.log"
		status=$?
		printf '%s\n' "$status" > "$work/dd.status"
		[ "$status" -eq 0 ] || exit 0
		dd of=/dev/null bs=4096 count=1 2>"$work/extra.log"
		printf '%s\n' "$?" > "$work/extra.status"
	)
	for stage in wget gunzip dd extra; do
		if [ "$(cat "$work/$stage.status")" != 0 ]; then
			writer_step "$stage" "$work"
			return 1
		fi
	done
	copied=$(awk '/ bytes / { n = $1 } END { print n + 0 }' "$work/dd.log")
	[ "$copied" = "$ALBOX_IMAGE_SIZE" ] || {
		writer_step stream-size "$work"
		return 1
	}
	extra=$(awk '/ bytes / { n = $1 } END { print n + 0 }' "$work/extra.log")
	[ "$extra" = 0 ] || {
		writer_step stream-overlong "$work"
		return 1
	}
	blockdev --flushbufs "$p1" || {
		writer_step flushbufs "$work"
		return 1
	}
	return 0
}

writer_zeros() {
	p1=$1
	first=$2
	count=$3
	[ "$count" -gt 0 ] || return 0
	nonzero=$(dd if="$p1" bs=4096 skip="$first" count="$count" 2>/dev/null | tr -d '\000' | wc -c)
	[ "$nonzero" = 0 ] || return 1
	return 0
}

verify_p1() {
	p1=$1
	ranges=$2
	work=$3
	while read -r first last chksum; do
		actual=$(dd if="$p1" bs=4096 skip="$first" count=$((last - first + 1)) 2>/dev/null | sha256sum | awk '{print $1}')
		if [ "$actual" != "$chksum" ]; then
			writer_step range "$work"
			return 1
		fi
	done < "$ranges"
	previous=0
	while read -r first last chksum; do
		if ! writer_zeros "$p1" "$previous" $((first - previous)); then
			writer_step gap "$work"
			return 1
		fi
		previous=$((last + 1))
	done < "$ranges"
	if ! writer_zeros "$p1" "$previous" $((WRITER_BLOCKS - previous)); then
		writer_step gap "$work"
		return 1
	fi
	label=$(blkid -p -s LABEL -o value "$p1" 2>/dev/null) || label=
	uuid=$(blkid -p -s UUID -o value "$p1" 2>/dev/null | tr 'A-Z' 'a-z') || uuid=
	if [ "$label" != rootfs ] || [ "$uuid" != "$WRITER_UUID" ]; then
		writer_step filesystem "$work"
		return 1
	fi
	return 0
}
