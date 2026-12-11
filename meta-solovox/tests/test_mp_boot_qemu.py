#!/usr/bin/env python3
"""Boot the MP /init and prebuilt target rootfs in disposable loop namespaces."""
import hashlib
import os
from pathlib import Path
from loop_dev_helper import ensure_loop_device
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = Path('/tmp/agentboard/scratch/T600-qemu')
IMAGE = 'solovox-yocto-host:scarthgap'
DEPLOY = Path('/repo/tmp/deploy/images/solovox-z8pro')


def assert_no_devtmpfs(context, mounts_path='/proc/mounts'):
    for line in Path(mounts_path).read_text().splitlines():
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
        run('cp', '--sparse=always', str(artifact('albox-image-simple-graphics-solovox-z8pro-duo.rootfs-*.wic')), str(target))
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
        rootfs = artifact('albox-image-simple-graphics-solovox-z8pro-duo.rootfs-*.rootfs')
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
        with artifact('albox-image-simple-graphics-solovox-z8pro-duo-rootfs-[0-9]*.rootfs.gz').open('rb') as source:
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
        assert inittab.count('::sysinit:/sbin/albox-root-mount-policy') == 1
        assert inittab.count('::sysinit:/bin/mount -a') == 1
        assert not any(
            line.startswith('::sysinit:') and any(mount in line for mount in
                ('mount -t proc proc /proc', 'mount -t sysfs sysfs /sys', 'mount -t devtmpfs devtmpfs /dev',
                 'mount -o remount,ro /', 'mount -o remount,rw /'))
            for line in inittab.splitlines())
        (mountpoint / 'etc/inittab').write_text(inittab)
        profile = mountpoint / 'etc/albox-boot-profile'
        assert profile.is_file() and not profile.is_symlink() and profile.read_text() == 'mp\n'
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
        for entry in ('mnt/albox-lower', 'mnt/data', 'proof', 'var/lib/opkg', 'home', 'root', 'run'):
            (mountpoint / entry).mkdir(parents=True, exist_ok=True)
        resolv = mountpoint / 'etc/resolv.conf'
        resolv.unlink(missing_ok=True)
        resolv.symlink_to('/run/resolv.conf')
        shutil.copy('/work/qemu-aarch64-static', mountpoint / 'qemu-aarch64-static')
        shutil.copy('/repo/meta-albox/recipes-core/images/files/albox-root-mount-policy',
                    mountpoint / 'sbin/albox-root-mount-policy')
        rcs = mountpoint / 'etc/init.d/rcS'
        rcs.write_text(rcs.read_text() + '\n# Test proof after the installed rcS loop finishes.\n'
                       'echo MP_RCS_BEGIN >>/proc/1/fd/1\n'
                       'if [ -L /etc/resolv.conf ] && [ "$(readlink /etc/resolv.conf)" = "/run/resolv.conf" ] && '
                       'echo "nameserver 1.1.1.1" > /etc/resolv.conf && grep -q "nameserver 1.1.1.1" /run/resolv.conf; then\n'
                       '    echo MP_RESOLV_OK >>/proc/1/fd/1\n'
                       'fi\n'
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
    assert 'MP_RESOLV_OK' in text, text[-4000:]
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


def check_initramfs_cpio(cpio_path):
    """Verify /init and its helpers only source/exec paths that exist in the built cpio."""
    gz = subprocess.Popen(['gzip', '-dc', str(cpio_path)], stdout=subprocess.PIPE)
    try:
        listing = subprocess.check_output(['cpio', '-tv'], stdin=gz.stdout, text=True, stderr=subprocess.DEVNULL)
        assert gz.wait() == 0, f'gzip -dc failed on {cpio_path}'
    finally:
        if gz.poll() is None:
            gz.kill()

    entries = {}
    for line in listing.splitlines():
        parts = line.split()
        if not parts:
            continue
        mode = parts[0]
        if mode.startswith('l') and ' -> ' in line:
            left, target = line.split(' -> ', 1)
            name = left.split()[-1].lstrip('./')
            entries[name] = ('l', target)
        else:
            name = parts[-1].lstrip('./')
            if name:
                entries[name] = (mode[0], None)

    def resolve(rel_path):
        cur = rel_path.lstrip('/')
        for _ in range(16):
            info = entries.get(cur)
            if info is None:
                return None
            kind, target = info
            if kind != 'l':
                return cur if kind == '-' else None
            if target.startswith('/'):
                cur = target.lstrip('/')
            else:
                parent = str(Path(cur).parent)
                cur = os.path.normpath(os.path.join('' if parent == '.' else parent, target)).lstrip('./')
        return None

    def read_entry(rel_path):
        resolved = resolve(rel_path)
        assert resolved is not None, f'missing or broken path in {cpio_path}: /{rel_path}'
        gz = subprocess.Popen(['gzip', '-dc', str(cpio_path)], stdout=subprocess.PIPE)
        try:
            out = subprocess.check_output(['cpio', '-i', '--to-stdout', resolved], stdin=gz.stdout,
                                          stderr=subprocess.DEVNULL, text=True)
            assert gz.wait() == 0
            return out
        finally:
            if gz.poll() is None:
                gz.kill()

    assert resolve('init') is not None, f'/init missing from {cpio_path}'
    init_text = read_entry('init')

    # Runtime mountpoints and the switch_root target-rootfs init are not inside the initramfs.
    runtime_roots = ('/proc', '/sys', '/dev', '/oldroot', '/data', '/merged')
    abs_paths = set()
    for line in init_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        cleaned = re.sub(r'"[^"]*"|\'[^\']*\'', '', stripped)
        for match in re.finditer(r'(?:^|[;\s|&!])(?:\.\s+)?(/[A-Za-z0-9._/-]+)', cleaned):
            candidate = match.group(1)
            if candidate == '/' or any(candidate == r or candidate.startswith(r + '/') for r in runtime_roots):
                continue
            if 'switch_root' in line and candidate == '/sbin/init':
                continue
            abs_paths.add(candidate)

    for path in sorted(abs_paths):
        assert resolve(path) is not None, f'{cpio_path}: /init references missing path {path}'

    state_text = read_entry('sbin/albox-mp-overlay-state')
    discover_text = read_entry('sbin/discover-root')
    grow_text = read_entry('sbin/grow-data')
    assert '/sbin/discover-root' in abs_paths
    assert '/sbin/albox-mp-overlay-state' in abs_paths
    assert '/sbin/grow-data' in abs_paths
    assert len(state_text) > 0 and len(discover_text) > 0 and len(grow_text) > 0

    required_cmds = (
        'mdev', 'blkid', 'resize2fs', 'busybox', 'switch_root', 'chmod',
        'mount', 'umount', 'awk', 'dd', 'fdisk', 'od', 'sed', 'grep',
        'find', 'stat', 'id', 'wc', 'cp', 'mv', 'rm', 'mkdir', 'cat',
        'readlink', 'basename', 'sleep', 'printf', 'sync',
    )
    search_dirs = ('sbin', 'bin', 'usr/sbin', 'usr/bin')
    for cmd in required_cmds:
        found = any(resolve(f'{d}/{cmd}') is not None for d in search_dirs)
        assert found, f'{cpio_path}: required command {cmd} missing from {search_dirs}'
    print(f'PASS MP initramfs cpio paths: {cpio_path.name} ({len(abs_paths)} abs paths, {len(required_cmds)} cmds)',
          flush=True)

    assert 'conv=fsync' not in init_text, f'{cpio_path}: /init must not use conv=fsync'
    qemu = next((p for p in ('/work/qemu-aarch64-static', shutil.which('qemu-aarch64-static'), '/usr/bin/qemu-aarch64-static') if p and Path(p).exists()), None)
    assert qemu is not None, 'qemu-aarch64-static not found'
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        gz = subprocess.Popen(['gzip', '-dc', str(cpio_path)], stdout=subprocess.PIPE)
        res = subprocess.run(['cpio', '-idm', '--no-absolute-filenames', 'bin/busybox.nosuid', 'lib/*', 'usr/lib/libc.so'],
                             cwd=tmpdir, stdin=gz.stdout, capture_output=True, text=True)
        assert gz.wait() == 0 and res.returncode == 0, res.stderr
        probe = tmpdir / 'probe'
        dd_res = subprocess.run([qemu, '-L', str(tmpdir), str(tmpdir / 'bin/busybox.nosuid'),
                                 'dd', 'if=/dev/zero', f'of={probe}', 'bs=4096', 'count=1'],
                                capture_output=True, text=True)
        assert dd_res.returncode == 0 and probe.stat().st_size == 4096, dd_res.stderr
    print(f'PASS MP initramfs busybox dd probe: {cpio_path.name}', flush=True)


def prepare_real_initramfs_copy(real_root):
    """Patch only the extracted test copy of /init and /dev helpers to prevent host devtmpfs/mdev."""
    init_path = real_root / 'init'
    init_text = init_path.read_text()
    devtmpfs_line = 'mount -t devtmpfs devtmpfs /dev || halt_boot "dev mount failed"'
    mdev_block = '\nmdev -s\n'
    assert devtmpfs_line in init_text, f'missing {devtmpfs_line!r} in {init_path}'
    assert mdev_block in init_text, f'missing {mdev_block!r} in {init_path}'

    patched_init = init_text.replace(
        devtmpfs_line, '/sbin/assert-private-dev || halt_boot "dev mount failed"', 1
    ).replace(mdev_block, '\n:\n', 1)

    assert 'devtmpfs' not in patched_init, 'devtmpfs still present in patched init'
    assert mdev_block not in patched_init, 'mdev -s still present in patched init'
    for expected in ('. /sbin/discover-root', '. /sbin/albox-mp-overlay-state', '/sbin/grow-data --mp-initramfs'):
        assert expected in patched_init, f'missing {expected!r} in patched init'
    init_path.write_text(patched_init)
    init_path.chmod(0o755)

    sbin_dir = real_root / 'sbin'
    sbin_dir.mkdir(parents=True, exist_ok=True)
    assert_dev = sbin_dir / 'assert-private-dev'
    assert_dev.write_text(
        '#!/bin/sh\n'
        'awk \'$2 == "/dev" && $3 == "tmpfs" { ok=1 } $3 == "devtmpfs" { bad=1 } END { exit !(ok && !bad) }\' "${MP_TEST_PROC_MOUNTS:-/proc/mounts}" || {\n'
        '    echo "ABORT: host devtmpfs mounted or /dev not tmpfs" >&2\n'
        '    exit 99\n'
        '}\n'
    )
    assert_dev.chmod(0o755)

    bin_dir = real_root / 'bin'
    bin_dir.mkdir(parents=True, exist_ok=True)
    mount_wrapper = bin_dir / 'mount'
    if mount_wrapper.exists() or mount_wrapper.is_symlink():
        mount_wrapper.unlink()
    mount_wrapper.write_text(
        '#!/bin/sh\n'
        'for arg in "$@"; do\n'
        '    case "$arg" in\n'
        '        *devtmpfs*)\n'
        '            echo "ABORT: devtmpfs mount refused: $*" >&2\n'
        '            exit 99\n'
        '            ;;\n'
        '    esac\n'
        'done\n'
        'exec /bin/busybox.nosuid mount "$@"\n'
    )
    mount_wrapper.chmod(0o755)

    mdev_wrapper = sbin_dir / 'mdev'
    if mdev_wrapper.exists() or mdev_wrapper.is_symlink():
        mdev_wrapper.unlink()
    mdev_wrapper.write_text(
        '#!/bin/sh\n'
        'awk \'$2 == "/dev" && $3 == "tmpfs" { ok=1 } $3 == "devtmpfs" { bad=1 } END { exit !(ok && !bad) }\' "${MP_TEST_PROC_MOUNTS:-/proc/mounts}" || {\n'
        '    echo "ABORT: mdev refused (devtmpfs or non-tmpfs /dev)" >&2\n'
        '    exit 99\n'
        '}\n'
        'exit 0\n'
    )
    mdev_wrapper.chmod(0o755)


def build_real_probe_script(real_root, nodes):
    """Build the isolated namespace probe script with private tmpfs /dev and fail-closed devtmpfs guards."""
    char_nodes = [
        ('null', 1, 3),
        ('zero', 1, 5),
        ('full', 1, 7),
        ('random', 1, 8),
        ('urandom', 1, 9),
        ('tty', 5, 0),
        ('ptmx', 5, 2),
    ]
    lines = [
        '#!/bin/sh',
        'set -eu',
        'mount --make-rprivate /',
        'awk \'$3 == "devtmpfs" { found=1 } END { exit found }\' /proc/mounts || { echo "ABORT: host devtmpfs mounted" >&2; exit 99; }',
        f'mkdir -p {real_root}/proc {real_root}/dev',
        f'mount -t proc proc {real_root}/proc',
        f'mount --bind /work/cmdline {real_root}/proc/cmdline',
        f'mount -t tmpfs -o mode=0755,nosuid,strictatime tmpfs {real_root}/dev',
    ]
    for name, major, minor in char_nodes:
        lines.append(f'mknod -m 666 {real_root}/dev/{name} c {major} {minor}')
    lines.extend([
        ': >/work/real-console.log',
        f': >{real_root}/dev/console',
        f'mount --bind /work/real-console.log {real_root}/dev/console',
    ])
    for node in nodes:
        name = Path(node).name
        lines.append(
            f'IFS=: read -r maj min < /sys/class/block/{name}/dev && mknod -m 660 {real_root}/dev/{name} b "$maj" "$min"'
        )
    lines.extend([
        f'awk -v dev="{real_root}/dev" \'$2 == dev && $3 == "tmpfs" {{ ok=1 }} $3 == "devtmpfs" {{ bad=1 }} END {{ exit !(ok && !bad) }}\' /proc/mounts || {{ echo "ABORT: pre-chroot devtmpfs or non-tmpfs /dev" >&2; exit 99; }}',
        f'timeout 15 chroot {real_root} /qemu-aarch64-static /bin/sh /init >/work/real-init.log 2>&1 || true',
        'awk \'$3 == "devtmpfs" { found=1 } END { exit found }\' /proc/mounts || { echo "ABORT: post-chroot devtmpfs mounted" >&2; exit 99; }',
        f'grep -E " {real_root}/merged " /proc/mounts >/work/real-mounts.log || true',
        f'grep -E " {real_root}/merged/mnt/(albox-lower|data) " /proc/mounts >>/work/real-mounts.log || true',
    ])
    return '\n'.join(lines) + '\n'


def boot_real_initramfs():
    """Boot the test-isolated /init from the built albox-mp-initramfs cpio up to overlay mount."""
    assert_no_devtmpfs('real-initramfs start')
    cpio_path = artifact('albox-mp-initramfs-solovox-z8pro-*.cpio.gz')
    check_initramfs_cpio(cpio_path)
    real_root = Path('/work/real-root')
    real_root.mkdir(exist_ok=True)
    run('mount', '-t', 'tmpfs', 'tmpfs', str(real_root))
    try:
        gz = subprocess.Popen(['gzip', '-dc', str(cpio_path)], stdout=subprocess.PIPE)
        run('cpio', '-idm', cwd=real_root, stdin=gz.stdout,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert gz.wait() == 0
        prepare_real_initramfs_copy(real_root)
        shutil.copy('/work/qemu-aarch64-static', real_root / 'qemu-aarch64-static')
        disk, nodes = make_disk('duo', 'A')
        try:
            root = Path(f'{disk}p2')
            prepare_root(root, 'duo')
            cmdline = Path('/work/cmdline')
            cmdline.write_text('console=ttyS0 root=PARTUUID=abcd1234-02 ro\n')
            probe_script = Path('/work/real-probe.sh')
            probe_script.write_text(build_real_probe_script(real_root, nodes))
            probe_script.chmod(0o755)
            run('unshare', '--mount', '--pid', '--fork', '--kill-child', str(probe_script))
            assert_no_devtmpfs('after real-initramfs')
            mounts_text = Path('/work/real-mounts.log').read_text()
            console_text = Path('/work/real-console.log').read_text() if Path('/work/real-console.log').exists() else ''
            init_log = Path('/work/real-init.log').read_text() if Path('/work/real-init.log').exists() else ''
            diag = f'mounts:\n{mounts_text}\nconsole:\n{console_text}\ninit:\n{init_log}'
            assert 'devtmpfs' not in mounts_text, diag
            assert 'overlay /work/real-root/merged overlay rw,' in mounts_text, diag
            assert '/work/real-root/merged/mnt/albox-lower ext4 ro,' in mounts_text, diag
            assert '/work/real-root/merged/mnt/data ext4 rw,' in mounts_text, diag
            assert 'halting' not in console_text, diag
            assert 'booting plain ext4,ro' not in console_text, diag
            print('PASS MP real initramfs: unmodified /init mounted overlay + ro lower + rw data', flush=True)
        finally:
            for node in nodes[1:]:
                node.unlink(missing_ok=True)
            run('losetup', '-d', str(disk))
    finally:
        run('umount', '-l', str(real_root))
        assert_no_devtmpfs('real-initramfs end')


def check_real_initramfs_safety(cpio_path):
    """Unprivileged self-check of host-safety guards, wrappers, and shell syntax."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_root = Path(tmpdir)
        gz = subprocess.Popen(['gzip', '-dc', str(cpio_path)], stdout=subprocess.PIPE)
        cpio = subprocess.run(
            ['cpio', '-i', '--to-stdout', 'init'],
            stdin=gz.stdout, capture_output=True, text=True, check=True,
        )
        assert gz.wait() == 0
        (tmp_root / 'init').write_text(cpio.stdout)
        (tmp_root / 'bin').mkdir()
        (tmp_root / 'sbin').mkdir()
        (tmp_root / 'bin' / 'mount').symlink_to('/bin/busybox.nosuid')
        (tmp_root / 'sbin' / 'mdev').symlink_to('/bin/busybox.nosuid')

        prepare_real_initramfs_copy(tmp_root)

        patched_init = (tmp_root / 'init').read_text()
        assert 'devtmpfs' not in patched_init
        assert '\nmdev -s\n' not in patched_init
        for expected in ('. /sbin/discover-root', '. /sbin/albox-mp-overlay-state', '/sbin/grow-data --mp-initramfs'):
            assert expected in patched_init

        shipped_init = (ROOT / 'meta-albox/recipes-core/images/files/albox-mp-init').read_text()
        assert 'mount -t devtmpfs devtmpfs /dev' in shipped_init
        assert '\nmdev -s\n' in shipped_init

        probe_path = tmp_root / 'real-probe.sh'
        probe_text = build_real_probe_script(Path('/work/real-root'), [Path('/dev/loop0'), Path('/dev/loop0p1')])
        probe_path.write_text(probe_text)

        for script in (
            tmp_root / 'init',
            tmp_root / 'sbin/assert-private-dev',
            tmp_root / 'bin/mount',
            tmp_root / 'sbin/mdev',
            probe_path,
        ):
            run('/bin/sh', '-n', str(script))

        res_mount = subprocess.run(
            ['/bin/sh', str(tmp_root / 'bin/mount'), '-t', 'devtmpfs', 'devtmpfs', '/dev'],
            capture_output=True, text=True,
        )
        assert res_mount.returncode == 99, res_mount
        assert 'ABORT: devtmpfs mount refused' in res_mount.stderr, res_mount.stderr

        mounts_a = tmp_root / 'mounts_a'
        mounts_a.write_text('devtmpfs /dev devtmpfs rw 0 0\n')
        mounts_b = tmp_root / 'mounts_b'
        mounts_b.write_text('ext4 / ext4 rw 0 0\n')
        mounts_c = tmp_root / 'mounts_c'
        mounts_c.write_text('tmpfs /dev tmpfs rw 0 0\n')

        for tool, args in (
            (tmp_root / 'sbin/assert-private-dev', []),
            (tmp_root / 'sbin/mdev', ['-s']),
        ):
            for mfile, expected_rc in ((mounts_a, 99), (mounts_b, 99), (mounts_c, 0)):
                env = os.environ.copy()
                env['MP_TEST_PROC_MOUNTS'] = str(mfile)
                res = subprocess.run(['/bin/sh', str(tool), *args], env=env, capture_output=True, text=True)
                assert res.returncode == expected_rc, (tool, mfile, res.returncode, res.stderr)

        try:
            assert_no_devtmpfs('synthetic', mounts_path=str(mounts_a))
        except AssertionError:
            pass
        else:
            raise AssertionError('assert_no_devtmpfs did not raise on devtmpfs')
        assert_no_devtmpfs('synthetic', mounts_path=str(mounts_c))

        assert 'mount --make-rprivate /' in probe_text
        assert 'mount -t tmpfs' in probe_text
        assert 'exit 99' in probe_text
        assert ': >/work/real-root/dev/console\nmount --bind /work/real-console.log /work/real-root/dev/console' in probe_text
        assert 'loop0' in probe_text
        assert 'mount -t devtmpfs' not in probe_text
        print('PASS MP real-initramfs safety: test copy strips devtmpfs/mdev, wrappers fail closed (rc=99), shipped /init intact')


def check_shared_profile_contract():
    init = (ROOT / 'meta-albox/recipes-core/images/files/albox-mp-init').read_text()
    common = (ROOT / 'meta-albox/recipes-core/images/albox-image-common.inc').read_text()
    mp_recipe = (ROOT / 'meta-albox/recipes-core/images/albox-image-simple-graphics-mp.bb').read_text()
    dev_recipe = (ROOT / 'meta-albox/recipes-core/images/albox-image-simple-graphics.bb').read_text()
    discover = (ROOT / 'meta-solovox/recipes-core/images/files/mp-initramfs/discover-root').read_text()
    assert init.index('\nparse_boot_mode\n') < init.index('. /sbin/discover-root')
    assert init.index('validate_boot_profile || plain_boot') < init.index('mp_read_request || plain_boot')
    assert 'if [ "$BOOT_PROFILE" = mp ]; then' in init
    assert 'MP reset arguments are unavailable in dev profile' in init
    assert 'validate_boot_profile()' in init and '[ ! -L "$profile_file" ]' in init
    assert '"${MP_SAFE:-0}" = 1' in discover
    assert 'albox_overlay_rootfs()' in common and 'albox_mp_read_only_rootfs()' not in mp_recipe
    assert 'ALBOX_BOOT_PROFILE = "mp"' in mp_recipe
    assert 'ALBOX_BOOT_PROFILE:solovox-z8pro = "dev"' in dev_recipe
    assert 'read-only-rootfs' in dev_recipe and 'IMAGE_FEATURES:remove:solovox-z8pro' in dev_recipe
    assert 'mount --bind /data/identity/dropbear /merged/etc/dropbear' in init
    print('PASS shared profile contract: same initramfs, validated MP/dev profile gate, data identity bind')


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
    check_shared_profile_contract()
    if len(sys.argv) == 3 and sys.argv[1] == '--check-cpio':
        check_initramfs_cpio(Path(sys.argv[2]))
        return
    if len(sys.argv) == 3 and sys.argv[1] == '--check-safety':
        check_real_initramfs_safety(Path(sys.argv[2]))
        return
    if len(sys.argv) == 2 and sys.argv[1] == '--real-initramfs-inside':
        boot_real_initramfs()
        return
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
        if not fallback_only and '--duo-only' not in sys.argv[1:] and '--single-only' not in sys.argv[1:]:
            run('docker', 'run', '--rm', '--privileged', '--user', '0',
                '-v', f'{SCRATCH}:/work', '-v', f'{ROOT}:/repo:ro',
                IMAGE, 'python3', '/repo/meta-solovox/tests/test_mp_boot_qemu.py', '--real-initramfs-inside')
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
    if len(sys.argv) == 3 and sys.argv[1] == '--check-cpio':
        check_initramfs_cpio(Path(sys.argv[2]))
    else:
        main()
