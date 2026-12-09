#!/bin/sh
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
INIT_SCRIPT="$SCRIPT_DIR/../files/albox-launcher"

TMPDIR="$(mktemp -d)"
cleanup() {
	for pf in "$TMPDIR"/*.pid; do
		[ -r "$pf" ] || continue
		pid="$(cat "$pf" 2>/dev/null || true)"
		case "$pid" in
			''|*[!0-9]*) ;;
			*) kill "$pid" 2>/dev/null || true ;;
		esac
	done
	rm -rf "$TMPDIR"
}
trap cleanup EXIT

PROC_UNIX_READY="$TMPDIR/proc_net_unix_ready"
printf '0000000000000000: 00000002 00000000 00010000 0001 01 12345 @sgc\n' > "$PROC_UNIX_READY"
PROC_UNIX_EMPTY="$TMPDIR/proc_net_unix_empty"
: > "$PROC_UNIX_EMPTY"

run_case() {
	name="$1"
	daemon="$2"
	pidfile="$3"
	shift 3
	sed \
		-e "s|^DAEMON=.*|DAEMON=$daemon|" \
		-e "s|^PIDFILE=.*|PIDFILE=$pidfile|" \
		"$INIT_SCRIPT" > "$TMPDIR/init.sh"
	chmod +x "$TMPDIR/init.sh"
	SGC_PROC_UNIX="$PROC_UNIX_READY" SGC_WAIT_ATTEMPTS=2 SGC_WAIT_INTERVAL=0.01 "$TMPDIR/init.sh" "$@"
	echo "PASS: $name"
}

# 1. Daemon absent -> start exits 0 without creating PIDFILE
PID1="$TMPDIR/absent.pid"
run_case "daemon_absent" "$TMPDIR/no-such-daemon" "$PID1" start
[ ! -e "$PID1" ]

# 2. Daemon present -> start, stop, restart
MOCK_DAEMON="$TMPDIR/mock-daemon.sh"
cat > "$MOCK_DAEMON" <<'EOF'
#!/bin/sh
sleep 30
EOF
chmod +x "$MOCK_DAEMON"

PID2="$TMPDIR/present.pid"
run_case "daemon_present_start" "$MOCK_DAEMON" "$PID2" start
[ -r "$PID2" ]
p1="$(cat "$PID2")"
kill -0 "$p1"

run_case "daemon_present_restart" "$MOCK_DAEMON" "$PID2" restart
[ -r "$PID2" ]
p2="$(cat "$PID2")"
[ "$p1" != "$p2" ]
kill -0 "$p2"

run_case "daemon_present_stop" "$MOCK_DAEMON" "$PID2" stop
[ ! -e "$PID2" ]

# 3. Stale PID -> start cleans stale PID and starts daemon
PID3="$TMPDIR/stale.pid"
printf '999999\n' > "$PID3"
run_case "stale_pid_start" "$MOCK_DAEMON" "$PID3" start
[ -r "$PID3" ]
p3="$(cat "$PID3")"
[ "$p3" != "999999" ]
kill -0 "$p3"
run_case "stale_pid_stop" "$MOCK_DAEMON" "$PID3" stop
[ ! -e "$PID3" ]

# 4. SGC readiness timeout/failure -> start exits non-zero without creating PIDFILE
PID4="$TMPDIR/sgc-timeout.pid"
sed \
	-e "s|^DAEMON=.*|DAEMON=$MOCK_DAEMON|" \
	-e "s|^PIDFILE=.*|PIDFILE=$PID4|" \
	"$INIT_SCRIPT" > "$TMPDIR/init.sh"
chmod +x "$TMPDIR/init.sh"
if SGC_PROC_UNIX="$PROC_UNIX_EMPTY" SGC_WAIT_ATTEMPTS=2 SGC_WAIT_INTERVAL=0.01 "$TMPDIR/init.sh" start; then
	echo "FAIL: sgc_readiness_timeout should have failed" >&2
	exit 1
fi
[ ! -e "$PID4" ]
echo "PASS: sgc_readiness_timeout"

# 5. Invalid arg usage -> exits non-zero with Usage message
if "$TMPDIR/init.sh" bogus 2>"$TMPDIR/usage.err"; then
	echo "FAIL: invalid_usage should have failed" >&2
	exit 1
fi
grep -q "Usage:" "$TMPDIR/usage.err"
echo "PASS: invalid_usage"

echo "ALL_PASS"
