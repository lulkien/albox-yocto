#!/usr/bin/env python3
"""Static regression checks for the albox Wayland PoC image."""
from pathlib import Path
import hashlib
import tarfile

ROOT = Path(__file__).resolve().parents[4]
IMAGE = ROOT / 'meta-albox/recipes-core/images/albox-image-wayland.bb'
HEADLESS = ROOT / 'meta-albox/recipes-core/images/albox-image-headless.bb'
SIMPLE = ROOT / 'meta-albox/recipes-core/images/albox-image-simple-graphics.bb'
DISTRO = ROOT / 'meta-albox/conf/distro/albox.conf'
COMPOSITOR = ROOT / 'meta-albox/recipes-graphics/albox-compositor/albox-compositor_0.1.0.bb'
CRATES = COMPOSITOR.with_name('albox-compositor-crates.inc')
TARBALL = COMPOSITOR.parent / 'files/albox-compositor-0.1.0.tar.gz'
COMMIT = 'd6491f1d547cacacd2c4ea4d3b76803270da2ac5'


def test_distro_enables_wayland_without_removing_it():
    text = DISTRO.read_text()
    features = [line for line in text.splitlines() if line.startswith('DISTRO_FEATURES = ')]
    assert len(features) == 1 and 'wayland' in features[0].split('"')[1].split()
    removal = [line for line in text.splitlines() if line.startswith('DISTRO_FEATURES:remove')]
    assert len(removal) == 1
    assert 'wayland' not in removal[0]
    for feature in ('systemd', 'x11', 'bluetooth'):
        assert feature in removal[0]


def test_image_reuses_headless_with_overlay_dev_profile():
    text = IMAGE.read_text()
    assert 'require recipes-core/images/albox-image-headless.bb' in text
    assert 'simple-graphics-common.inc' not in text
    assert 'ALBOX_BOOT_PROFILE:solovox-z8pro = "dev"' in text
    assert 'IMAGE_FEATURES:remove:solovox-z8pro = "read-only-rootfs"' in text
    for package in ('seatd', 'wayland', 'wayland-utils', 'libinput', 'libdrm', 'libgbm',
                    'mesa-megadriver', 'libegl-mesa', 'libgles2-mesa', 'libxkbcommon',
                    'xkeyboard-config', 'ir-keytable', 'solovox-ir-keymap', 'albox-compositor'):
        assert package in text
    for forbidden in ('sgc-examples', 'albox-launcher', 'flutter-drm-sgc-backend',
                      'flutter-drm-sgc-so'):
        assert forbidden not in text
    assert 'rc5.d' not in text
    common = (IMAGE.parent / 'albox-image-common.inc').read_text()
    assert 'albox_overlay_rootfs()' in common
    boot_code = [line for line in text.splitlines() if 'albox_overlay' in line or 'mount -t' in line]
    assert not boot_code


def test_compositor_source_is_pinned_archive():
    text = COMPOSITOR.read_text()
    assert COMMIT in text
    assert 'git://' not in text and 'SRCREV' not in text
    assert 'file://albox-compositor-${PV}.tar.gz' in text
    expected = hashlib.sha256(TARBALL.read_bytes()).hexdigest()
    assert f'SRC_URI[sha256sum] = "{expected}"' in text
    with tarfile.open(TARBALL, 'r:gz') as archive:
        names = archive.getnames()
    for path in ('Cargo.lock', 'Cargo.toml', 'LICENSE', 'bins/albox-compositor/Cargo.toml',
                 'crates/albox-compositor-core/Cargo.toml'):
        assert any(name.endswith('/' + path) for name in names), path


def test_compositor_build_and_crate_checksums():
    text = COMPOSITOR.read_text()
    assert 'inherit cargo pkgconfig' in text
    assert 'cargo-update-recipe-crates' in text
    assert '--no-default-features --features drm' in text
    assert '-p albox-compositor' in text
    assert 'albox-compositor-crates.inc' in text
    crates = CRATES.read_text()
    assert 'crate://crates.io/smithay/0.7.0' in crates
    assert 'SRC_URI[smithay-0.7.0.sha256sum]' in crates
    assert crates.count('crate://crates.io/') == crates.count('.sha256sum] =')


def test_headless_does_not_autostart_compositor():
    text = HEADLESS.read_text()
    assert 'albox-compositor' not in text
    install_lines = [line for line in IMAGE.read_text().splitlines()
                     if line.startswith('IMAGE_INSTALL')]
    assert all('rc' not in line and 'init.d' not in line for line in install_lines)


def test_old_graphics_image_keeps_sgc():
    text = SIMPLE.read_text()
    assert 'sgc-examples' in text
    assert 'albox-image-simple-graphics-common.inc' in text
