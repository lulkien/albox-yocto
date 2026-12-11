#!/usr/bin/env python3
"""Offline MP rootfs and runtime opkg proof."""
from pathlib import Path
from loop_dev_helper import ensure_loop_device
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = Path('/tmp/agentboard/scratch/T614-opkg')
IMAGE = 'solovox-yocto-host:scarthgap'
REQUIRED = ('opkg', 'update-rc.d', 'update-alternatives-opkg', 'base-passwd', 'shadow')
PACKAGE = 'mp-opkg-runtime-probe'
IPK = f'{PACKAGE}_1.0-r0_all.ipk'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(path):
    with open(path, 'rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def clean_scratch():
    if SCRATCH.exists():
        run('docker', 'run', '--rm', '--user', '0', '-v', f'{SCRATCH}:/work',
            IMAGE, 'sh', '-c', 'rm -rf /work/*')
        shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True)


def mp_manifest():
    candidates = [
        path
        for workdir in ROOT.glob('tmp/work/*/albox-image-simple-graphics-mp/*')
        for path in workdir.glob('deploy-*/albox-image-simple-graphics-mp-*.manifest')
        if path.is_file()
    ]
    require(candidates, 'no MP rootfs manifest; run bitbake -c rootfs albox-image-simple-graphics-mp first')
    return max(candidates, key=lambda path: path.stat().st_mtime)


def check_rootfs(manifest):
    packages = {line.split()[0] for line in manifest.read_text().splitlines() if line.strip()}
    require(set(REQUIRED) <= packages, f'MP manifest lacks {sorted(set(REQUIRED) - packages)}')
    rootfs = manifest.parents[1] / 'rootfs'
    status = rootfs / 'var/lib/opkg/status'
    require(status.is_file(), f'MP status database missing at {status}')
    installed = status.read_text().count('Status: install ok installed')
    require(installed >= len(packages), f'MP status has only {installed} installed entries')
    require((rootfs / 'etc/opkg/base-feeds.conf').is_file(), 'MP base-feeds.conf missing')
    print(f'PASS MP rootfs manifest: {" ".join(REQUIRED)}; status populated', flush=True)
    return rootfs


def build_fixture(directory):
    package = directory / 'pkg'
    control = package / 'CONTROL'
    (package / 'etc/init.d').mkdir(parents=True)
    (package / 'usr/bin').mkdir(parents=True)
    control.mkdir()
    (control / 'control').write_text(
        f'Package: {PACKAGE}\n'
        'Version: 1.0-r0\n'
        'Architecture: all\n'
        'Maintainer: T614\n'
        'Description: MP runtime opkg probe\n'
    )
    service = package / 'etc/init.d/mp-opkg-probe'
    service.write_text(
        '#!/bin/sh\n'
        'case "$1" in\n'
        '  start) echo started >>/var/lib/opkg/mp-probe-service.log ;;\n'
        '  stop) echo stopped >>/var/lib/opkg/mp-probe-service.log ;;\n'
        'esac\n'
    )
    alternative = package / 'usr/bin/mp-opkg-probe'
    alternative.write_text('#!/bin/sh\necho alternative\n')
    (control / 'postinst').write_text(
        '#!/bin/sh\n'
        'set -e\n'
        'update-rc.d mp-opkg-probe defaults 60\n'
        'update-alternatives --install /usr/bin/mp-opkg-tool mp-opkg-tool /usr/bin/mp-opkg-probe 60\n'
    )
    (control / 'prerm').write_text(
        '#!/bin/sh\n'
        'set -e\n'
        'update-rc.d -f mp-opkg-probe remove\n'
        'update-alternatives --remove mp-opkg-tool /usr/bin/mp-opkg-probe\n'
    )
    for path in (service, alternative, control / 'postinst', control / 'prerm'):
        path.chmod(0o755)
    opkg_utils = ROOT / 'tmp/sysroots-components/x86_64/opkg-utils-native/usr/bin'
    require((opkg_utils / 'opkg-build').is_file(), 'native opkg-build missing')
    env = os.environ.copy()
    env['PATH'] = f'{opkg_utils}:{env.get("PATH", "")}'
    run('opkg-build', '-c', '-o', 'root', '-g', 'root', 'pkg', str(directory), cwd=directory, env=env)
    require((directory / IPK).is_file(), f'{IPK} was not built')


BOOT_SCRIPT = '''#!/bin/sh
set -e
mount --make-rprivate /
awk '$3 == "devtmpfs" { found=1 } END { exit found }' /proc/mounts || { echo "ABORT: host devtmpfs mounted" >&2; exit 99; }
phase="$1"
lower_dev="$2"
data_dev="$3"
work=/work
mkdir -p "$work/lower" "$work/data" "$work/merged" "$work/fixture" "$work/results/$phase"
mount -t ext4 -o ro,noload "$lower_dev" "$work/lower"
mount -t ext4 -o rw,nodev,nosuid "$data_dev" "$work/data"
MP_DATA="$work/data"
MP_LOWER="$work/lower"
MP_SLOT=single
. /repo/meta-albox/recipes-core/images/files/albox-mp-overlay-state
mp_select_upper
mount -t overlay overlay -o "lowerdir=$work/lower,upperdir=$MP_UPPER,workdir=$MP_WORK" "$work/merged"
mkdir -p "$work/merged/mnt/albox-lower" "$work/merged/mnt/data" "$work/merged/fixture"
mount --move "$work/lower" "$work/merged/mnt/albox-lower"
mount --move "$work/data" "$work/merged/mnt/data"
mount --bind "$work/fixture" "$work/merged/fixture"
mount -t proc proc "$work/merged/proc"
mount -t sysfs sysfs "$work/merged/sys"
mount -t tmpfs -o mode=0755,nosuid,strictatime tmpfs "$work/merged/dev"
mknod -m 0666 "$work/merged/dev/null" c 1 3
mknod -m 0666 "$work/merged/dev/zero" c 1 5
mknod -m 0666 "$work/merged/dev/full" c 1 7
mknod -m 0666 "$work/merged/dev/random" c 1 8
mknod -m 0666 "$work/merged/dev/urandom" c 1 9
mknod -m 0666 "$work/merged/dev/tty" c 5 0
mknod -m 0600 "$work/merged/dev/console" c 5 1
mknod -m 0666 "$work/merged/dev/ptmx" c 5 2
mkdir -p "$work/merged/dev/pts"
mount -t devpts devpts -o gid=5,mode=0620,ptmxmode=0666 "$work/merged/dev/pts"
cp "$work/qemu-aarch64-static" "$work/merged/qemu-aarch64-static"
case "$phase" in
  install)
    action='opkg install --force_postinstall /fixture/mp-opkg-runtime-probe_1.0-r0_all.ipk; /etc/init.d/rcS >/var/lib/opkg/mp-probe-rcs-install.log 2>&1; echo install >/var/lib/opkg/mp-probe-rcs-install.done'
    ;;
  reboot)
    action='/etc/init.d/rcS >/var/lib/opkg/mp-probe-rcs-reboot.log 2>&1; echo reboot >/var/lib/opkg/mp-probe-rcs-reboot.done'
    ;;
  remove)
    action='opkg remove mp-opkg-runtime-probe; /etc/init.d/rcS >/var/lib/opkg/mp-probe-rcs-remove.log 2>&1; echo remove >/var/lib/opkg/mp-probe-rcs-remove.done'
    ;;
  *) exit 1 ;;
esac
chroot "$work/merged" /qemu-aarch64-static /bin/sh -c "set -e; export PATH=/usr/bin:/bin:/usr/sbin:/sbin; $action; awk '\\$3 ~ /^devtmpfs$/ { found=1 } END { exit found }' /proc/mounts || { echo 'ABORT: host devtmpfs mounted in chroot' >&2; exit 99; }"
awk '$3 == "devtmpfs" { found=1 } END { exit found }' /proc/mounts || { echo "ABORT: host devtmpfs mounted after chroot" >&2; exit 99; }
upper="$work/merged/mnt/data/overlay/root/$MP_SLOT/ids/$MP_ID/upper"
results="$work/results/$phase"
cp "$upper/var/lib/opkg/status" "$results/status"
if [ -f "$upper/var/lib/opkg/mp-probe-service.log" ]; then
  cp "$upper/var/lib/opkg/mp-probe-service.log" "$results/service.log"
else
  : >"$results/service.log"
fi
if [ -L "$upper/etc/rc2.d/S60mp-opkg-probe" ]; then
  readlink "$upper/etc/rc2.d/S60mp-opkg-probe" >"$results/service-link"
else
  : >"$results/service-link"
fi
if [ -L "$upper/usr/bin/mp-opkg-tool" ]; then
  readlink "$upper/usr/bin/mp-opkg-tool" >"$results/alternative-link"
else
  : >"$results/alternative-link"
fi
cp "$upper/var/lib/opkg/mp-probe-rcs-$phase.done" "$results/rcs-done"
'''


def check_phase(phase, results_root):
    results = results_root / phase
    require((results / 'rcs-done').read_text().strip() == phase, f'{phase}: full rcS did not finish')
    return {
        'status': (results / 'status').read_text(),
        'service': (results / 'service.log').read_text(),
        'service_link': (results / 'service-link').read_text().strip(),
        'alternative_link': (results / 'alternative-link').read_text().strip(),
    }


def check_install(phase, results_root):
    result = check_phase(phase, results_root)
    require(f'Package: {PACKAGE}\n' in result['status'], f'{phase}: package absent from status')
    require('Status: install ok installed' in result['status'], f'{phase}: package not installed in status')
    require(result['service_link'] == '../init.d/mp-opkg-probe', f'{phase}: service link wrong')
    require(result['alternative_link'] == '/usr/bin/mp-opkg-probe', f'{phase}: alternative link wrong')
    require('started' in result['service'], f'{phase}: service did not run in rcS')
    return result


def assert_no_devtmpfs(context):
    for line in Path('/proc/mounts').read_text().splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] == 'devtmpfs':
            raise AssertionError(f'host devtmpfs mounted ({context}): {line}')


def inside():
    assert_no_devtmpfs('inside start')
    work = Path('/work')
    for name in ('lower', 'data', 'merged', 'fixture', 'results'):
        (work / name).mkdir(exist_ok=True)
    (work / 'boot.sh').write_text(BOOT_SCRIPT)
    (work / 'boot.sh').chmod(0o755)
    lower_image = work / 'lower.ext4'
    data_image = work / 'data.ext4'
    run('truncate', '-s', '1G', str(lower_image))
    run('truncate', '-s', '256M', str(data_image))
    run('mkfs.ext4', '-q', '-F', '-L', 'rootfs', str(lower_image))
    run('mkfs.ext4', '-q', '-F', '-L', 'data', str(data_image))
    ensure_loop_device()
    lower_dev = subprocess.check_output(['losetup', '--find', '--show', str(lower_image)], text=True).strip()
    ensure_loop_device()
    data_dev = subprocess.check_output(['losetup', '--find', '--show', str(data_image)], text=True).strip()
    mounted = False
    try:
        run('mount', '-t', 'ext4', '-o', 'rw', lower_dev, str(work / 'lower'))
        mounted = True
        run('cp', '-a', '/repo-root/.', str(work / 'lower'))
        (work / 'lower/etc/albox-mp-lower-id').write_text('single-' + 'a' * 64 + '\n')
        run('umount', str(work / 'lower'))
        shutil.copy(work / IPK, work / 'fixture' / IPK)
        mounted = False
        before = digest(lower_image)
        for phase in ('install', 'reboot', 'remove'):
            run('unshare', '--mount', '--pid', '--fork', '--kill-child',
                '/bin/sh', str(work / 'boot.sh'), phase, lower_dev, data_dev)
        after = digest(lower_image)
        require(before == after, 'MP lower changed during runtime installs')
        installed = check_install('install', work / 'results')
        rebooted = check_install('reboot', work / 'results')
        require(len(rebooted['service'].splitlines()) >= len(installed['service'].splitlines()),
                'reboot lost the service start log')
        removed = check_phase('remove', work / 'results')
        require(f'Package: {PACKAGE}\n' not in removed['status'], f'package still installed: {PACKAGE}')
        require(not removed['service_link'] and not removed['alternative_link'], 'remove left service or alternative links')
        require(removed['service'] == rebooted['service'], 'service ran after package removal')
        print('PASS MP ipk: service and alternative install/remove survive rcS reboot', flush=True)
    finally:
        if mounted:
            subprocess.run(['umount', str(work / 'lower')], check=False)
        subprocess.run(['losetup', '-d', lower_dev], check=False)
        subprocess.run(['losetup', '-d', data_dev], check=False)
        assert_no_devtmpfs('inside end')


def main():
    if sys.argv[1:] == ['--inside']:
        inside()
        return
    clean_scratch()
    try:
        manifest = mp_manifest()
        rootfs = check_rootfs(manifest)
        build_fixture(SCRATCH)
        shutil.copy('/usr/bin/qemu-aarch64-static', SCRATCH / 'qemu-aarch64-static')
        run('docker', 'run', '--rm', '--privileged', '--user', '0',
            '-v', f'{SCRATCH}:/work', '-v', f'{ROOT}:/repo:ro', '-v', f'{rootfs}:/repo-root:ro',
            IMAGE, 'python3', '/repo/meta-solovox/tests/test_mp_opkg_runtime.py', '--inside')
    finally:
        clean_scratch()


if __name__ == '__main__':
    main()
