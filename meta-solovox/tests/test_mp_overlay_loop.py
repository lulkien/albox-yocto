#!/usr/bin/env python3
"""Privileged disposable ext4/overlay proof for the MP root layout."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = Path('/tmp/agentboard/scratch/T600-loop')
IMAGE = 'solovox-yocto-host:scarthgap'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def inside():
    work = Path('/work')
    for name in ('lower', 'data', 'merged'):
        (work / name).mkdir(exist_ok=True)
    lower_img = work / 'lower.ext4'
    data_img = work / 'data.ext4'
    run('truncate', '-s', '64M', str(lower_img))
    run('truncate', '-s', '64M', str(data_img))
    run('mkfs.ext4', '-q', '-F', '-L', 'rootfs', str(lower_img))
    run('mkfs.ext4', '-q', '-F', '-L', 'data', str(data_img))
    lower_dev = subprocess.check_output(['losetup', '--find', '--show', str(lower_img)], text=True).strip()
    data_dev = subprocess.check_output(['losetup', '--find', '--show', str(data_img)], text=True).strip()
    lower_mounted = data_mounted = overlay_mounted = False
    try:
        before = hashlib.sha256(lower_img.read_bytes()).hexdigest()
        run('mount', '-t', 'ext4', '-o', 'ro,noload', lower_dev, str(work / 'lower'))
        lower_mounted = True
        run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', data_dev, str(work / 'data'))
        data_mounted = True
        for slot in ('single', 'A', 'B'):
            state = work / 'data/overlay/root' / slot
            (state / 'upper').mkdir(parents=True)
            (state / 'work').mkdir()
            options = f'lowerdir={work}/lower,upperdir={state}/upper,workdir={state}/work'
            run('mount', '-t', 'overlay', 'overlay', '-o', options, str(work / 'merged'))
            overlay_mounted = True
            assert 'rw' in subprocess.check_output(['findmnt', '-no', 'OPTIONS', str(work / 'merged')], text=True)
            marker = work / 'merged/var/lib/opkg/status'
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(f'{slot}-installed\n')
            run('umount', str(work / 'merged'))
            overlay_mounted = False
            run('mount', '-t', 'overlay', 'overlay', '-o', options, str(work / 'merged'))
            overlay_mounted = True
            assert marker.read_text() == f'{slot}-installed\n'
            run('umount', str(work / 'merged'))
            overlay_mounted = False
        state = work / 'data/overlay/root/single'
        options = f'lowerdir={work}/lower,upperdir={state}/upper,workdir={state}/work'
        run('mount', '-t', 'overlay', 'overlay', '-o', options, str(work / 'merged'))
        overlay_mounted = True
        (work / 'merged/mnt/albox-lower').mkdir(parents=True, exist_ok=True)
        (work / 'merged/mnt/data').mkdir(parents=True, exist_ok=True)
        run('mount', '--move', str(work / 'lower'), str(work / 'merged/mnt/albox-lower'))
        run('mount', '--move', str(work / 'data'), str(work / 'merged/mnt/data'))
        assert 'ro' in subprocess.check_output(['findmnt', '-no', 'OPTIONS', str(work / 'merged/mnt/albox-lower')], text=True)
        run('mount', '--move', str(work / 'merged/mnt/data'), str(work / 'data'))
        run('mount', '--move', str(work / 'merged/mnt/albox-lower'), str(work / 'lower'))
        run('umount', str(work / 'merged'))
        overlay_mounted = False
        run('umount', str(work / 'data'))
        data_mounted = False
        run('umount', str(work / 'lower'))
        lower_mounted = False
        after = hashlib.sha256(lower_img.read_bytes()).hexdigest()
        assert before == after, 'lower image changed'
        print('PASS MP loop: single/duo lower ro,noload; overlay rw; opkg marker persisted; fallback lower unchanged')
    finally:
        if overlay_mounted:
            subprocess.run(['umount', str(work / 'merged')])
        if data_mounted:
            subprocess.run(['umount', str(work / 'data')])
        if lower_mounted:
            subprocess.run(['umount', str(work / 'lower')])
        subprocess.run(['losetup', '-d', data_dev])
        subprocess.run(['losetup', '-d', lower_dev])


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
