#!/bin/sh
# Board smoke for the T726 Wayland PoC image. Stream this file to z8 over ssh;
# it is never installed into the root filesystem.
set -u

RUN_TAG="wayland-smoke-$$"
RUN_DIR="/run/${RUN_TAG}"
COMPOSITOR_LOG="${RUN_DIR}/compositor.log"
CLIENT_LOG="${RUN_DIR}/client.log"
DETAILS="${RUN_DIR}/details"
COMPOSITOR_PID=""
CLIENT_PID=""
WATCHDOG_PID=""

note() {
    printf '%s\n' "$*"
}

detail() {
    printf '%s\n' "$*" >> "$DETAILS" 2>/dev/null || true
}

fail() {
    note "SMOKE_FAIL $*"
    note "--- diagnostics ---"
    cat "$DETAILS" 2>/dev/null || true
    note "--- compositor log ---"
    cat "$COMPOSITOR_LOG" 2>/dev/null || true
    note "--- client log ---"
    cat "$CLIENT_LOG" 2>/dev/null || true
    note "--- end diagnostics ---"
    exit 1
}

cleanup() {
    status=$?
    if [ -n "$WATCHDOG_PID" ]; then
        kill "$WATCHDOG_PID" 2>/dev/null || true
        wait "$WATCHDOG_PID" 2>/dev/null || true
    fi
    if [ -n "$CLIENT_PID" ]; then
        kill "$CLIENT_PID" 2>/dev/null || true
        wait "$CLIENT_PID" 2>/dev/null || true
    fi
    if [ -n "$COMPOSITOR_PID" ]; then
        kill "$COMPOSITOR_PID" 2>/dev/null || true
        wait "$COMPOSITOR_PID" 2>/dev/null || true
    fi
    rm -rf "$RUN_DIR"
    exit $status
}

check_build() {
    [ -n "${EXPECTED_BUILD:-}" ] || fail "EXPECTED_BUILD is unset"
    actual=""
    if [ -r /etc/albox-build ]; then
        read -r actual < /etc/albox-build || true
    fi
    [ "$actual" = "$EXPECTED_BUILD" ] || \
        fail "build stamp mismatch observed=${actual:-missing} expected=$EXPECTED_BUILD"
    note "BUILD_OK build=$actual"
}

is_installed() {
    opkg status "$1" 2>/dev/null | grep -q '^Status: install ok installed$'
}

find_loader() {
    loader=""
    for candidate in /lib/ld-musl-aarch64.so.1 /lib/ld-musl-x86_64.so.1 \
                     /lib/ld-musl-arm.so.1 /lib/ld-musl-riscv64.so.1; do
        if [ -x "$candidate" ]; then
            loader="$candidate"
            return 0
        fi
    done
    return 1
}

check_links() {
    binary="$1"
    "$loader" --list "$binary" > "$RUN_DIR/loader.out" 2>&1
    loader_status=$?
    loader_output=$(cat "$RUN_DIR/loader.out")
    if [ "$loader_status" -ne 0 ]; then
        fail "loader --list failed for $binary status=$loader_status: $loader_output"
    fi
    unresolved=$(grep 'not found' "$RUN_DIR/loader.out" 2>/dev/null || true)
    [ -z "$unresolved" ] || fail "unresolved libraries in $binary: $unresolved"
    detail "linked $binary"
}

preflight() {
    [ "$(id -u)" = "0" ] || fail "run as root over ssh"

    for package in seatd wayland wayland-utils albox-compositor; do
        is_installed "$package" || fail "package not installed: $package"
    done
    note "PACKAGES_OK"

    compositor=/usr/bin/albox-compositor
    client=/usr/bin/wayland-info
    [ -x "$compositor" ] || fail "missing executable $compositor"
    [ -x "$client" ] || fail "missing executable $client"

    find_loader || fail "no supported musl dynamic loader found"
    check_links "$compositor"
    check_links "$client"
    note "LINK_OK"

    libseat=""
    for candidate in /usr/lib/libseat.so.1 /lib/libseat.so.1; do
        [ -e "$candidate" ] && libseat="$candidate"
    done
    [ -n "$libseat" ] || fail "libseat.so.1 missing"
    detail "libseat=$libseat"

    for library in /usr/lib/libwayland-client.so.0 /usr/lib/libwayland-server.so.0; do
        [ -e "$library" ] || fail "missing $library"
    done
    note "LIBS_OK"

    card=""
    for candidate in /dev/dri/card[0-9]*; do
        [ -c "$candidate" ] && card="$candidate" && break
    done
    render=""
    for candidate in /dev/dri/renderD[0-9]*; do
        [ -c "$candidate" ] && render="$candidate" && break
    done
    [ -n "$card" ] || fail "no character device /dev/dri/card*"
    note "DRM_DEVICES_OK card=$card render=${render:-missing}"

    event=""
    for candidate in /sys/class/input/event[0-9]*; do
        [ -r "$candidate/name" ] || continue
        name=$(cat "$candidate/name" 2>/dev/null || true)
        case "$name" in
            *sunxi-ir*) event="/dev/input/${candidate##*/}"; break ;;
        esac
    done
    detail "ir_event=${event:-none}"

    input_record=""
    for candidate in /run/udev/data/c13:*; do
        if [ -f "$candidate" ]; then
            input_record="$candidate"
            break
        fi
    done
    [ -n "$input_record" ] || fail "no /run/udev/data/c13:* input record for libinput"
    note "INPUT_UDEV_OK record=$input_record"

    gpu_records=""
    for candidate in /run/udev/data/c226:*; do
        if [ -f "$candidate" ]; then
            gpu_records="$gpu_records $candidate"
        fi
    done
    detail "gpu_udev_records=${gpu_records:-none} (diagnostic only; compositor has card0 fallback)"
}

seatd_running() {
    pidof seatd >/dev/null 2>&1
}

seat_socket_ready() {
    [ -S /run/seatd.sock ] || [ -S /tmp/seatd.sock ] || [ -S "${XDG_RUNTIME_DIR:-/nonexistent}/seatd.sock" ]
}

start_seatd() {
    if seatd_running; then
        note "SEATD_OK existing"
        return
    fi
    /etc/init.d/seatd start >> "$DETAILS" 2>&1 || fail "stock /etc/init.d/seatd start failed"
    polls=0
    while ! seatd_running && [ "$polls" -lt 50 ]; do
        sleep 0.1
        polls=$((polls + 1))
    done
    seatd_running || fail "seatd did not stay running after stock init"
    note "SEATD_OK started (stock init, no boot changes)"
}

wait_for_marker() {
    marker="$1"
    limit="$2"
    polls=0
    while [ "$polls" -lt "$limit" ]; do
        if grep -q "$marker" "$COMPOSITOR_LOG" 2>/dev/null; then
            return 0
        fi
        if ! kill -0 "$COMPOSITOR_PID" 2>/dev/null; then
            fail "compositor exited before $marker"
        fi
        sleep 0.1
        polls=$((polls + 1))
    done
    fail "timed out waiting for $marker"
}

start_and_probe() {
    if pidof simple-graphics-controller >/dev/null 2>&1; then
        fail "simple-graphics-controller holds DRM; stop it by hand, then rerun"
    fi

    start_seatd

    mkdir -p "$RUN_DIR"
    chmod 0700 "$RUN_DIR"
    : > "$COMPOSITOR_LOG"
    : > "$CLIENT_LOG"

    XDG_RUNTIME_DIR="$RUN_DIR"
    export XDG_RUNTIME_DIR
    WAYLAND_DISPLAY=albox-compositor-0
    export WAYLAND_DISPLAY
    LIBSEAT_BACKEND=seatd
    export LIBSEAT_BACKEND
    unset ALBOX_BOARD_CLIENT

    for candidate in /run/seatd.sock /tmp/seatd.sock "$RUN_DIR/seatd.sock"; do
        if [ -S "$candidate" ]; then
            SEATD_SOCK="$candidate"
            export SEATD_SOCK
            detail "SEATD_SOCK=$SEATD_SOCK"
            break
        fi
    done

    "$compositor" > "$COMPOSITOR_LOG" 2>&1 &
    COMPOSITOR_PID=$!
    note "COMPOSITOR_STARTED pid=$COMPOSITOR_PID"

    polls=0
    while [ "$polls" -lt 100 ] && [ ! -S "$RUN_DIR/albox-compositor-0" ]; do
        if ! kill -0 "$COMPOSITOR_PID" 2>/dev/null; then
            fail "compositor exited before opening Wayland socket"
        fi
        sleep 0.1
        polls=$((polls + 1))
    done
    [ -S "$RUN_DIR/albox-compositor-0" ] || fail "Wayland socket was not created"

    wait_for_marker 'BOARD_DRM_HDMI connector=' 100
    if grep -q 'BOARD_DRM_FATAL initialize HDMI output:' "$COMPOSITOR_LOG" 2>/dev/null; then
        fail "compositor rejected the HDMI plane format"
    fi
    wait_for_marker 'BOARD_DRM_MODE connector=' 100
    grep -q 'BOARD_DRM_MODE connector=' "$COMPOSITOR_LOG" 2>/dev/null || \
        fail "BOARD_DRM_MODE missing after initialize_output"
    mode_line=$(grep 'BOARD_DRM_MODE connector=' "$COMPOSITOR_LOG" 2>/dev/null || true)
    note "KMS_MODE_OK $mode_line"

    "$client" > "$CLIENT_LOG" 2>&1 &
    CLIENT_PID=$!
    (
        polls=0
        while [ "$polls" -lt 100 ]; do
            if ! kill -0 "$CLIENT_PID" 2>/dev/null; then
                exit 0
            fi
            sleep 0.1
            polls=$((polls + 1))
        done
        kill "$CLIENT_PID" 2>/dev/null || true
        exit 1
    ) &
    WATCHDOG_PID=$!
    wait "$WATCHDOG_PID"
    watchdog_status=$?
    WATCHDOG_PID=""
    [ "$watchdog_status" -eq 0 ] || fail "wayland-info client did not exit in time"
    wait "$CLIENT_PID"
    client_status=$?
    CLIENT_PID=""
    [ "$client_status" -eq 0 ] || fail "wayland-info exited $client_status"
    note "WAYLAND_CLIENT_OK"

    kill -0 "$COMPOSITOR_PID" 2>/dev/null || fail "compositor exited after client"
    seatd_running || fail "seatd exited during smoke"
    note "PROCESSES_ALIVE_OK"
}

trap cleanup EXIT INT TERM

check_build
mkdir -p "$RUN_DIR" || exit 1
chmod 0700 "$RUN_DIR" || exit 1
: > "$DETAILS" || exit 1
preflight
start_and_probe

note "COMPOSITOR_LINK_START_OK build=$EXPECTED_BUILD"
exit 0
