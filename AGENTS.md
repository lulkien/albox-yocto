# Agent guide

This guide is the shared source of truth for coding agents in this repository.
Claude Code should follow it through [`CLAUDE.md`](CLAUDE.md). The human setup
and image overview is in [`README.md`](README.md).

## Workspace layout

- `meta-albox/` is the `albox` distribution and shared layer (priority 7,
  Scarthgap). It provides `albox-image-headless`, `albox-image-graphics`, shared
  `dropbear` and `init-ifupdown` appends, and the
  `simple-graphics-controller` recipe. Its default build template is in
  `conf/templates/default/`.
- `meta-solovox/` is the Solovox Z8Pro BSP (priority 8; depends on `core`,
  `openembedded-layer`, and `albox`). It contains the Ophub 6.18.53 kernel,
  X98H U-Boot, Panfrost/KMSRO Mesa settings, WIC layout and disk ID class,
  hostname/fstab settings, and the `solovox-image-*` compatibility aliases.
- `scripts/` contains `setup-layers.sh`, `yocto-docker.sh`, and
  `bitbake-mcp-init.sh`. `docker/Dockerfile` defines the Debian Bookworm host
  image `solovox-yocto-host:scarthgap`.
- `poky/`, `meta-openembedded/`, and `meta-raspberrypi/` are pinned external
  checkouts managed by `scripts/setup-layers.sh`. The repository root is also
  the BitBake build directory: `conf/`, `downloads/`, `sstate-cache/`, `tmp/`,
  `cache/`, and `workspace/` live here and are ignored by git.
- `/home/kiewn/Projects/alpine-build` is a separate repository; do not modify it
  from this workspace.

## Distro and build defaults

`meta-albox/conf/distro/albox.conf` defines Albox Linux 1.0, based on Poky, with
musl, IPK packages, `INIT_MANAGER = "mdev-busybox"`, and
`NO_RECOMMENDATIONS = "1"`. Yocto uses `PACKAGE_CLASSES = "package_ipk"` for
rootfs assembly; target images ship `apk-tools` rather than `opkg`. The
explicit `DISTRO_FEATURES` list is
`acl ext2 ipv4 ipv6 largefile multiarch opengl pcmcia usbgadget usbhost`; it
replaces Poky's defaults. Add a distro feature to that list when needed. The
distro removes `systemd`, `x11`, `wayland`, and `bluetooth`.

The target APK database starts empty, so Yocto-installed base packages are not
registered in `/lib/apk/db/installed`. No APK repository is configured by
default. Use a project-built feed; Alpine's main repositories can try to replace
Yocto's musl, BusyBox, or OpenSSL components and may leave the board unbootable.
Use `--no-deps` only with careful manual dependency management. HTTPS feeds
require trusted certificates; the image includes `ca-certificates`.
`update-alternatives-opkg` is only the alternatives helper, not the `opkg`
package manager.

The default template sets the weak defaults `MACHINE ??= "solovox-z8pro"` and
`DISTRO ??= "albox"`; it also enables `rm_work` through `INHERIT` in
`local.conf.sample`. Local build settings can override these defaults.

## Build workflow

Prefer the configured `bitbake-mcp` tools for recipe builds and devtool work.
The host configuration at `~/.config/bitbake-mcp.toml` points to this
repository's `scripts/bitbake-mcp-init.sh` and the repository root. Pass
`build_dir="/home/kiewn/Projects/yocto"` explicitly to MCP tools, since an
already-running MCP server may have cached the old path. That script runs each
command in `solovox-yocto-host:scarthgap`; its detached watchdog removes a
per-call container if the MCP client cancels the command. Use `job_wait` for a
detached job (typically commands taking over 50 seconds); do not retry a
`BUSY` response. Judge completion by `ok` and `exit_code`, and use the returned
digest/log to investigate failures. Never run `clean`, `cleansstate`, or
`cleanall` without explicit authorization.

For BitBake commands not exposed through MCP, start the manual container:

```sh
./scripts/setup-layers.sh
./scripts/yocto-docker.sh bash
set +u
TEMPLATECONF=/home/kiewn/Projects/yocto/meta-albox/conf/templates/default \
  source poky/oe-init-build-env .
set -u
```

This manual shell is appropriate for `bitbake-layers`, parse/dependency graph
inspection, environment inspection, and command-line machine overrides. Use
`MACHINE=raspberrypi5 bitbake ...` or `MACHINE=solovox-z8pro bitbake ...` to
switch boards without editing `local.conf`. `bitbake-mcp` uses the machine from
`conf/local.conf` because its Docker invocation does not pass `MACHINE`.
Keep board-specific recipes and overrides in the relevant BSP layer.

The host container ships `openssh-client` and mounts the host `~/.ssh`
read-only at `/home/builder/.ssh`; bitbake-mcp's `devtool_deploy_target` passes
`-c` (no host key checking) by default, so no known_hosts or agent socket is
needed. An interactive ssh from the manual shell cannot persist new host keys
(read-only mount, warning only) and deploys are unaffected because devtool uses
`UserKnownHostsFile=/dev/null`.

Useful non-building checks:

```sh
bitbake-layers show-layers
bitbake -p
MACHINE=solovox-z8pro bitbake -g albox-image-headless albox-image-graphics
MACHINE=raspberrypi5 bitbake -g albox-image-headless albox-image-graphics
```

Build an image through MCP with `bitbake_recipe(recipe="albox-image-graphics")`
(or `albox-image-headless`). Check output under
`tmp/deploy/images/<machine>/`. For Solovox graphics builds, the IPK
manifest names GBM `libgbm1` (renamed by `debian.bbclass`); expected graphics
packages also include `libegl-mesa`, `libgles2-mesa`, `mesa-megadriver`, and
`ttf-dejavu-sans`. Check repository changes with `git status --short`.

## Known constraints and caveats

- The upstream Ophub URL for kernel `6.18.53.tar.gz` currently returns 404.
  This workspace has a SHA-256-verified copy in `downloads/6.18.53.tar.gz`
  and its `.done` metadata. Do not delete or tidy these downloads, including
  temporary files, or run `cleanall` on `linux-solovox-bsp`.
- `linux-solovox-bsp` is a monolithic recipe, not a kernel-class build. It
  packages the prebuilt kernel, DTBs (including the Z8Pro Ethernet PHY overlay),
  extlinux configuration, and `/lib/modules/6.18.53-ophub` together. It provides
  the kernel virtual packages but does not produce `kernel-module-*`
  subpackages or support `KERNEL_MODULE_AUTOLOAD`.
- Keep the Solovox boot identifiers synchronized if they change: machine config
  and `solovox-wic-diskid.bbclass` set MBR ID `abcd1234`; extlinux uses
  `PARTUUID=abcd1234-01`; the WIC layout and `base-files` fstab use rootfs UUID
  `9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90`.
- `simple-graphics-controller` is built from its pinned source and Cargo crate
  checksums using the pinned Scarthgap Rust layer in `meta-lts-mixins/`.
  It is included in the Solovox graphics image and started at boot through its
  `/etc/rc5.d/S90simple-graphics-controller` link; it is not added to the
  Raspberry Pi image.
- With `NO_RECOMMENDATIONS = "1"`, Raspberry Pi firmware packages are omitted.
  Accepting their license requires
  `LICENSE_FLAGS_ACCEPTED:append = " synaptics-killswitch"` in `local.conf`.
