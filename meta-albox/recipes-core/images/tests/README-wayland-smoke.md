# Wayland PoC board smoke (z8)

`smoke_wayland_z8.sh` is a BusyBox-shell check that is streamed to the board
over ssh; it is not installed into the image. Run it from the repository root
as root over ssh:

```sh
ssh z8 "EXPECTED_BUILD=20261212032149 sh -s" < meta-albox/recipes-core/images/tests/smoke_wayland_z8.sh
```

`20261212032149` is the `/etc/albox-build` stamp inspected from the T726 WIC
that was flashed to the board. Read the stamp from the deployed WIC before
running; never guess it or change it to hide an older image. A wrong stamp such
as `20261210233102` fails immediately with
`SMOKE_FAIL build stamp mismatch observed=... expected=...` and makes no
runtime changes.

Stop `simple-graphics-controller` by hand if it is running: it holds DRM
master and the smoke refuses to compete with it. The script never stops SGC,
changes boot links, changes device permissions, or writes persistent files to
the target. It creates a private `0700` directory under `/run`, starts a
per-run compositor child, and its cleanup trap kills and waits only for the
compositor and Wayland client/watchdog it launched. Starting the stock seatd
init script when no daemon is running may write `/tmp/seatd-start-notify`;
`/tmp` is tmpfs, so that is not persistent. A pre-existing seatd is left
running.

## Gates

- `BUILD_OK` — exact `/etc/albox-build` match, before any side effect.
- `PACKAGES_OK`, `LINK_OK`, `LIBS_OK` — `opkg` status for seatd, wayland,
  wayland-utils and albox-compositor; the musl loader `--list` exits 0 and
  resolves both binaries with no `not found` entry; `libseat.so.1` and the
  Wayland 1.22 SONAME libraries `libwayland-client.so.0` and
  `libwayland-server.so.0` exist and resolve. `.so.1` is not the SONAME in this
  image and is deliberately not checked.
- `DRM_DEVICES_OK`, `INPUT_UDEV_OK` — DRM character devices and an input
  `/run/udev/data/c13:*` record for libinput. Missing GPU `c226:*` records are
  diagnostic only: this image's mdev hook emits input records and the
  compositor falls back to `/dev/dri/card0`.
- `SEATD_OK` — existing seatd or a successful start through the stock init
  script, without touching boot services.
- `KMS_MODE_OK` — the log contains `BOARD_DRM_HDMI ... mode=...` and
  `BOARD_DRM_MODE ...` after `initialize_output`. HDMI/EGL/format lines alone
  are not sufficient.
- `WAYLAND_CLIENT_OK` — a real `wayland-info` client connects to
  `albox-compositor-0` and exits 0 inside a bounded watchdog; the board's
  BusyBox has no `timeout` applet.
- `PROCESSES_ALIVE_OK` — compositor and seatd survive the client.

Only then does the script print:

```text
COMPOSITOR_LINK_START_OK build=20261212032149
```

Any failed gate prints `SMOKE_FAIL`, the collected diagnostics, compositor log
and client log, then exits nonzero. No success line is printed on failure.

## Current expected result

The binary in the inspected image reaches `BOARD_DRM_HDMI`, `BOARD_DRM_EGL`
and `BOARD_DRM_FORMAT`, then fails with:

```text
BOARD_DRM_FATAL initialize HDMI output: No supported plane buffer format found
```

That is the correct current smoke result: nonzero exit with the fatal line and
no `COMPOSITOR_LINK_START_OK`. T723 owns the plane-format/mode fix in the
compositor source. Once a fixed compositor is built and deployed to a board
still stamped `20261212032149`, the same ssh command may print the success
line. Only a real board transcript, posted by the manager, is evidence for
T727; mocked output is not.

This smoke proves linking, startup, KMS mode initialization and a Wayland
client connection. It does not prove two presented frames, a physical remote
key path, or vt lease/chvt behaviour; those belong to T723.
