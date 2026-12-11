# Agent guide

This guide is the shared source of truth for coding agents in this repository.
Claude Code should follow it through [`CLAUDE.md`](CLAUDE.md). The human setup
and image overview is in [`README.md`](README.md).

## Workspace layout

- `meta-albox/` is the `albox` distribution and shared layer (priority 7,
  Scarthgap). It provides `albox-image-headless`, `albox-image-simple-graphics`, shared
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
- `poky/`, `meta-openembedded/`, `meta-raspberrypi/`, `meta-lts-mixins/`,
  `meta-clang/`, and `meta-flutter/` are git submodules: `.gitmodules` holds
  their URLs and the gitlinks hold the exact commits used by the build.
  `scripts/setup-layers.sh` only initializes/updates them; it has no pin table.
  The repository root is also the BitBake build directory: `conf/`,
  `downloads/`, `sstate-cache/`, `tmp/`, `cache/`, and `workspace/` live here
  and are ignored by git.
- `/home/kiewn/Projects/alpine-build` is a separate repository; do not modify it
  from this workspace.

## Distro and build defaults

`meta-albox/conf/distro/albox.conf` defines Albox Linux 1.0, based on Poky, with
musl, IPK packages, `INIT_MANAGER = "mdev-busybox"`, and
`NO_RECOMMENDATIONS = "1"`. Yocto uses `PACKAGE_CLASSES = "package_ipk"` for
rootfs assembly; the target package manager is `opkg` with a populated status
database. The explicit `DISTRO_FEATURES` list is
`acl ext2 ipv4 ipv6 largefile multiarch opengl pcmcia usbgadget usbhost`; it
replaces Poky's defaults. Add a distro feature to that list when needed. The
distro removes `systemd`, `x11`, `wayland`, and `bluetooth`.

Packages on the target are installed from `.ipk` archives with `opkg`. Use
packages built in this project; Alpine's main repositories can try to replace
Yocto's musl, BusyBox, or OpenSSL components and may leave the board unbootable.
HTTPS feeds require trusted certificates; the image includes `ca-certificates`.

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
MACHINE=solovox-z8pro bitbake -g albox-image-headless albox-image-simple-graphics
MACHINE=raspberrypi5 bitbake -g albox-image-headless albox-image-simple-graphics
```

Build an image through MCP with `bitbake_recipe(recipe="albox-image-simple-graphics")`
(or `albox-image-headless`). Check output under
`tmp/deploy/images/<machine>/`. For Solovox graphics builds, the IPK
manifest names GBM `libgbm1` (renamed by `debian.bbclass`); expected graphics
packages also include `libegl-mesa`, `libgles2-mesa`, `mesa-megadriver`, and
`ttf-dejavu-sans`. Check repository changes with `git status --short`.

## Submodule workflow

Clone with `git clone --recurse-submodules --shallow-submodules`, or clone and
run `./scripts/setup-layers.sh` once. The wrapper absorbs any standalone layer
clone in place, syncs the configured URLs and checks out the pinned gitlinks;
it does not re-download existing clones. Set local config
`git config status.submodulesummary true` to see submodule state in `git status`.

After `git switch` or `git merge --squash` changes a gitlink, run
`git submodule update --init --depth 1` (or `./scripts/setup-layers.sh`) before
building or checking `git status --short`. A stale submodule shows as
`M <layer>` until updated. `ignore = dirty` in `.gitmodules` keeps untracked
build output inside a layer out of the superproject status. Switching to a
branch predating T658 may need `git submodule deinit --all -f` first. To point a
layer at a fork, change its `url =` line in `.gitmodules`, run
`git submodule sync -- <layer>` (or the wrapper), then update that gitlink on the
branch.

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

## Lessons learned (do not repeat these mistakes)

Each item is a defect or wrong turn that cost the human a flash or a reboot.
Rows: T-numbers in the board.

### Design rules
- **Common code lives once.** Put shared behavior in a common file (for example
  `meta-albox/recipes-core/images/albox-image-common.inc`) that platform and
  image recipes `require`. Never keep a copy on both sides. When making
  something common, edit both ends in the same row and add a test that fails if
  a copy returns. T636 (MP) and T638 (non-MP) each carried a copy of the boot
  cleanup, the copies drifted, and the non-MP copy removed the proc/sysfs
  mounts.
- **Non-MP uses the same architecture as MP.** Same initramfs, read-only lower
  rootfs, writable overlay on the data partition, `/home` and `/root` from
  data, same lower-ID and upgrade flow. They differ only in configuration and
  service defaults (Dropbear on or off, root password, reset tooling defaults).
  No non-MP-only boot code and no interim persistence helpers. nftables is on
  in both.
- **Everything written after boot lives in the data overlay, not in the
  rootfs**, so a rootfs change keeps user data. Persistent identity (SSH host
  key) needs a stable data path because MP overlay uppers are keyed by the lower
  ID and go dormant when the rootfs changes.
- **Flash mode is still used for the single-rootfs layout.** `albox-upgrade`
  covers only the duo (A/B) layout, so flash-mode rows are not obsolete.
- **Analyze first.** Every defect, reopen or fix goes analyst, then
  counter-analyst, then coder. The manager never sends a quick fix straight to
  the coder. Each quick fix this session introduced the next defect.

### Boot and init
- **Mount order in BusyBox `inittab`:** proc first, then sysfs, then
  `remount,ro /`, devpts, `mount -a`. BusyBox `mount` reads `/proc/mounts`, so
  any mount before proc prints "can't read /proc/mounts" and the root remount
  fails. Only remove a sysinit mount line when the same mount is already
  provided earlier by initramfs or by `fstab` in the final image, and assert
  proc and sysfs are each mounted exactly once.
- **No `devtmpfs` sysinit line** on this kernel: `CONFIG_DEVTMPFS_MOUNT=y`
  already mounts it, so a second mount prints "Resource busy".
- **If `/sys` is not mounted, Mesa cannot read device info** and glmark2
  silently falls back to softpipe. Always check `mount | grep sysfs` before
  blaming the GPU driver.
- **Panfrost is a module (`CONFIG_DRM_PANFROST=m`)** and nothing loaded it at
  boot. Autoload through `/etc/modules-load.d/panfrost.conf` plus
  `modutils-initscripts` (`S05modutils.sh`). `linux-solovox-bsp` does not
  support `KERNEL_MODULE_AUTOLOAD`.
- **Hardware graphics proof means `GL_RENDERER: Mali-G31 (Panfrost)` and a
  score** (about 140 for `glmark2-es2-drm -b build`), never softpipe.
  `simple-graphics-controller` holds DRM master of `card0`, so stop it
  (`/etc/init.d/simple-graphics-controller stop`), run glmark2, start it again.
- **`albox-upgrade` rewrites only `LINUX`/`FDT`/`INITRD` lines that already
  exist in the target `extlinux` label.** MP images have an `INITRD` line, old
  non-MP images had none, so upgrading between them fails. This disappears once
  both images share the same boot chain (T640).
- **wic:** the duo layout needs `--no-fstab-update` so wic does not rewrite
  the fstab. Duo `fstab` must be slot-neutral: no `/rootfs-B`, one `LABEL=data`,
  one `LABEL=boot`.

### Shell scripts and services in images
- **This image's BusyBox has no `install` applet.** Do not use `install` in
  scripts that run on the target. Use `mkdir -p`, `chmod`, `umask`.
- **Never let a helper abort a service start.** `/etc/init.d/dropbear` runs
  under `set -e`; a helper called as `$(helper)` that exits non-zero kills
  Dropbear and SSH never comes up (`install: not found`). Key-path helpers
  always fall back (for example `/run/dropbear`) and the service still starts.
- **Tests must execute generated scripts**, under the image's BusyBox with a
  fake `/proc/mounts` and `/mnt/data`, for the present, missing and broken
  cases. A test that only greps the generated text missed this bug.
- **The root filesystem is read-only**, so `/run` is a tmpfs: anything written
  to `/run` is regenerated every boot (this is why the Dropbear host key
  changed each boot).

### Firewall (nftables, T632)
- The rate-limited echo-request rules must come before
  `ct state established,related accept`: an ICMP echo with the same id is
  ESTABLISHED in conntrack and would bypass the limit.
- Keep `ct state invalid drop`, name the three ICMPv6 ND types, accept only
  DHCPv4/DHCPv6 replies, loopback and `tcp dport 22`.
- Load `nf_tables nft_ct nft_limit`, run `nft -c -f` before `nft -f`, start
  before networking. No `linenoise` recipe: use
  `PACKAGECONFIG:pn-nftables = "mini-gmp readline"`.

### Build, flash, proof
- **Build with ONE `bitbake` invocation.** Two (`-f -c rootfs`, then the
  image) leave `/etc/albox-build` older than the deploy stamp and confuse the
  reviewer and the human.
- **Flash straight from `tmp/deploy/images/solovox-z8pro/`.** The `.wic` and
  `.wic.bmap` symlinks point at the latest build. Do not stage copies of the
  image anywhere. Never write to `nvme0n1`.
- **A board proof is the manager's job.** Reviewer sandboxes cannot run the
  board ssh expect script. The coder must not claim "ran-goal" without staging
  and the checks it lists. The manager posts the on-board result as a row
  comment and the reviewer then closes the row.
- **Never run privileged docker tests that touch the host `/dev`** and never
  change `/dev` permissions: the human had to reboot three times after a
  container set `/dev` to mode 600 (T622, T623). Tests that need devices go
  through the sandboxed qemu path.
- **Do not guess a boot is clean.** The manager cannot see the serial console;
  ask the human to read the first lines of console output after each flash.
- **Guard every bmap flash with the actual block device.** Check `lsblk` with the
  card inserted to identify its device, then run
  `test -b /dev/<disk> && sudo bmaptool copy --bmap <image>.wic.bmap <image>.wic /dev/<disk>`;
  never write to `nvme0n1`. A typo or non-block target can make `bmaptool`
  silently create a regular file in `/dev`, finish in a fraction of a second,
  and leave the board on its old image. After flashing, verify `/etc/albox-build`
  on the board. If `ls -l /dev/sd*` shows a disk-named entry beginning with `-`,
  it is a regular file and should be removed.
- **Inspect the deploy WIC before asking anyone to flash it.** Use `debugfs` to
  stat files that must be present or absent and read `/etc/albox-build` from the
  WIC root filesystem, so the requested flash is tied to the intended build.
- **Treat `git diff --check` reports in patch files carefully.** Space-before-tab
  on unified-diff context lines in `.patch` or patch-like files can be a false
  positive because the leading space is part of the patch format.
- **Write image metadata during rootfs postprocessing.** Writing a file inside
  `do_image` can change a task input while BitBake reparses and cause basehash-
  change errors; generate such files in rootfs postprocessing instead.
- **Do not run the existing privileged QEMU/loop harnesses.** Their Docker
  containers are privileged and can touch host `/dev`; use the safe replacement
  tracked by T646.
- **Keep the shared checkout single-writer.** Only one coder or reviewer may
  work in `/home/kiewn/Projects/yocto` at a time. The manager keeps the checkout
  on `main` whenever no row holds a task branch.

### Process (agentboard)
- Implementation turn cap: it counts per analyst turn. Branch
  `task-<id>-analyst-<n>-implement-<m>`: only `m` for the current `n` counts. A
  coder that counts old branches stops wrongly.
- An agent session that already finished a row ("completed, handed to
  reviewer") ignores a reopen of the same row. Start a fresh seat session for
  every reopen.
- Codex seats show an update dialog and a usage-limit stop; when Codex is out
  of quota fall back to agy (`gemini-4-hydrogen-low` coder,
  `gemini-4-neon-medium` reviewer). Roster: Codex analyst/counter-analyst Sol
  medium, Codex coder/reviewer Luna low.
- Watches fire on the manager's own comments and on a status the row already
  holds. Arm `wait` only for the states that mean something new.
- Pushes need per-case permission. Seats may fetch over ssh with the human's
  key but never push.
