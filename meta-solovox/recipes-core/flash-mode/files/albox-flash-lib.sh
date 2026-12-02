ALBOX_COMMON_LIB=${ALBOX_COMMON_LIB:-/usr/sbin/albox-writer-lib.sh}
. "$ALBOX_COMMON_LIB"

valid_cid() {
	printf '%s\n' "${1-}" | grep -Eq '^[0-9a-fA-F]{1,32}$'
}

url_ok() {
	printf '%s\n' "${1-}" | grep -Eq '^http://[A-Za-z0-9.-]+(:[0-9]+)?/[A-Za-z0-9._/-]*-[0-9]{14}\.rootfs\.gz$' || return 1
	case "${1-}" in
		*-duo-rootfs-*) return 1 ;;
	esac
	return 0
}

config_default() {
	awk '$1 == "DEFAULT" { print $2; exit }' "$1"
}

flash_append() {
	awk '$1 == "LABEL" && $2 == "flash" { inside = 1; next }
	     inside && $1 == "APPEND" { print; exit }' "$1"
}

config_read_param() {
	flash_append "$1" | awk -v name="$2" '{
		for (i = 1; i <= NF; i++) {
			key = $i
			sub(/=.*/, "", key)
			if (key == name) {
				value = $i
				sub(/^[^=]*=/, "", value)
				print value
				exit
			}
		}
	}'
}

config_is_unarmed() {
	[ -f "$1" ] && [ -r "$1" ] || return 1
	[ "$(config_default "$1")" = bsp ] || return 1
	append=$(flash_append "$1")
	[ -n "$append" ] || return 1
	case "$append" in
		*flash_url=*|*flash_bmap=*|*flash_cid=*) return 1 ;;
	esac
	return 0
}

config_is_armed() {
	[ -f "$1" ] && [ -r "$1" ] || return 1
	[ "$(config_default "$1")" = flash ] || return 1
	append=$(flash_append "$1")
	[ -n "$append" ] || return 1
	url=$(config_read_param "$1" flash_url)
	checksum=$(config_read_param "$1" flash_bmap)
	cid=$(config_read_param "$1" flash_cid)
	[ -n "$url" ] && [ -n "$checksum" ] && [ -n "$cid" ] || return 1
	[ "$(grep -c 'flash_url=' "$1")" = 1 ] || return 1
	[ "$(grep -c 'flash_bmap=' "$1")" = 1 ] || return 1
	[ "$(grep -c 'flash_cid=' "$1")" = 1 ] || return 1
	if [ "$#" -ge 4 ]; then
		[ "$url" = "$2" ] || return 1
		[ "$checksum" = "$3" ] || return 1
		[ "$cid" = "$4" ] || return 1
	fi
	return 0
}

write_armed_config() {
	awk -v url="$3" -v checksum="$4" -v cid="$5" '
		$1 == "DEFAULT" && !default_done {
			print "DEFAULT flash"
			default_done = 1
			next
		}
		$1 == "LABEL" && $2 == "flash" { inside = 1 }
		inside && $1 == "APPEND" && !append_done {
			print $0 " flash_url=" url " flash_bmap=" checksum " flash_cid=" cid
			append_done = 1
			next
		}
		{ print }
		END { if (!default_done || !append_done) exit 1 }
	' "$1" > "$2"
}
