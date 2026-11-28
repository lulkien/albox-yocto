#!/bin/sh
set -eu

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SOURCE_SCRIPT=${SOURCE_SCRIPT:-"$HERE/../files/simple-graphics-controller"}
SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/simple-graphics-controller-test.XXXXXX")
trap 'rm -rf "$SCRATCH"' EXIT HUP INT TERM

mkdir -p "$SCRATCH/bin"
touch "$SCRATCH/bin/controller"
chmod +x "$SCRATCH/bin/controller"
cat > "$SCRATCH/bin/start-stop-daemon" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$STUB_LOG"
case "$1" in
    -S)
        while [ "$#" -gt 0 ]; do
            if [ "$1" = -p ]; then
                shift
                printf '%s\n' "$ACTIVE_PID" > "$1"
                break
            fi
            shift
        done
        ;;
esac
EOF
chmod +x "$SCRATCH/bin/start-stop-daemon"
sed \
    -e "s|^DAEMON=.*|DAEMON=$SCRATCH/bin/controller|" \
    -e "s|^PIDFILE=.*|PIDFILE=$SCRATCH/controller.pid|" \
    "$SOURCE_SCRIPT" > "$SCRATCH/service"
chmod +x "$SCRATCH/service"

export PATH="$SCRATCH/bin:$PATH" STUB_LOG="$SCRATCH/calls" ACTIVE_PID=$$
fail() { echo "FAIL: $*" >&2; exit 1; }
run() { : > "$STUB_LOG"; "$SCRATCH/service" "$@"; }
has_call() { grep -F -- "$1" "$STUB_LOG" >/dev/null || fail "missing call: $1"; }
no_calls() { [ ! -s "$STUB_LOG" ] || fail "unexpected call: $(cat "$STUB_LOG")"; }

# start: existing live process is kept; missing PID and stale PID are restarted.
mv "$SCRATCH/bin/controller" "$SCRATCH/bin/controller.off"
run start
no_calls
mv "$SCRATCH/bin/controller.off" "$SCRATCH/bin/controller"
printf '%s\n' "$$" > "$SCRATCH/controller.pid"
run start
no_calls
[ -f "$SCRATCH/controller.pid" ] || fail 'start removed a live PID file'
printf '%s\n' 'not-a-pid' > "$SCRATCH/controller.pid"
run start
has_call '-S -b -m -p '
grep -Fx "$$" "$SCRATCH/controller.pid" >/dev/null || fail 'start did not write PID'
printf '%s\n' 99999999 > "$SCRATCH/controller.pid"
run start
has_call '-S -b -m -p '
rm -f "$SCRATCH/controller.pid"
run start
has_call '-S -b -m -p '

# stop: valid PID invokes stop; absent or malformed PID is harmless and cleaned.
printf '%s\n' 12345 > "$SCRATCH/controller.pid"
run stop
has_call '-K -p '
[ ! -e "$SCRATCH/controller.pid" ] || fail 'stop left PID file behind'
: > "$STUB_LOG"
printf '%s\n' bad > "$SCRATCH/controller.pid"
run stop
no_calls
[ ! -e "$SCRATCH/controller.pid" ] || fail 'stop left malformed PID file behind'
run stop
no_calls

# restart runs stop then start; invalid arguments fail with usage text.
printf '%s\n' 12345 > "$SCRATCH/controller.pid"
run restart
[ "$(wc -l < "$STUB_LOG")" -eq 2 ] || fail 'restart did not invoke stop and start'
sed -n '1p' "$STUB_LOG" | grep -F -- '-K -p ' >/dev/null || fail 'restart did not stop first'
sed -n '2p' "$STUB_LOG" | grep -F -- '-S -b -m -p ' >/dev/null || fail 'restart did not start second'
if "$SCRATCH/service" invalid >"$SCRATCH/stdout" 2>"$SCRATCH/stderr"; then
    fail 'invalid argument succeeded'
fi
grep -F 'Usage:' "$SCRATCH/stderr" >/dev/null || fail 'invalid argument omitted usage'

echo 'PASS: init start/stop/restart/invalid-argument behavior'
