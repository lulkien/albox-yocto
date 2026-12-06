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
host dependencies do not need to be installed on the workstation. Clone this
workspace with its pinned layers and start the build container:

```sh
git clone --recurse-submodules --shallow-submodules <this-repository-url>
cd yocto
./scripts/setup-layers.sh
./scripts/yocto-docker.sh bash
```

An existing clone can skip `--recurse-submodules`: `setup-layers.sh` initializes
the six external layers from the pinned gitlinks in `.gitmodules`, and absorbs
any standalone clone in place without re-downloading it. `poky`,
`meta-openembedded`, `meta-raspberrypi`, `meta-lts-mixins`, `meta-clang` and
`meta-flutter` are submodules; after switching branches that change a gitlink,
run `git submodule update --init --depth 1` (or `setup-layers.sh`) again. The
Docker wrapper builds the host image on first use, mounts this workspace at the
same path inside the container, and runs as your host UID/GID.

Inside the container, use the repository root as the build directory:

```sh
cd /home/kiewn/Projects/yocto
set +u
TEMPLATECONF=/home/kiewn/Projects/yocto/meta-albox/conf/templates/default \
  source poky/oe-init-build-env .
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
`tmp/deploy/images/<machine>/`. The Solovox WIC
layout writes the Allwinner U-Boot SPL at 8 KiB and an ext4 root partition at
1 MiB, with the project’s fixed partition UUIDs and MBR disk identifier.

Yocto uses `PACKAGE_CLASSES = "package_ipk"` to assemble rootfs images, and the
target package manager is `opkg` with a populated status database
(`/var/lib/opkg/status`); Yocto-installed base packages are registered there.
Alpine's main repositories are not a safe drop-in source for packages: they
replace Yocto's `musl`, BusyBox, and OpenSSL with incompatible builds, which
can make the board unbootable. Use packages built in this project.

## Serve built images

A systemd user unit serves `tmp/deploy/images/` read-only over HTTP. Install and
start it from this repository on the host:

```sh
systemctl --user link "$PWD/scripts/yocto-images.service"
systemctl --user daemon-reload
systemctl --user enable --now yocto-images.service
systemctl --user is-active yocto-images.service
```

Browse `http://10.21.50.2:8080/solovox-z8pro/` or download a file directly with
`curl -sI http://10.21.50.2:8080/solovox-z8pro/<timestamped-name>`. The server
binds `0.0.0.0:8080`, so it answers on the LAN via `enp6s0` and also on
`tailscale0` and Docker bridge addresses when those networks are reachable.
Port 8080 must be free before starting the unit.

## Serve opkg package feeds

IPK feeds are built into `tmp/deploy/ipk/{all,cortexa53,solovox_z8pro}/`.
Yocto writes `/etc/opkg/base-feeds.conf` into images with `package-management`
during `do_rootfs`, using `ALBOX_OPKG_FEED_URI` from
`meta-albox/conf/distro/albox.conf` and `PACKAGE_FEED_ARCHS` from the Solovox
machine config. The default feed is baked into the image; no target-side edit
is needed.

Serve the feed with a separate systemd user unit. This does not repoint the
`:8080` image server or change its flash URLs:

```sh
systemctl --user link "$PWD/scripts/yocto-ipk.service"
systemctl --user daemon-reload
systemctl --user enable --now yocto-ipk.service
systemctl --user is-active yocto-ipk.service
```

`scripts/yocto-ipk.service` serves `tmp/deploy/ipk/` on `0.0.0.0:8081`; port
8081 must be free first. After a package rebuild, refresh the indexes so the
board sees the new versions:

```sh
./scripts/yocto-docker.sh bash -c 'set +u; . /home/kiewn/Projects/yocto/poky/oe-init-build-env /home/kiewn/Projects/yocto >/dev/null; set -u; bitbake package-index'
```

On the board, `opkg update` followed by `opkg install <package>` or `opkg list`
uses the three baked-in feeds. To use another host or port, override the single
variable in `conf/local.conf` before building the image:

```
ALBOX_OPKG_FEED_URI = "http://192.168.1.10:8081"
```

The override changes all three `src/gz` lines when the image is rebuilt. A
board that is already flashed keeps its old config until it gets the new
`/etc/opkg/base-feeds.conf`.

Build the image and its feed from the same checkout state. Installing packages
built from a different state can replace Yocto's musl, BusyBox or OpenSSL with
incompatible builds and break the board. The feed is unsigned, so serve it only
on a trusted network; Yocto `PACKAGE_FEED_SIGN` / `sign_ipk` can add signing
later.

The MP graphics image keeps `package-management`, but its three `src/gz` URLs
point at `${ALBOX_MP_APP_FEED_URI}` (default
`http://10.21.50.2:8081/mp-apps`) instead of the general feed. Override that
variable in `conf/local.conf` before building to move all three MP URLs. Use
the application-only publisher after rebuilding packages:

```sh
python3 scripts/publish-mp-app-feed.py
```

The publisher copies only packages named in
`scripts/mp-app-feed-allowlist.txt` from `tmp/deploy/ipk/` into
`tmp/deploy/ipk/mp-apps/{all,cortexa53,solovox_z8pro}/` and indexes them with
`opkg-make-index`. It refuses kernel, bootloader and base ABI names, and any
allowlisted application whose dependencies are neither installed in the MP
image nor themselves allowed. Publication is atomic: a refused publish leaves
the last good `Packages` index in place.

On an MP overlay root, `/usr/bin/opkg` is a guard around the packaged binary at
`/usr/libexec/albox-mp/opkg`. `opkg install` requires a writable overlay root
with a read-only ext4 lower mount and at least 16 MiB and 128 free inodes on
`/`; other subcommands pass through. This is an advisory preflight, not a
quota: root can bypass it and a postinstall can still exhaust the data
partition.

The config and a loopback feed can be checked without a board or an image
build:

```sh
python3 meta-solovox/tests/test_opkg_feed.py
python3 meta-solovox/tests/test_mp_app_feed.py
```

Use the timestamped artifact names (for example
`albox-image-graphics-solovox-z8pro-single.rootfs-YYYYmmddHHMMSS.rootfs.gz` for
the single layout), not the moving `.rootfs.wic` symlinks. Solovox builds
publish `.rootfs.gz` and `.rootfs.bmap` beside the WIC; with
`ALBOX_ROOTFS_LAYOUT = "single"` the bmap describes the uncompressed 2 GiB p1
image. `DEPLOY_DIR_IMAGE` is sstate-managed and keeps only the latest build of
each image, so an older URL can become 404 after a rebuild. Fetch and verify
the bmap and image pair before arming an update.

## Flash a Solovox p1 update

This section is for the single layout (`ALBOX_ROOTFS_LAYOUT = "single"`). The
image installs `albox-flash` only; `albox-upgrade` belongs to the duo layout.
On the board, arm a timestamped artifact from the image server, then reboot into
the `flash` extlinux label:

```sh
albox-flash http://10.21.50.2:8080/solovox-z8pro/<timestamped>.rootfs.gz
albox-flash --now http://10.21.50.2:8080/solovox-z8pro/<timestamped>.rootfs.gz
albox-flash --status
albox-flash --cancel
```

`--now` can follow the URL as well as precede it.

Arming validates the URL stamp and the bmap checksum, binds the update to the
boot disk's mmC CID, and requires `/etc/albox-rootfs-layout` to contain `single`
and p1 to be exactly 2147483648 bytes. It does not write the disk. On a
read-only root it briefly remounts read-write for the extlinux edit and restores
read-only. A missing or different layout stamp, or a 1 GiB p1, is refused before
any fetch or extlinux edit.

On an MP image with an active full-root overlay, every `albox-flash` mode refuses
before reading the selector, fetching the bmap, remounting or staging anything:
the `/boot` path in the merged root belongs to the upper, so even `--status`
would be misleading. To arm a single-layout update, boot the plain read-only
lower in safe mode by adding `albox.mp.safe=1` to the `APPEND` of the `bsp`
label in the physical p1 `extlinux.conf`. That boots ext4 `ro` with no overlay
upper; installed overlay packages are temporarily absent. `albox-flash` then
requires the root to be physical p1 on the disk bearing the selected CID, with
PARTUUID `abcd1234-01`, LABEL `rootfs` and the fixed 2 GiB geometry. It remounts
p1 read-write only for the selector edit, restores read-only and reads the
physical p1 `extlinux.conf` back before printing `ARMED`; the URL, bmap checksum
and CID must match. `--cancel` uses the same p1 gate and readback. A
pre-existing `extlinux.conf.new` is refused and never deleted by cleanup.

With `--now`, arming completes before the console asks `Reboot now and flash?
[y/N]`. Only an interactive `y` syncs and reboots into flash mode. An empty
answer, `n`, EOF, non-interactive stdin, a failed arm, or a failed reboot leaves
the board ARMED and prints the next steps: `reboot` to flash, or
`albox-flash --cancel` to disarm. `--now` is rejected with `--test`, `--status`
and `--cancel`, so dry runs and those modes keep their existing behavior.

Flash mode identifies the disk by CID, never trusts the kernel mmc number, and
checks p1's fixed 2 GiB geometry, PARTUUID, label and mounts before doing
anything. The shared `albox-common-writer` package feeds
`wget | gunzip | albox-flash-stream` and the C helper consumes the entire
uncompressed stream while writing only bmap-mapped 4 KiB blocks directly to p1;
unmapped holes are skipped, not zeroed. It hashes each mapped range while
writing, prints progress every ~10 s by input bytes
(`WRITE: progress <bytes>/<total> (<percent>%) elapsed=<elapsed>s`), then reads
the mapped ranges back, checks the ext4 label/UUID and mounts p1 `ro,noload` to
compare `/etc/albox-build` with the URL stamp before requesting a reboot. The
MBR, SPL at 8 KiB and p2 are never opened. The console reports one outcome:

- `WRITE-OK` then `REBOOT-REQUEST`: mapped ranges match the image and the build
  stamp agrees. Unmapped holes may still contain old bytes; they are unused by
  the written ext4 filesystem.
- `R:` then `REBOOT-REQUEST`: a pre-write failure restored `extlinux.conf.bak`
  and rebooted; no image was written.
- `H1:` no writes, no reboot. The target was unsafe; the next power-on enters
  flash mode again. Remove an extra card and power-cycle, or in a reader copy
  `extlinux.conf.bak` over `extlinux.conf` and restore `DEFAULT bsp`.
- `H2:` no reboot. The boot-config restore was interrupted; boot config on p1
  may be damaged. Use the reader recovery above.
- `H3:` no reboot or restore. The image stream, write or read-back failed;
  reflash the full WIC in a reader. p1 may be partially written; SPL and p2
  are untouched.

Without a card, the mock tests cover layout/geometry refusal and the focused
writer outcomes; the proof script builds a disposable WIC-layout loop disk with
an armed ext4 p1 and a sentinel p2, runs the outcomes in a privileged container,
and byte-compares p1, `[0, 1 MiB)` and p2:

```sh
python3 -m unittest discover \
  -s meta-solovox/recipes-core/flash-mode/tests -p 'test_flash_mode.py' -v

python3 meta-solovox/recipes-core/flash-mode/tests/test_flash_writer_loop.py --fixture

python3 meta-solovox/recipes-core/flash-mode/tests/test_flash_writer_loop.py \
  --wic tmp/deploy/images/solovox-z8pro/<timestamped>.wic \
  --rootfs tmp/deploy/images/solovox-z8pro/<timestamped>.rootfs.gz \
  --bmap tmp/deploy/images/solovox-z8pro/<timestamped>.rootfs.bmap
```

The target BusyBox suite needs the built initramfs and is part of the final
release proof:

```sh
ALBOX_REQUIRE_TARGET_BUSYBOX=1 python3 -m unittest discover \
  -s meta-solovox/recipes-core/flash-mode/tests -p 'test_target_busybox.py' -v
```

The final real-board check is manual: write a file to p2, arm and flash an
update, boot the new image, then confirm `/etc/albox-build` matches the armed
URL timestamp and the p2 file is still present.

## Update an inactive duo slot online

The duo layout (`ALBOX_ROOTFS_LAYOUT = "duo"`, the Solovox default) installs
`albox-upgrade` instead of `albox-flash`. It runs on the live system, not in the
RAM initramfs, and uses the same `albox-common-writer` bmap-aware writer. Fetch the
slot-neutral stamped payload (`<image>-solovox-z8pro-duo-rootfs-<14-digit-stamp>.rootfs.gz`,
or any safe `http://` URL serving it with a matching `.bmap`); `albox-upgrade`
detects the active slot automatically, writes the inactive slot, and preserves
the inactive partition's existing ext4 UUID and label (falling back to a random
UUID only if the partition had no readable ext4 UUID):

```sh
albox-upgrade http://10.21.50.2:8080/solovox-z8pro/<stamped>-duo-rootfs-<14-digit-stamp>.rootfs.gz
albox-upgrade --test <same-url>
```

The duo WIC uses 512-byte sectors and this fixed layout; the WIC ends at
sector 9963520 (4865 MiB) and p4 grows to fill the card at first boot:

| Partition | Start sector | Size (MiB) | Content |
| --- | --- | --- | --- |
| p1 | 2048 | 512 | shared ext4 boot, active (`boot`) |
| p2 | 1050624 | 2048 | rootfs-A |
| p3 | 5244928 | 2048 | rootfs-B |
| p4 | 9439232 | 256 initially | persistent data |

An old 128 MiB-p1 duo card cannot be upgraded in place: `albox-upgrade`
refuses it before any write and asks for a full-card `bmaptool` reflash with
the stamped duo WIC described below.

The tool finds the mounted root disk and its mmc CID, derives the active slot
from the root PARTUUID (`abcd1234-02` = A, `abcd1234-03` = B), and uses the other
slot as the target. It refuses unsafe URLs, a duplicate or
missing CID, a wrong disk ID, a mounted target, wrong partition PARTUUIDs or
geometry, invalid bmap ranges, and an inactive image whose layout, build stamp,
`/dev/root` fstab, or MP lower ID (`duo-<hash>`) is invalid.

After fetching and validating the bmap, the shared writer streams all 2 GiB of
input but writes and hashes only mapped blocks on the inactive partition,
verifies `ext4`, and restores the inactive partition's saved ext4 UUID and label
via `tune2fs`. The inactive root is mounted `ro,noload` to confirm its stamps
and copy its `/boot` tree into
p1 at `/slots/{A|B}/<stamp>/boot/`. Only then is the inactive label's `LINUX`,
`FDT` and `INITRD` path in the live `extlinux.conf` changed, together with
`DEFAULT` selecting that inactive label; the active label, its paths and both
`root=PARTUUID=` entries stay intact for manual rollback. The new selector is
atomically renamed and read back last, followed by `sync` and a single
`REBOOT-REQUEST`. Failed staging directories are removed on failure and swept
at the next upgrade. Before staging, the updater checks p1 capacity and prunes
only boot files no longer used by the active selector. The inactive selector
entry may point to an old, removed tree during staging; DEFAULT continues to
name the active slot until the final selector rename. A 512 MiB p1 has about
461 MiB usable ext4 space for a non-root user; several 46 MiB boot trees fit,
and the updater prunes stale trees before staging a new one. The exact-size
preflight still refuses any p1 that is not 512 MiB, so a 128 MiB card needs the
full reflash described above before it can keep taking online upgrades.

Any failure before the selector rename leaves the active root, the current
selector and p4 byte-identical; the inactive slot may be partially written and
a retry may overwrite it. A failure after the rename reports that selection may
be armed and never reboots or guesses a rollback. There is no automatic fallback:
a bad selected slot still needs the documented manual card-reader selector
change back to the known-good label.

```sh
python3 -B -m unittest discover -s meta-solovox/recipes-core/albox-upgrade/tests -v
```

The loop proof uses a 2 GiB ext4 payload, prefilled unmapped gap blocks,
`e2fsck -fn` and a real loop partition; it reports mapped bytes, input bytes,
final progress, elapsed time and MB/s. Actual deployed-image and board upgrades
belong to the final release proof.

## Flash a full Solovox card on a PC

Use this route when writing a full card image from a PC (distinct from the
on-board p1 update above). Every Solovox image build publishes `<stamped>.wic.bmap`
alongside `<stamped>.wic` and `<stamped>.wic.gz` in `tmp/deploy/images/solovox-z8pro/`.

Install `bmap-tools` on a Debian/Ubuntu host:

```sh
sudo apt install bmap-tools
```

Check the target card device with `lsblk` before every write so you do not
overwrite the wrong disk:

```sh
lsblk
```

Flash the compressed image directly with `bmaptool` (do not `gunzip` manually;
`bmaptool` decompresses `.wic.gz` on the fly and skips unmapped sparse blocks):

```sh
sudo bmaptool copy --bmap tmp/deploy/images/solovox-z8pro/<stamped>.wic.bmap tmp/deploy/images/solovox-z8pro/<stamped>.wic.gz /dev/sdX
```

If `bmaptool` is unavailable, a slower fallback streams through `dd`:

```sh
gunzip -c tmp/deploy/images/solovox-z8pro/<stamped>.wic.gz | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
```

### Move an old 1 GiB single-layout card to the 2 GiB single layout

`albox-flash` never resizes the partition table. It refuses a card whose
`/etc/albox-rootfs-layout` is not `single` or whose p1 is not 2147483648 bytes,
before editing extlinux or rebooting. Flash mode repeats the geometry check
before it mounts, fetches or writes p1. To migrate an existing 1 GiB card, copy
the whole stamped single-layout WIC with the matching `.wic.bmap` from a PC as
above, then restore the data you saved from p2:

```sh
sudo mount /dev/sdX2 /mnt && sudo tar -C /mnt -cf <backup>.tar . && sudo umount /mnt
sudo bmaptool copy --bmap tmp/deploy/images/solovox-z8pro/<single-stamped>.wic.bmap tmp/deploy/images/solovox-z8pro/<single-stamped>.wic.gz /dev/sdX
sudo mount /dev/sdX2 /mnt && sudo tar -C /mnt -xf <backup>.tar && sudo umount /mnt
```

Use the `dd` fallback above only when `bmaptool` is unavailable. Confirm the
card device with `lsblk` before every write; verify `lsblk -b` shows a 2 GiB p1
starting at 1 MiB and p2 at 2049 MiB after the copy.

## Human board verification protocol (pending)

**Pending: not yet run by a human.** No agent flashes cards or touches target
hardware; the Yocto builds and loop/QEMU proofs only prepare and verify the
artifacts. Use a disposable card and save any data before starting. Identify the
card with `lsblk` before every write; `<stamped>` names below are the timestamped
files in `tmp/deploy/images/solovox-z8pro/` (the release proof records the exact
duo and single stamps and their SHA-256 hashes).

1. **First flash of duo A.** From a PC, unmount every partition of the card,
   then write the full duo image with the matching bmap:

   ```sh
   lsblk
   sudo bmaptool copy --bmap tmp/deploy/images/solovox-z8pro/<duo-stamped>.wic.bmap \
     tmp/deploy/images/solovox-z8pro/<duo-stamped>.wic.gz /dev/sdX
   ```

   Use `gunzip -c ... | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync`
   only if `bmaptool` is unavailable. Boot the card and record the serial console
   showing `DEFAULT bsp-A`, `/etc/albox-rootfs-layout` = `duo`, and
   `/etc/albox-build` equal to the duo stamp. Write a marker to the data
   partition (p4) and record it for steps 2-5.

2. **Healthy slot-agnostic upgrade.** On the running duo system, preview and then
   apply the slot-neutral payload (any safe `http://` URL works):

   ```sh
   albox-upgrade --test http://10.21.50.2:8080/solovox-z8pro/<duo-rootfs-stamped>.rootfs.gz
   albox-upgrade http://10.21.50.2:8080/solovox-z8pro/<duo-rootfs-stamped>.rootfs.gz
   ```

   Confirm `UPGRADE-OK active=A selected=B`, reboot, then record the console
   showing `DEFAULT bsp-B`, `/etc/albox-build` equal to the B payload stamp and
   the p4 marker still present. The A slot and p4 must be unchanged before the
   selector flip.

3. **Forced bad B and manual recovery.** On the disposable card, corrupt B (p3)
   or arm a deliberately bad B payload, then let the selector choose B. Record
   the failed boot. Remove the card, mount shared boot p1 in a PC card reader,
   change `extlinux/extlinux.conf` from `DEFAULT bsp-B` back to `DEFAULT bsp-A`,
   unmount, and boot the card again. Confirm A comes back with the p4 marker
   intact and record that no automatic fallback was claimed.

4. **Single flash-mode 2 GiB update.** Flash the full stamped single-layout WIC
   to the card with its own `.wic.bmap` as in step 1, boot it, then arm and apply
   a stamped single payload:

   ```sh
   albox-flash --status
   albox-flash http://10.21.50.2:8080/solovox-z8pro/<single-rootfs-stamped>.rootfs.gz
   reboot
   ```

   Select the `flash` extlinux label when prompted; after `WRITE-OK` and
   `REBOOT-REQUEST`, record the new `/etc/albox-build`, a 2147483648-byte p1
   (`lsblk -b`), and the preserved p2 data marker.

5. **PC migrations both ways.** For single-to-duo and duo-to-single, back up the
   data partition first (p2 for single, p4 for duo), copy the whole target
   layout's stamped WIC with its matching `.wic.bmap`, then restore the data:

   ```sh
   sudo mount /dev/sdX<data-part> /mnt && sudo tar -C /mnt -cf <backup>.tar . && sudo umount /mnt
   lsblk
   sudo bmaptool copy --bmap tmp/deploy/images/solovox-z8pro/<target-stamped>.wic.bmap \
     tmp/deploy/images/solovox-z8pro/<target-stamped>.wic.gz /dev/sdX
   sudo mount /dev/sdX<data-part> /mnt && sudo tar -C /mnt -xf <backup>.tar && sudo umount /mnt
   sudo lsblk -b /dev/sdX
   ```

   Repeat for the reverse direction; use the `dd` fallback only if `bmaptool`
   is unavailable. Record `/etc/albox-rootfs-layout`, the build stamp, partition
   geometry and restored marker after each migration. Leave the protocol marked
   pending here until a human has run all five steps and attached serial logs.

## Machine and BSP details

The Solovox machine config selects the Cortex-A53 tuning, Ophub's pinned 6.18.53 BSP
kernel and X98H U-Boot. Mainline kernel support is not substituted: the board's
wired Ethernet relies on H618 vendor BSP support. The layer compiles and applies
the Z8Pro overlay that changes the Ethernet PHY's MDIO address to zero. Its
kernel recipe packages the prebuilt kernel, DTBs, and module tree; it does not
inherit the kernel build class, so it does not create `kernel-module-*`
subpackage output or support `KERNEL_MODULE_AUTOLOAD`.

The upstream Ophub download URL for kernel 6.18.53 currently returns 404. Keep
the verified `downloads/6.18.53.tar.gz` cache (and its `.done` metadata);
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

The Solovox `albox-image-graphics` includes `simple-graphics-controller` and
starts it at boot through `/etc/rc5.d/S90simple-graphics-controller`. The recipe
uses the pinned Scarthgap Rust layer from `meta-lts-mixins` and checked-in Cargo
crate checksums. Raspberry Pi graphics images do not include the controller.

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
`/home/kiewn/Projects/yocto`. The init script bridges BitBake and
devtool into the `solovox-yocto-host:scarthgap` container; a detached watchdog
removes the per-call container if the MCP client cancels a command.
