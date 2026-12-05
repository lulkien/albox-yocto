#!/bin/sh
# Populate minimal /run/udev/data/c13:<minor> entries for libinput under busybox-mdev.

SYS_CLASS_INPUT="${ALBOX_SYS_CLASS_INPUT:-/sys/class/input}"
UDEV_DATA_DIR="${ALBOX_UDEV_DATA_DIR:-/run/udev/data}"

if [ -n "${ALBOX_INPUT_WORD_BITS:-}" ]; then
	WORD_BITS="$ALBOX_INPUT_WORD_BITS"
else
	case "$(uname -m 2>/dev/null)" in
		aarch64|x86_64|riscv64|ppc64*) WORD_BITS=64 ;;
		*) WORD_BITS=32 ;;
	esac
fi

is_uint() {
	case "$1" in
		""|*[!0-9]*) return 1 ;;
		*) return 0 ;;
	esac
}

evname="${MDEV#input/}"
case "$evname" in
	event[0-9]*) ;;
	*) exit 0 ;;
esac

case "${ACTION:-add}" in
	remove)
		if [ "${MAJOR:-}" = "13" ] && is_uint "${MINOR:-}"; then
			rm -f "${UDEV_DATA_DIR}/c13:${MINOR}" "${UDEV_DATA_DIR}/.c13:${MINOR}.tmp.$$" 2>/dev/null || true
		fi
		exit 0
		;;
	add|change|"")
		;;
	*)
		exit 0
		;;
esac

major="${MAJOR:-}"
minor="${MINOR:-}"
if ! is_uint "$major" || ! is_uint "$minor"; then
	dev_file="${SYS_CLASS_INPUT}/${evname}/dev"
	[ -r "$dev_file" ] || exit 0
	IFS=: read -r major minor < "$dev_file" 2>/dev/null || exit 0
fi

[ "$major" = "13" ] && is_uint "$minor" || exit 0

dev_dir="${SYS_CLASS_INPUT}/${evname}/device"
[ -d "$dev_dir" ] || exit 0

read_cap() {
	if [ -r "$1" ]; then
		cat "$1" 2>/dev/null || printf '0'
	else
		printf '0'
	fi
}

cap_ev="$(read_cap "${dev_dir}/capabilities/ev")"
cap_key="$(read_cap "${dev_dir}/capabilities/key")"
cap_rel="$(read_cap "${dev_dir}/capabilities/rel")"
cap_abs="$(read_cap "${dev_dir}/capabilities/abs")"
cap_sw="$(read_cap "${dev_dir}/capabilities/sw")"
cap_prop="$(read_cap "${dev_dir}/properties")"

mkdir -p "$UDEV_DATA_DIR" 2>/dev/null || exit 0
tmp_file="${UDEV_DATA_DIR}/.c13:${minor}.tmp.$$"
out_file="${UDEV_DATA_DIR}/c13:${minor}"

if ! awk \
	-v word_bits="$WORD_BITS" \
	-v cap_ev="$cap_ev" \
	-v cap_key="$cap_key" \
	-v cap_rel="$cap_rel" \
	-v cap_abs="$cap_abs" \
	-v cap_sw="$cap_sw" \
	-v cap_prop="$cap_prop" \
'
function hex_val(ch,    pos) {
	pos = index("0123456789abcdef", tolower(ch))
	return pos > 0 ? pos - 1 : 0
}

function has_bit(cap_str, bit,    n, words, w_idx, b_in_w, d_idx, word, ch, val, sub_bit, p) {
	if (cap_str == "" || cap_str == "0") return 0
	n = split(cap_str, words, /[ \t\r\n]+/)
	w_idx = n - int(bit / word_bits)
	if (w_idx < 1 || w_idx > n) return 0
	word = words[w_idx]
	b_in_w = bit % word_bits
	d_idx = int(b_in_w / 4)
	if (d_idx >= length(word)) return 0
	ch = substr(word, length(word) - d_idx, 1)
	val = hex_val(ch)
	sub_bit = b_in_w % 4
	p = 1
	while (sub_bit > 0) {
		p = p * 2
		sub_bit--
	}
	return int(val / p) % 2
}

function has_any_bit(cap_str, lo, hi,    b) {
	for (b = lo; b <= hi; b++) {
		if (has_bit(cap_str, b)) return 1
	}
	return 0
}

BEGIN {
	print "I:1000"
	print "E:ID_INPUT=1"

	has_ev_key = has_bit(cap_ev, 1)
	has_ev_rel = has_bit(cap_ev, 2)
	has_ev_abs = has_bit(cap_ev, 3)
	has_ev_sw  = has_bit(cap_ev, 5)

	has_keys = 0
	if (has_ev_key) {
		if (has_any_bit(cap_key, 0, 255) || has_any_bit(cap_key, 352, 543) || has_any_bit(cap_key, 560, 703)) {
			has_keys = 1
		}
	}

	is_keyboard = 0
	if (has_ev_key) {
		is_keyboard = 1
		for (b = 1; b <= 31; b++) {
			if (!has_bit(cap_key, b)) {
				is_keyboard = 0
				break
			}
		}
	}

	has_rel_coords = has_ev_rel && has_bit(cap_rel, 0) && has_bit(cap_rel, 1)
	has_abs_coords = has_ev_abs && ((has_bit(cap_abs, 0) && has_bit(cap_abs, 1)) || (has_bit(cap_abs, 53) && has_bit(cap_abs, 54)))
	has_3d_coords  = has_ev_abs && has_bit(cap_abs, 0) && has_bit(cap_abs, 1) && has_bit(cap_abs, 2)

	is_accel = has_bit(cap_prop, 6) || (!has_keys && has_3d_coords)
	is_pointer = 0

	if (is_accel) {
		print "E:ID_INPUT_ACCELEROMETER=1"
	} else {
		if (has_bit(cap_prop, 5)) {
			print "E:ID_INPUT_POINTINGSTICK=1"
			print "E:ID_INPUT_MOUSE=1"
			is_pointer = 1
		} else if ((has_ev_key && has_bit(cap_key, 272)) || has_rel_coords) {
			print "E:ID_INPUT_MOUSE=1"
			is_pointer = 1
		}

		if (has_ev_key && has_bit(cap_key, 330) && has_abs_coords) {
			if (has_bit(cap_key, 325) && !has_bit(cap_prop, 1)) {
				print "E:ID_INPUT_TOUCHPAD=1"
			} else {
				print "E:ID_INPUT_TOUCHSCREEN=1"
			}
			is_pointer = 1
		}

		if (has_ev_key && (has_bit(cap_key, 320) || has_bit(cap_key, 331))) {
			print "E:ID_INPUT_TABLET=1"
			is_pointer = 1
		}

		if (has_ev_key && (has_bit(cap_key, 288) || has_bit(cap_key, 304))) {
			print "E:ID_INPUT_JOYSTICK=1"
			is_pointer = 1
		}
	}

	if (!is_pointer && !has_keys && has_ev_rel && (has_bit(cap_rel, 6) || has_bit(cap_rel, 8))) {
		has_keys = 1
	}

	if (has_keys) {
		print "E:ID_INPUT_KEY=1"
	}
	if (is_keyboard) {
		print "E:ID_INPUT_KEYBOARD=1"
	}
	if (has_ev_sw) {
		print "E:ID_INPUT_SWITCH=1"
	}
}
' > "$tmp_file" 2>/dev/null; then
	rm -f "$tmp_file" 2>/dev/null || true
	exit 0
fi

mv -f "$tmp_file" "$out_file" 2>/dev/null || rm -f "$tmp_file" 2>/dev/null || true
exit 0
