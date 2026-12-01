#!/bin/sh
set -u

LIB=${ALBOX_LIB:-/usr/sbin/albox-flash-lib.sh}
. "$LIB"

WRITER_BLOCK_SIZE=4096
WRITER_BLOCKS=262144
WRITER_UUID=9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90

writer_step() {
	printf '%s\n' "$1" > "$2/write.step"
	printf '%s\n' "${3-}" > "$2/write.detail"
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

dd_bytes() {
	awk -v bs="$WRITER_BLOCK_SIZE" '
		/ bytes / { n = $1; found = 1 }
		/ records out/ { split($1, parts, "+"); full = parts[1] + 0; part = parts[2] + 0 }
		END { if (found) print n + 0; else print full * bs + part }
	' "$1" 2>/dev/null
}

pipeline_detail() {
	work=$1
	wget_rc=$(cat "$work/wget.status" 2>/dev/null) || wget_rc=unknown
	gunzip_rc=$(cat "$work/gunzip.status" 2>/dev/null) || gunzip_rc=unknown
	tee_rc=$(cat "$work/tee.status" 2>/dev/null) || tee_rc=unknown
	wc_rc=$(cat "$work/wc.status" 2>/dev/null) || wc_rc=unknown
	head_rc=$(cat "$work/head.status" 2>/dev/null) || head_rc=unknown
	dd_rc=$(cat "$work/dd.status" 2>/dev/null) || dd_rc=unknown
	extra_rc=$(cat "$work/extra.status" 2>/dev/null) || extra_rc=unknown
	copied=$(dd_bytes "$work/dd.log") || copied=0
	extra_bytes=$(dd_bytes "$work/extra.log") || extra_bytes=0
	stream_bytes=$(cat "$work/stream.size" 2>/dev/null) || stream_bytes=unknown
	printf 'wget=%s gunzip=%s tee=%s wc=%s head=%s dd=%s extra=%s copied=%s extra_bytes=%s stream_bytes=%s' \
		"$wget_rc" "$gunzip_rc" "$tee_rc" "$wc_rc" "$head_rc" "$dd_rc" "$extra_rc" \
		"$copied" "$extra_bytes" "$stream_bytes"
}

write_p1() {
	url=$1
	p1=$2
	work=$3
	fifo="$work/albox-flash-stream.fifo"
	for stage in wget gunzip tee wc head dd extra; do
		printf 'pending\n' > "$work/$stage.status"
	done
	: > "$work/dd.log"
	: > "$work/extra.log"
	: > "$work/stream.size"
	: > "$work/write.detail"
	rm -f "$fifo"
	mkfifo "$fifo" || {
		rc=$?
		writer_step fifo "$work" "rc=$rc device=$fifo"
		return 1
	}
	(
		{ wc -c < "$fifo" 2>/dev/null; printf '%s\n' "$?" > "$work/wc.status"; } |
			awk '{ print $1 }' > "$work/stream.size"
	) &
	counter=$!
	(
		wget -q -O- "$url"
		printf '%s\n' "$?" > "$work/wget.status"
	) | (
		gunzip -c
		printf '%s\n' "$?" > "$work/gunzip.status"
	) | (
		tee "$fifo" 2>"$work/tee.log"
		printf '%s\n' "$?" > "$work/tee.status"
	) | (
		head -c "$ALBOX_IMAGE_SIZE"
		printf '%s\n' "$?" > "$work/head.status"
	) | (
		dd of="$p1" bs=4096 conv=fsync 2>"$work/dd.log"
		status=$?
		printf '%s\n' "$status" > "$work/dd.status"
		[ "$status" -eq 0 ] || exit 0
		dd of=/dev/null bs=4096 count=1 2>"$work/extra.log"
		printf '%s\n' "$?" > "$work/extra.status"
	)
	wait "$counter" || :
	rm -f "$fifo"
	for stage in wget gunzip tee wc head dd extra; do
		rc=$(cat "$work/$stage.status" 2>/dev/null) || rc=unknown
		if [ "$rc" != 0 ]; then
			writer_step "$stage" "$work" "$(pipeline_detail "$work")"
			return 1
		fi
	done
	copied=$(dd_bytes "$work/dd.log")
	[ "$copied" = "$ALBOX_IMAGE_SIZE" ] || {
		writer_step stream-size "$work" "$(pipeline_detail "$work") expected=$ALBOX_IMAGE_SIZE"
		return 1
	}
	extra_bytes=$(dd_bytes "$work/extra.log")
	[ "$extra_bytes" = 0 ] || {
		writer_step stream-overlong "$work" "$(pipeline_detail "$work") expected=0"
		return 1
	}
	stream_bytes=$(cat "$work/stream.size" 2>/dev/null) || stream_bytes=unknown
	case "$stream_bytes" in
		''|*[!0-9]*) stream_bytes=unknown ;;
	esac
	if [ "$stream_bytes" = unknown ] || [ "$stream_bytes" -lt "$ALBOX_IMAGE_SIZE" ]; then
		writer_step stream-size "$work" "$(pipeline_detail "$work") expected=$ALBOX_IMAGE_SIZE"
		return 1
	fi
	if [ "$stream_bytes" -gt "$ALBOX_IMAGE_SIZE" ]; then
		writer_step stream-overlong "$work" "$(pipeline_detail "$work") expected=0 expected_stream=$ALBOX_IMAGE_SIZE"
		return 1
	fi
	if blockdev --flushbufs "$p1"; then
		:
	else
		rc=$?
		writer_step flushbufs "$work" "rc=$rc device=$p1"
		return 1
	fi
	return 0
}

writer_zeros() {
	p1=$1
	first=$2
	count=$3
	work=${4:-}
	ZERO_NONZERO=unknown
	ZERO_READ_ERROR=unknown
	[ "$count" -gt 0 ] || return 0
	if [ -n "$work" ]; then
		printf 'unknown\n' > "$work/gap.rc"
		nonzero=$({
			dd if="$p1" bs=4096 skip="$first" count="$count" 2>"$work/gap.log"
			printf '%s\n' "$?" > "$work/gap.rc"
		} | tr -d '\000' | wc -c)
		gap_rc=$(cat "$work/gap.rc" 2>/dev/null) || gap_rc=unknown
		ZERO_READ_ERROR=no
		[ "$gap_rc" = 0 ] || ZERO_READ_ERROR=yes
	else
		nonzero=$(dd if="$p1" bs=4096 skip="$first" count="$count" 2>/dev/null | tr -d '\000' | wc -c)
	fi
	ZERO_NONZERO=$nonzero
	[ "$ZERO_READ_ERROR" = no ] || return 1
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
			writer_step range "$work" "first=$first last=$last expected=$chksum actual=$actual"
			return 1
		fi
	done < "$ranges"
	previous=0
	while read -r first last chksum; do
		count=$((first - previous))
		if ! writer_zeros "$p1" "$previous" "$count" "$work"; then
			writer_step gap "$work" "first=$previous count=$count nonzero=${ZERO_NONZERO} read_error=${ZERO_READ_ERROR}"
			return 1
		fi
		previous=$((last + 1))
	done < "$ranges"
	count=$((WRITER_BLOCKS - previous))
	if ! writer_zeros "$p1" "$previous" "$count" "$work"; then
		writer_step gap "$work" "first=$previous count=$count nonzero=${ZERO_NONZERO} read_error=${ZERO_READ_ERROR}"
		return 1
	fi
	label=$(blkid -p -s LABEL -o value "$p1" 2>/dev/null) || label=
	uuid=$(blkid -p -s UUID -o value "$p1" 2>/dev/null | tr 'A-Z' 'a-z') || uuid=
	if [ "$label" != rootfs ] || [ "$uuid" != "$WRITER_UUID" ]; then
		writer_step filesystem "$work" "label=${label:-none} expected_label=rootfs uuid=${uuid:-none} expected_uuid=$WRITER_UUID"
		return 1
	fi
	return 0
}
