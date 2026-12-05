#!/usr/bin/env python3
"""Privileged disposable ext4/overlay proof for the MP root layout."""
import hashlib
import os
from pathlib import Path
from loop_dev_helper import ensure_loop_device
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = Path('/tmp/agentboard/scratch/T600-loop')
IMAGE = 'solovox-yocto-host:scarthgap'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def assert_no_devtmpfs(context):
    for line in Path('/proc/mounts').read_text().splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] == 'devtmpfs':
            raise AssertionError(f'host devtmpfs mounted ({context}): {line}')


def inside():
    assert_no_devtmpfs('inside start')
    work = Path('/work')
    for name in ('lower', 'lower-b', 'data', 'merged'):
        (work / name).mkdir(exist_ok=True)
    lower_img = work / 'lower.ext4'
    lower_b_img = work / 'lower-b.ext4'
    data_img = work / 'data.ext4'
    run('truncate', '-s', '64M', str(lower_img))
    run('truncate', '-s', '64M', str(data_img))
    run('mkfs.ext4', '-q', '-F', '-L', 'rootfs', str(lower_img))
    run('mkfs.ext4', '-q', '-F', '-L', 'data', str(data_img))
    ensure_loop_device()
    lower_dev = subprocess.check_output(['losetup', '--find', '--show', str(lower_img)], text=True).strip()
    run('mount', '-t', 'ext4', '-o', 'rw', lower_dev, str(work / 'lower'))
    (work / 'lower/etc').mkdir()
    (work / 'lower/etc/dropbear').mkdir()
    (work / 'lower/etc/albox-mp-lower-id').write_text('single-' + 'a' * 64 + '\n')
    run('umount', str(work / 'lower'))
    shutil.copyfile(lower_img, lower_b_img)
    ensure_loop_device()
    lower_b_dev = subprocess.check_output(['losetup', '--find', '--show', str(lower_b_img)], text=True).strip()
    run('mount', '-t', 'ext4', '-o', 'rw', lower_b_dev, str(work / 'lower-b'))
    (work / 'lower-b/etc/albox-mp-lower-id').write_text('single-' + 'b' * 64 + '\n')
    (work / 'lower-b/etc/dropbear').mkdir()
    run('umount', str(work / 'lower-b'))
    ensure_loop_device()
    data_dev = subprocess.check_output(['losetup', '--find', '--show', str(data_img)], text=True).strip()
    lower_mounted = lower_b_mounted = data_mounted = overlay_mounted = False
    identity_mounted = False
    try:
        before = hashlib.sha256(lower_img.read_bytes()).hexdigest()
        before_b = hashlib.sha256(lower_b_img.read_bytes()).hexdigest()
        run('mount', '-t', 'ext4', '-o', 'ro,noload', lower_dev, str(work / 'lower'))
        lower_mounted = True
        run('mount', '-t', 'ext4', '-o', 'ro,noload', lower_b_dev, str(work / 'lower-b'))
        lower_b_mounted = True
        run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', data_dev, str(work / 'data'))
        data_mounted = True
        identity = work / 'data/identity/dropbear'
        identity.mkdir(parents=True)
        os.chmod(identity, 0o700)
        host_key = identity / 'dropbear_rsa_host_key'
        host_key.write_text('persistent-host-key\n')
        os.chmod(host_key, 0o600)
        helper = '/repo/meta-albox/recipes-core/images/files/albox-mp-overlay-state'

        def select(lower, expect_success=True):
            command = (f'MP_DATA={work / "data"}; MP_LOWER={lower}; MP_SLOT=single; '
                       f'. {helper}; mp_select_upper || exit 1; printf "%s|%s\\n" "$MP_UPPER" "$MP_WORK"')
            result = subprocess.run(['/bin/sh', '-c', command], capture_output=True, text=True)
            if not expect_success:
                assert result.returncode != 0 and not result.stdout, result
                return None
            assert result.returncode == 0, result
            selected = result.stdout.strip().split('|')
            assert len(selected) == 2, selected
            return Path(selected[0]), Path(selected[1])

        a_upper, a_work = select(work / 'lower')
        assert a_upper == work / 'data/overlay/root/single/ids' / ('single-' + 'a' * 64) / 'upper'
        for unsafe in (work / 'data/overlay', work / 'data/overlay/root',
                       a_upper.parents[2], a_upper.parents[1], a_upper.parent, a_upper, a_work):
            os.chown(unsafe, 1000, 1000)
            try:
                select(work / 'lower', expect_success=False)
            finally:
                os.chown(unsafe, 0, 0)
            assert select(work / 'lower') == (a_upper, a_work)
        print('PASS MP loop: unowned state path and upper/work refused; root-owned exact-ID pair reused')
        options = f'lowerdir={work}/lower,upperdir={a_upper},workdir={a_work}'
        run('mount', '-t', 'overlay', 'overlay', '-o', options, str(work / 'merged'))
        overlay_mounted = True
        assert 'rw' in subprocess.check_output(['findmnt', '-no', 'OPTIONS', str(work / 'merged')], text=True)
        (work / 'merged/etc/dropbear').mkdir(parents=True, exist_ok=True)
        run('mount', '--bind', str(identity), str(work / 'merged/etc/dropbear'))
        identity_mounted = True
        assert host_key.read_text() == 'persistent-host-key\n'
        assert 'rw' in subprocess.check_output(['findmnt', '-no', 'OPTIONS', str(work / 'merged/etc/dropbear')], text=True)
        marker = work / 'merged/var/lib/opkg/status'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('A-installed\n')
        run('umount', str(work / 'merged/etc/dropbear'))
        identity_mounted = False
        run('umount', str(work / 'merged'))
        overlay_mounted = False

        b_upper, b_work = select(work / 'lower-b')
        assert b_upper != a_upper
        b_options = f'lowerdir={work}/lower-b,upperdir={b_upper},workdir={b_work}'
        run('mount', '-t', 'overlay', 'overlay', '-o', b_options, str(work / 'merged'))
        overlay_mounted = True
        (work / 'merged/etc/dropbear').mkdir(parents=True, exist_ok=True)
        run('mount', '--bind', str(identity), str(work / 'merged/etc/dropbear'))
        identity_mounted = True
        assert host_key.read_text() == 'persistent-host-key\n', 'lower ID change lost persistent SSH identity'
        assert not marker.exists(), 'changed ID reused old upper'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('B-installed\n')
        run('umount', str(work / 'merged/etc/dropbear'))
        identity_mounted = False
        run('umount', str(work / 'merged'))
        overlay_mounted = False

        rolled_upper, rolled_work = select(work / 'lower')
        assert rolled_upper == a_upper and rolled_work == a_work
        run('mount', '-t', 'overlay', 'overlay', '-o', options, str(work / 'merged'))
        overlay_mounted = True
        (work / 'merged/etc/dropbear').mkdir(parents=True, exist_ok=True)
        run('mount', '--bind', str(identity), str(work / 'merged/etc/dropbear'))
        identity_mounted = True
        assert host_key.read_text() == 'persistent-host-key\n', 'rollback changed persistent SSH identity'
        assert marker.read_text() == 'A-installed\n', 'rollback did not restore exact A upper'
        (work / 'merged/mnt/albox-lower').mkdir(parents=True, exist_ok=True)
        (work / 'merged/mnt/data').mkdir(parents=True, exist_ok=True)
        run('mount', '--move', str(work / 'lower'), str(work / 'merged/mnt/albox-lower'))
        run('mount', '--move', str(work / 'data'), str(work / 'merged/mnt/data'))
        assert 'ro' in subprocess.check_output(['findmnt', '-no', 'OPTIONS', str(work / 'merged/mnt/albox-lower')], text=True)
        run('mount', '--move', str(work / 'merged/mnt/data'), str(work / 'data'))
        run('mount', '--move', str(work / 'merged/mnt/albox-lower'), str(work / 'lower'))
        run('umount', str(work / 'merged/etc/dropbear'))
        identity_mounted = False
        run('umount', str(work / 'merged'))
        overlay_mounted = False
        run('umount', str(work / 'data'))
        data_mounted = False
        run('umount', str(work / 'lower'))
        lower_mounted = False
        after = hashlib.sha256(lower_img.read_bytes()).hexdigest()
        assert before == after and before_b == hashlib.sha256(lower_b_img.read_bytes()).hexdigest(), 'lower image changed'
        print('PASS MP loop: per-ID upper isolation, exact-ID rollback, lower ro,noload and unchanged')
    finally:
        if identity_mounted:
            subprocess.run(['umount', str(work / 'merged/etc/dropbear')])
        if overlay_mounted:
            subprocess.run(['umount', str(work / 'merged')])
        if data_mounted:
            subprocess.run(['umount', str(work / 'data')])
        if lower_mounted:
            subprocess.run(['umount', str(work / 'lower')])
        if lower_b_mounted:
            subprocess.run(['umount', str(work / 'lower-b')])
        subprocess.run(['losetup', '-d', data_dev])
        subprocess.run(['losetup', '-d', lower_dev])
        subprocess.run(['losetup', '-d', lower_b_dev])
        assert_no_devtmpfs('inside end')


def main():
    if sys.argv[1:] == ['--inside']:
        inside()
        return
    shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True)
    try:
        run('docker', 'run', '--rm', '--privileged', '--user', '0', '-v', f'{SCRATCH}:/work',
            '-v', f'{ROOT}:/repo:ro', IMAGE, 'python3', '/repo/meta-solovox/tests/test_mp_overlay_loop.py', '--inside')
        run('python3', str(ROOT / 'meta-solovox/tests/test_mp_boot_qemu.py'), '--fallback-only')
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)


if __name__ == '__main__':
    main()
