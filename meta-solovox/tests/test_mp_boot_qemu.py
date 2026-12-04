#!/usr/bin/env python3
"""Boot the MP /init and prebuilt target rootfs in disposable loop namespaces."""
import hashlib
import os
from pathlib import Path
from loop_dev_helper import ensure_loop_device
import shutil
import signal
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = Path('/tmp/agentboard/scratch/T600-qemu')
IMAGE = 'solovox-yocto-host:scarthgap'
DEPLOY = Path('/repo/tmp/deploy/images/solovox-z8pro')


def assert_no_devtmpfs(context):
    for line in Path('/proc/mounts').read_text().splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] == 'devtmpfs':
            raise AssertionError(f'host devtmpfs mounted ({context}): {line}')


def run(*args, **kw):
    return subprocess.run(args, check=True, text=True, **kw)


def artifact(pattern):
    matches = [path for path in DEPLOY.glob(pattern) if not path.is_symlink()]
    assert len(matches) == 1, (pattern, matches)
    return matches[0]


def digest(path):
    with open(path, 'rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def device_nodes(disk):
    names = [disk.name] + [p.parent.name for p in Path(f'/sys/class/block/{disk.name}').glob('*/partition')]
    for name in names:
        major, minor = Path(f'/sys/class/block/{name}/dev').read_text().strip().split(':')
        node = Path('/dev') / name
        if not node.exists():
            run('mknod', str(node), 'b', major, minor)
    return [Path('/dev') / name for name in names]


def make_disk(layout, slot):
    target = Path('/work/disk.img')
    if layout == 'duo':
        run('cp', '--sparse=always', str(artifact('albox-image-graphics-solovox-z8pro-duo.rootfs-*.wic')), str(target))
        if slot == 'B':
            # B's payload is staged separately; release A's blocks before writing it.
            run('fallocate', '--punch-hole', '--keep-size', '--offset', str(513 * 1048576),
                '--length', str(2048 * 1048576), str(target))
    else:
        slot_sectors = 2048 * 2048
        data_sectors = 256 * 2048
        total_sectors = 2048 + slot_sectors + data_sectors
        with target.open('wb') as output:
            output.truncate(total_sectors * 512)
        mbr = bytearray(512)
        struct.pack_into('<I', mbr, 440, 0xABCD1234)
        for i, (start, size) in enumerate(((2048, slot_sectors), (2048 + slot_sectors, data_sectors))):
            struct.pack_into('<BBBBBBBBII', mbr, 446 + 16 * i, 0x80 if i == 0 else 0,
                             0, 0, 0, 0x83, 0, 0, 0, start, size)
        mbr[510:512] = b'\x55\xaa'
        with target.open('r+b') as output:
            output.write(mbr)
        rootfs = artifact('albox-image-graphics-solovox-z8pro-duo.rootfs-*.rootfs')
        run('dd', f'if={rootfs}', f'of={target}', 'bs=1M', 'seek=1', 'conv=notrunc,sparse', 'status=none')
    ensure_loop_device()
    name = subprocess.check_output(['losetup', '--find', '--show', '-P', str(target)], text=True).strip()
    disk = Path(name)
    nodes = device_nodes(disk)
    if layout == 'single':
        run('mkfs.ext4', '-q', '-F', '-L', 'data', str(Path(f'{disk}p2')))
    elif slot == 'A':
        # A and B are distinct immutable lowers before any boot starts.
        run('dd', f'if={disk}p2', f'of={disk}p3', 'bs=4M', 'conv=notrunc,sparse', 'status=none')
    elif slot == 'B':
        with artifact('albox-image-graphics-solovox-z8pro-duo-rootfs-B-*.rootfs.gz').open('rb') as source:
            decompressed = subprocess.Popen(['gzip', '-dc'], stdin=source, stdout=subprocess.PIPE)
            run('dd', f'of={disk}p3', 'bs=4M', 'conv=sparse,notrunc', 'status=none', stdin=decompressed.stdout)
            assert decompressed.wait() == 0
    return disk, nodes


def prepare_root(root_device, layout):
    mountpoint = Path('/work/prep')
    mountpoint.mkdir(exist_ok=True)
    run('mount', '-t', 'ext4', '-o', 'rw', str(root_device), str(mountpoint))
    try:
        inittab = (mountpoint / 'etc/inittab').read_text()
        assert inittab.count('::sysinit:/bin/mount -o remount,rw /') == 1
        assert inittab.count('::sysinit:/bin/mount -a') == 1
        inittab = inittab.replace('::sysinit:/bin/mount -o remount,rw /',
                                  '::sysinit:/sbin/albox-root-mount-policy')
        inittab = inittab.replace('::sysinit:/bin/mount -a',
                                  '::sysinit:/bin/mount -a\n::sysinit:/sbin/albox-root-mount-policy')
        inittab = '\n'.join(
            ('# ' + line if 'devtmpfs' in line and not line.lstrip().startswith('#') else line)
            for line in inittab.splitlines()
        ) + '\n'
        assert not any('devtmpfs' in l and not l.lstrip().startswith('#') for l in inittab.splitlines())
        (mountpoint / 'etc/inittab').write_text(inittab)
        fstab = mountpoint / 'etc/fstab'
        lines = fstab.read_text().splitlines()
        if layout == 'single':
            lines = [line for line in lines if len(line.split()) < 2 or line.split()[1] not in ('/boot', '/rootfs-B')]
            (mountpoint / 'etc/albox-rootfs-layout').write_text('single\n')
        roots = [i for i, line in enumerate(lines) if line.split()[:2] and line.split()[1] == '/']
        assert len(roots) == 1
        fields = lines[roots[0]].split()
        fields[0] = f'PARTUUID=abcd1234-0{1 if layout == "single" else int(str(root_device)[-1])}'
        fields[3:6] = ['noauto,ro', '0', '0']
        lines[roots[0]] = ' '.join(fields)
        for i, line in enumerate(lines):
            fields = line.split()
            if len(fields) >= 6 and fields[1] == '/mnt/data':
                fields[3] = 'defaults,noauto,nodev,nosuid'
                lines[i] = ' '.join(fields)
        fstab.write_text('\n'.join(lines) + '\n')
        slot_id = 'single' if layout == 'single' else ('B' if str(root_device).endswith('p3') else 'A')
        (mountpoint / 'etc/albox-mp-lower-id').write_text(
            slot_id + '-' + ('b' if slot_id == 'B' else 'a') * 64 + '\n')
        (mountpoint / 'etc/rcS.d/S06grow-data').unlink(missing_ok=True)
        for mdev_init in (mountpoint / 'etc/rcS.d').glob('*mdev*'):
            mdev_init.unlink(missing_ok=True)
        for entry in ('mnt/albox-lower', 'mnt/data', 'proof', 'var/lib/opkg', 'home', 'root'):
            (mountpoint / entry).mkdir(parents=True, exist_ok=True)
        shutil.copy('/work/qemu-aarch64-static', mountpoint / 'qemu-aarch64-static')
        shutil.copy('/repo/meta-albox/recipes-core/images/files/albox-root-mount-policy',
                    mountpoint / 'sbin/albox-root-mount-policy')
        rcs = mountpoint / 'etc/init.d/rcS'
        rcs.write_text(rcs.read_text() + '\n# Test proof after the installed rcS loop finishes.\n'
                       'echo MP_RCS_BEGIN >>/proc/1/fd/1\n'
                       'cat /proc/mounts >>/proc/1/fd/1\n'
                       'if grep -q "overlay / overlay rw," /proc/mounts; then\n'
                       '  mkdir -p /var/lib/opkg\n'
                       '  [ -f /var/lib/opkg/mp-marker ] || echo installed >/var/lib/opkg/mp-marker\n'
                       '  cat /var/lib/opkg/mp-marker >>/proc/1/fd/1\n'
                       '  if [ -f /var/lib/opkg/rollback-marker ]; then\n'
                       '    echo MP_ROLLBACK_MARKER:$(cat /var/lib/opkg/rollback-marker) >>/proc/1/fd/1\n'
                       '  fi\n'
                       'fi\necho MP_RCS_END >>/proc/1/fd/1\n')
    finally:
        run('umount', str(mountpoint))


def prepare_runtime():
    flash = Path('/work/flash')
    flash.mkdir()
    with artifact('albox-flash-initramfs-*.cpio.gz').open('rb') as source:
        decompressed = subprocess.Popen(['gzip', '-dc'], stdin=source, stdout=subprocess.PIPE)
        run('cpio', '-idm', cwd=flash, stdin=decompressed.stdout,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert decompressed.wait() == 0
    runtime = Path('/work/runtime')
    runtime.mkdir()
    init = Path('/repo/meta-albox/recipes-core/images/files/albox-mp-init').read_text()
    init = init.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin',
                        'PATH=/work/runtime:/sbin:/bin:/usr/sbin:/usr/bin')
    init = init.replace('. /sbin/discover-root', '. /work/runtime/discover-root')
    init = init.replace('. /sbin/albox-mp-overlay-state', '. /work/runtime/albox-mp-overlay-state')
    init = init.replace('/sbin/grow-data --mp-initramfs', '/work/runtime/grow-data --mp-initramfs')
    init = init.replace('/proc/cmdline', '/work/cmdline')
    init = init.replace('>/dev/console', '>&2')
    init = init.replace('mount -t devtmpfs devtmpfs /dev || halt_boot "dev mount failed"',
                        '/work/runtime/setup-private-dev || halt_boot "dev mount failed"')
    assert 'devtmpfs' not in init
    (runtime / 'albox-mp-overlay-state').write_text(
        Path('/repo/meta-albox/recipes-core/images/files/albox-mp-overlay-state').read_text().replace('>/dev/console', '>&2'))
    (runtime / 'init').write_text(init)
    real_mount = shutil.which('mount') or '/bin/mount'
    (runtime / 'mount').write_text(
        '#!/bin/sh\n'
        'for arg in "$@"; do\n'
        '  case "$arg" in\n'
        '    *devtmpfs*)\n'
        '      echo "ABORT: devtmpfs mount refused: $*" >&2\n'
        '      exit 99\n'
        '      ;;\n'
        '  esac\n'
        'done\n'
        f'exec {real_mount} "$@"\n'
    )
    (runtime / 'setup-private-dev').write_text(
        '#!/bin/sh\n'
        'set -eu\n'
        'mount --make-rprivate /\n'
        'awk \'$3 == "devtmpfs" { found=1 } END { exit found }\' /proc/mounts || {\n'
        '  echo "ABORT: host devtmpfs mounted" >&2\n'
        '  exit 99\n'
        '}\n'
        'mount -t tmpfs -o mode=0755,nosuid,strictatime tmpfs /dev\n'
        'mknod -m 0666 /dev/null c 1 3\n'
        'mknod -m 0666 /dev/zero c 1 5\n'
        'mknod -m 0666 /dev/full c 1 7\n'
        'mknod -m 0666 /dev/random c 1 8\n'
        'mknod -m 0666 /dev/urandom c 1 9\n'
        'mknod -m 0666 /dev/tty c 5 0\n'
        'mknod -m 0600 /dev/console c 5 1\n'
        'mknod -m 0666 /dev/ptmx c 5 2\n'
        'mknod -m 0660 /dev/loop-control c 10 237\n'
        'mkdir -p /dev/pts\n'
        'ln -sf /proc/self/fd /dev/fd\n'
        'ln -sf /proc/self/fd/0 /dev/stdin\n'
        'ln -sf /proc/self/fd/1 /dev/stdout\n'
        'ln -sf /proc/self/fd/2 /dev/stderr\n'
    )
    discover = Path('/repo/meta-solovox/recipes-core/images/files/mp-initramfs/discover-root').read_text()
    (runtime / 'discover-root').write_text(discover.replace('/proc/cmdline', '/work/cmdline'))
    grow = Path('/repo/meta-solovox/recipes-core/grow-data/files/grow-data').read_text()
    grow = grow.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin',
                        'PATH=/work/runtime:/sbin:/bin:/usr/sbin:/usr/bin')
    (runtime / 'grow-data').write_text(grow)
    (runtime / 'busybox').write_text('#!/bin/sh\n'
                                     'if [ "$1:$2:$3" = fdisk:-l:-u ]; then exec python3 /work/runtime/fdisk-table "$4"; fi\n'
                                     'exec /work/qemu-aarch64-static -L /work/flash /work/flash/bin/busybox "$@"\n')
    (runtime / 'fdisk-table').write_text('#!/usr/bin/python3\nimport struct, sys\n'
                                         'with open(sys.argv[1], "rb") as source: source.seek(446); raw=source.read(64)\n'
                                         'for index in range(4):\n'
                                         '  entry=raw[16*index:16*(index+1)]\n'
                                         '  start,size=struct.unpack_from("<II", entry, 8)\n'
                                         '  if size: print(f"{sys.argv[1]}p{index+1} * 0 {start} {start+size-1} {size} 0 83 Linux")\n')
    (runtime / 'mdev').write_text('#!/bin/sh\nfor item in /sys/class/block/loop*; do\n'
                                   '  name=${item##*/}; id=$(cat "$item/dev") || continue\n'
                                   '  [ -e "/dev/$name" ] || mknod "/dev/$name" b "${id%:*}" "${id#*:}"\n'
                                   'done\n')
    (runtime / 'switch_root').write_text('#!/bin/sh\necho MP_SWITCH_ROOT "$1"\nexec chroot "$1" /qemu-aarch64-static /sbin/init\n')
    for entry in runtime.iterdir():
        entry.chmod(0o755)


def boot(layout, slot, expected_type, lower_device, reason=None, bootargs=''):
    cmdline = Path('/work/cmdline')
    number = {'single': 1, 'A': 2, 'B': 3}[slot]
    cmdline.write_text(f'console=ttyS0 root=PARTUUID=abcd1234-0{number} ro {bootargs}\n')
    log = Path(f'/work/boot-{layout}-{slot}-{expected_type}.log')
    with log.open('w') as output:
        process = subprocess.Popen(['unshare', '--mount', '--pid', '--fork', '--kill-child',
                                    '/bin/sh', '/work/runtime/init'],
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(300):
            if 'MP_RCS_END' in log.read_text() or process.poll() is not None:
                break
            time.sleep(0.1)
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)
    text = log.read_text()
    assert 'MP_SWITCH_ROOT' in text and 'MP_RCS_BEGIN' in text and 'MP_RCS_END' in text, (layout, slot, text[:4000], text[-4000:])
    assert ' devtmpfs ' not in text, ('devtmpfs leaked into boot log', text[-4000:])
    assert_no_devtmpfs('after boot')
    if expected_type == 'overlay':
        assert 'overlay / overlay rw,' in text and '/mnt/albox-lower ext4 ro,' in text, text[-4000:]
        assert 'installed' in text or 'old-install' in text, text[-4000:]
    else:
        assert f'{lower_device} / ext4 ro,' in text and 'overlay / overlay' not in text, text[-4000:]
        assert '/mnt/data ext4' not in text, text[-4000:]
        assert reason in text, (reason, text[:4000])
    return text


def fallback_cases(layout, root, data, disk):
    slot = 'single' if layout == 'single' else 'A'
    def verify(case, reason):
        before = digest(root)
        boot(layout, slot, 'ext4', root, reason)
        assert digest(root) == before, f'{layout} {case}: lower changed'
        print(f'PASS MP fallback: {layout} {case}; no data mount; lower unchanged', flush=True)

    run('tune2fs', '-L', 'missing', str(data))
    verify('missing', 'missing LABEL=data')
    run('tune2fs', '-L', 'data', str(data))

    duplicate = root if layout == 'single' else Path(f'{disk}p1')
    original_label = subprocess.check_output(['blkid', '-s', 'LABEL', '-o', 'value', str(duplicate)], text=True).strip()
    run('tune2fs', '-L', 'data', str(duplicate), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    verify('duplicate', 'duplicate LABEL=data')
    run('tune2fs', '-L', original_label, str(duplicate), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    with data.open('r+b', buffering=0) as device:
        device.seek(1080)
        magic = device.read(2)
        assert magic == b'\x53\xef', magic
        device.seek(1080)
        device.write(b'\x00\x00')
    verify('unformatted', 'data partition is unformatted')
    with data.open('r+b', buffering=0) as device:
        device.seek(1080)
        device.write(magic)

    mountpoint = Path('/work/full')
    mountpoint.mkdir(exist_ok=True)
    run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
    try:
        with (mountpoint / 'fill').open('wb') as output:
            block = bytes(1024 * 1024)
            while True:
                try:
                    output.write(block)
                    output.flush()
                except OSError as exc:
                    assert exc.errno == 28, exc
                    break
    finally:
        run('umount', str(mountpoint))
    verify('full', 'data is unwritable or full')
    boot(layout, slot, 'overlay', root,
         bootargs='albox.mp.reset=factory:full-data albox.mp.confirm=ERASE-DATA')
    run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
    try:
        assert not (mountpoint / 'fill').exists(), 'factory reset left full-data marker'
    finally:
        run('umount', str(mountpoint))
    print(f'PASS MP qemu: {layout} factory reset recovers from full data', flush=True)

    run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
    try:
        (mountpoint / 'queued-user-marker').write_text('old\n')
        helper = '/repo/meta-albox/recipes-core/images/files/albox-mp-overlay-state'
        run('/bin/sh', '-c', f'MP_DATA={mountpoint}; MP_SLOT={slot}; . {helper}; '
                             'mp_write_request factory queued-full ERASE-DATA')
        (mountpoint / '.mp-control/stale-control').write_text('old\n')
        with (mountpoint / 'fill').open('wb') as output:
            block = bytes(1024 * 1024)
            while True:
                try:
                    output.write(block)
                    output.flush()
                except OSError as exc:
                    assert exc.errno == 28, exc
                    break
    finally:
        run('umount', str(mountpoint))
    lower_before = digest(root)
    boot(layout, slot, 'overlay', root)
    assert digest(root) == lower_before
    run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
    try:
        assert not (mountpoint / 'queued-user-marker').exists()
        assert not (mountpoint / 'fill').exists()
        assert not (mountpoint / '.mp-control/stale-control').exists()
        assert (mountpoint / '.mp-control/consumed/queued-full').is_file()
        assert not (mountpoint / '.mp-control/reset-request').exists()
    finally:
        run('umount', str(mountpoint))
    print('PASS MP qemu: queued command factory reset completes after data fills', flush=True)


def inside(layout, slot, fallback_only=False):
    assert_no_devtmpfs('inside start')
    prepare_runtime()
    for mountpoint in ('/oldroot', '/data', '/merged'):
        Path(mountpoint).mkdir(exist_ok=True)
    disk, nodes = make_disk(layout, slot)
    try:
        data = Path(f'{disk}p{2 if layout == "single" else 4}')
        root = Path(f'{disk}p{1 if slot == "single" else 2 if slot == "A" else 3}')
        prepare_root(root, layout)
        if layout == 'duo' and slot == 'A':
            other_root = Path(f'{disk}p3')
            prepare_root(other_root, layout)
        if not fallback_only:
            lower_hash = digest(root)
            boot(layout, slot, 'overlay', root)
            assert digest(root) == lower_hash, f'{slot} lower changed'
            # A second boot must keep the merged opkg marker.
            boot(layout, slot, 'overlay', root)
            mountpoint = Path('/work/data-check')
            mountpoint.mkdir()
            run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
            try:
                lower_id = ('single' if slot == 'single' else slot) + '-' + ('b' if slot == 'B' else 'a') * 64
                assert (mountpoint / f'overlay/root/{slot}/ids/{lower_id}/upper/var/lib/opkg/mp-marker').read_text() == 'installed\n'
                if layout == 'duo' and slot == 'A':
                    (mountpoint / f'overlay/root/A/ids/{lower_id}/upper/var/lib/opkg/rollback-marker').write_text('A-only\n')
            finally:
                run('umount', str(mountpoint))
            if layout == 'duo' and slot == 'A':
                other_hash = digest(other_root)
                switched = boot(layout, 'B', 'overlay', other_root)
                assert 'MP_ROLLBACK_MARKER:' not in switched, 'B reused A upper'
                assert digest(other_root) == other_hash and digest(root) == lower_hash
                run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
                try:
                    b_id = 'B-' + 'b' * 64
                    assert (mountpoint / f'overlay/root/B/ids/{b_id}/upper/var/lib/opkg/mp-marker').read_text() == 'installed\n'
                finally:
                    run('umount', str(mountpoint))
                returned = boot(layout, 'A', 'overlay', root)
                assert 'MP_ROLLBACK_MARKER:A-only' in returned, 'A rollback lost its exact upper'
                print('PASS MP qemu: A to changed-ID B starts clean; A rollback restores exact upper', flush=True)
            if slot == 'single':
                run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
                upper = mountpoint / f'overlay/root/{slot}/ids/{lower_id}/upper'
                try:
                    os.chown(upper, 1000, 1000)
                finally:
                    run('umount', str(mountpoint))
                unowned_lower_hash = digest(root)
                boot(layout, slot, 'ext4', root, 'overlay state is unusable')
                assert digest(root) == unowned_lower_hash
                run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
                try:
                    os.chown(upper, 0, 0)
                finally:
                    run('umount', str(mountpoint))
                print('PASS MP qemu: unowned upper falls back to plain ext4 ro; lower unchanged', flush=True)
                boot(layout, slot, 'ext4', root, 'safe mode', 'albox.mp.safe=1')
                run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
                try:
                    (mountpoint / 'user-marker').write_text('kept\n')
                    marker = mountpoint / f'overlay/root/{slot}/ids/{lower_id}/upper/var/lib/opkg/mp-marker'
                    marker.write_text('old-install\n')
                finally:
                    run('umount', str(mountpoint))
                boot(layout, slot, 'overlay', root,
                     bootargs='albox.mp.reset=factory:qemu-factory albox.mp.confirm=ERASE-DATA')
                run('mount', '-t', 'ext4', '-o', 'rw,nodev,nosuid', str(data), str(mountpoint))
                try:
                    assert not (mountpoint / 'user-marker').exists()
                    assert marker.read_text() == 'installed\n'
                finally:
                    run('umount', str(mountpoint))
                print('PASS MP qemu: safe mode ro; factory reset removes user marker and stale upper', flush=True)
            print(f'PASS MP qemu: {layout} {slot} /init, grow-data, BusyBox sysinit+rcS preserve overlay rw and opkg marker', flush=True)
        if slot != 'B':
            fallback_cases(layout, root, data, disk)
    finally:
        for node in nodes[1:]:
            node.unlink(missing_ok=True)
        run('losetup', '-d', str(disk))
        assert_no_devtmpfs('inside end')


def main():
    if len(sys.argv) in (4, 5) and sys.argv[1] == '--inside':
        inside(sys.argv[2], sys.argv[3], len(sys.argv) == 5 and sys.argv[4] == '--fallback-only')
        return
    fallback_only = '--fallback-only' in sys.argv[1:]
    cases = [('single', 'single'), ('duo', 'A'), ('duo', 'B')]
    if fallback_only:
        cases = cases[:-1]
    if '--duo-only' in sys.argv[1:]:
        cases = [case for case in cases if case[0] == 'duo']
    if '--single-only' in sys.argv[1:]:
        cases = [case for case in cases if case[0] == 'single']
    SCRATCH.mkdir(parents=True, exist_ok=True)
    shutil.copy('/usr/bin/qemu-aarch64-static', SCRATCH / 'qemu-aarch64-static')
    try:
        for layout, slot in cases:
            run('docker', 'run', '--rm', '--privileged', '--user', '0',
                '-v', f'{SCRATCH}:/work', '-v', f'{ROOT}:/repo:ro',
                IMAGE, 'python3', '/repo/meta-solovox/tests/test_mp_boot_qemu.py', '--inside', layout, slot,
                *(['--fallback-only'] if fallback_only else []))
            run('docker', 'run', '--rm', '--user', '0', '-v', f'{SCRATCH}:/work', IMAGE,
                'sh', '-c', 'rm -rf /work/*')
            shutil.copy('/usr/bin/qemu-aarch64-static', SCRATCH / 'qemu-aarch64-static')
        if not fallback_only and cases == [('single', 'single'), ('duo', 'A'), ('duo', 'B')]:
            print('PASS MP qemu: single/duo BusyBox sysinit+rcS preserve overlay rw and plain ext4 ro; fallback data absent')
    finally:
        run('docker', 'run', '--rm', '--user', '0', '-v', f'{SCRATCH}:/work', IMAGE,
            'sh', '-c', 'rm -rf /work/*')
        SCRATCH.rmdir()


if __name__ == '__main__':
    main()
