# Multi-board Albox Yocto workspace

This repository provides a Yocto Scarthgap workspace with shared Albox
musl/IPK/BusyBox runtime and switchable board support. `meta-albox` owns
the distro, generic images and shared runtime recipes. `meta-solovox` is the
Solovox Z8Pro BSP; upstream `meta-raspberrypi` provides Raspberry Pi 5 support.
The existing `alpine-build` workspace remains a separate image builder.

For repository layout, distro constraints, agent instructions, and build
workflow details, see [`AGENTS.md`](AGENTS.md). Claude Code reads the same guide
through [`CLAUDE.md`](CLAUDE.md).

## First setup

The host needs Docker and Git. Yocto is built in a Debian 12 container so its
host dependencies do not need to be installed on the workstation. From this
directory:

```sh
./scripts/setup-layers.sh
./scripts/yocto-docker.sh bash
```

The first command checks out the Yocto Project `scarthgap` release,
`meta-openembedded`, and `meta-raspberrypi` at fixed commits. The clones are
ignored by this repository.
The Docker wrapper builds the host image on first use, mounts this workspace at
the same path inside the container, and runs as your host UID/GID.

Inside the container, initialize the build directory:

```sh
cd /home/kiewn/Projects/yocto
set +u
TEMPLATECONF=/home/kiewn/Projects/yocto/meta-albox/conf/templates/default \
  source poky/oe-init-build-env build
set -u
bitbake-layers show-layers
```

`oe-init-build-env` uses shell variables that conflict with `set -u`; keep
`nounset` disabled while sourcing it. The template selects machine
`solovox-z8pro`, distro `albox`, and both board layers. To switch boards
without editing configuration, prefix a command with `MACHINE=raspberrypi5` or
`MACHINE=solovox-z8pro`.

## Build images

```sh
bitbake albox-image-headless
bitbake albox-image-graphics
# Compatibility aliases remain available for the Solovox BSP:
bitbake solovox-image-headless
bitbake solovox-image-graphics
# Raspberry Pi 5:
MACHINE=raspberrypi5 bitbake albox-image-headless
```

The headless image is the minimal starting point. The graphics image adds Mesa
userspace, GBM, EGL, GLES, and DejaVu fonts; the BSP selects board-specific Mesa
drivers. Image artifacts are written under
`build/tmp/deploy/images/<machine>/`. The Solovox WIC
layout writes the Allwinner U-Boot SPL at 8 KiB and an ext4 root partition at
1 MiB, with the project’s fixed partition UUIDs and MBR disk identifier.

Yocto continues to use `PACKAGE_CLASSES = "package_ipk"` to assemble rootfs
images, but the target image ships the `apk-tools` package and `/sbin/apk`
instead of `opkg`. The image starts with an empty APK database; Yocto-installed
base packages are not registered in `/lib/apk/db/installed`. No APK repository is configured by
default, and HTTPS feeds require trusted certificates (`ca-certificates` is
included in the image).

```sh
echo 'https://your-project-feed.example/albox' >> /etc/apk/repositories
apk update
apk add your-package.apk
```

Use a feed built for this project. Alpine's main repositories are not a safe
drop-in source: because the empty APK database does not know about Yocto's
installed `musl`, BusyBox, and OpenSSL packages, dependency resolution may
replace core system libraries and binaries with incompatible Alpine builds.
That can make the board unbootable. `apk add --no-deps` can avoid dependency
replacement but requires careful manual dependency management. The
`update-alternatives-opkg` package, if present, supplies only the
`update-alternatives` helper; it is not the `opkg` package manager.

## Machine and BSP details

The Solovox machine config selects the Cortex-A53 tuning, Ophub's pinned 6.18.53 BSP
kernel and X98H U-Boot. Mainline kernel support is not substituted: the board's
wired Ethernet relies on H618 vendor BSP support. The layer compiles and applies
the Z8Pro overlay that changes the Ethernet PHY's MDIO address to zero. Its
kernel recipe packages the prebuilt kernel, DTBs, and module tree; it does not
inherit the kernel build class, so it does not create `kernel-module-*`
subpackage output or support `KERNEL_MODULE_AUTOLOAD`.

The upstream Ophub download URL for kernel 6.18.53 currently returns 404. Keep
the verified `build/downloads/6.18.53.tar.gz` cache (and its `.done` metadata);
do not delete it or run `cleanall` for `linux-solovox-bsp`.

The machine boots with `extlinux.conf` from the root filesystem and uses
BusyBox/mdev for device and init handling. This initial setup does not install
OpenRC. OpenRC can be evaluated later if service compatibility becomes a
requirement; existing Alpine OpenRC scripts need porting to Yocto packaging and
service conventions first.

The Raspberry Pi 5 machine is supplied by `meta-raspberrypi` and uses its
kernel, boot files, WIC layout, and VC4/V3D Mesa configuration. Because this
distro sets `NO_RECOMMENDATIONS = "1"`, the proprietary
`linux-firmware-rpidistro-*` and `bluez-firmware-rpidistro-*` packages are not
included by default, so onboard Wi-Fi and Bluetooth firmware is absent. If you
accept the firmware license, enable it with
`LICENSE_FLAGS_ACCEPTED:append = " synaptics-killswitch"` in local.conf.

To add another board, add its BSP layer to `bblayers.conf`, define a machine
configuration with its kernel, bootloader, storage format and machine
overrides, then verify both generic image recipes with `bitbake -p`, `bitbake
-g`, and `bitbake -e`. Keep board-specific recipes and overrides in that BSP.

## Optional graphics daemon

The current Yocto graphics image supplies the graphics libraries but does not
yet package `simple-graphics-controller`. Its Rust requirements exceed the
Rust version available in the base Scarthgap layers. To add it, add the
`scarthgap/rust` branch of `meta-lts-mixins`, enable the Rust layer, and generate
the crate dependency include with `cargo-update-recipe-crates`. The placeholder
recipe records the source pins and intentionally has a parse-time skip until
those prerequisites are added.

## Setup checks without building an image

To check layer parsing and image dependency graphs without fetching or compiling
an image:

```sh
bitbake-layers show-layers
bitbake -p
MACHINE=solovox-z8pro bitbake -g albox-image-headless albox-image-graphics
MACHINE=raspberrypi5 bitbake -g albox-image-headless albox-image-graphics
```

`bitbake -p` parses recipes; `bitbake -g` writes the dependency graph and
`pn-buildlist` into the current build directory. Neither command builds the
images. A full image build is a separate, potentially lengthy operation.

## bitbake-mcp

The installed host `bitbake-mcp` server uses
`~/.config/bitbake-mcp.toml`, with `init_script` set to
`/home/kiewn/Projects/yocto/scripts/bitbake-mcp-init.sh` and `build_dir` set to
`/home/kiewn/Projects/yocto/build`. The init script bridges BitBake and
devtool into the `solovox-yocto-host:scarthgap` container; a detached watchdog
removes the per-call container if the MCP client cancels a command.
