#!/usr/bin/env python3
"""MP boot-policy and image wiring checks without a BitBake image build."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[4]
RECIPE = ROOT / 'meta-albox/recipes-core/images/albox-image-simple-graphics-mp.bb'
COMMON = ROOT / 'meta-albox/recipes-core/images/albox-image-common.inc'
POLICY = ROOT / 'meta-albox/recipes-core/images/files/albox-root-mount-policy'
INIT = ROOT / 'meta-albox/recipes-core/images/files/albox-mp-init'
STATE = ROOT / 'meta-albox/recipes-core/images/files/albox-mp-overlay-state'
RESET = ROOT / 'meta-albox/recipes-core/images/files/albox-mp-reset'
HASH = ROOT / 'meta-albox/recipes-core/images/files/albox-mp-lower-id.py'
MP_INIT_RECIPE = ROOT / 'meta-albox/recipes-core/mp-init/albox-mp-init_1.0.bb'
DISCOVER_RECIPE = ROOT / 'meta-solovox/recipes-core/mp-init/solovox-mp-discover_1.0.bb'
INITRAMFS_RECIPE = ROOT / 'meta-solovox/recipes-core/images/albox-mp-initramfs.bb'
DISCOVER = ROOT / 'meta-solovox/recipes-core/images/files/mp-initramfs/discover-root'
APPEND = ROOT / 'meta-solovox/recipes-core/images/albox-image-%.bbappend'
SOLOVOX_IMAGE_COMMON = ROOT / 'meta-solovox/recipes-core/images/solovox-image-common.inc'
SINGLE_CONF = ROOT / 'meta-solovox/recipes-kernel/linux/files/extlinux.conf'
DUO_CONF = ROOT / 'meta-solovox/recipes-core/images/files/extlinux-duo.conf'
GROW = ROOT / 'meta-solovox/recipes-core/grow-data/files/grow-data'
INITTAB = ROOT / 'poky/meta/recipes-core/busybox/files/inittab'
UDHCPC_SCRIPT = ROOT / 'poky/meta/recipes-core/busybox/files/simple.script'
FSTAB = ROOT / 'meta-solovox/recipes-core/base-files/files/fstab'
DROPBEAR_PATCH = ROOT / 'meta-albox/recipes-core/dropbear/files/dropbear-overlay-guard'
FSTAB = ROOT / 'meta-solovox/recipes-core/base-files/files/fstab'


def check_policy(mounts, expected):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        (path / 'mounts').write_text(mounts)
        source = POLICY.read_text().replace('/proc/mounts', str(path / 'mounts'))
        source = source.replace('>/dev/console', f'>>{path / "console"}')
        source = source.replace('while :; do sleep 60; done', 'exit 90')
        script = path / 'policy'
        script.write_text(source)
        result = subprocess.run(['/bin/sh', str(script)], capture_output=True, text=True, timeout=5)
        assert result.returncode == expected, (mounts, result)
        return (path / 'console').read_text() if (path / 'console').exists() else ''


def check_fallback(case, reason, mutation=None, profile='mp', fallback_reason=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        for name in ('lower/proc', 'lower/sys', 'lower/dev', 'lower/etc', 'data', 'merged/opt/apps', 'bin'):
            (path / name).mkdir(parents=True)
        profile_path = path / 'lower/etc/albox-boot-profile'
        if profile == 'symlink':
            (path / 'lower/etc/profile-target').write_text('mp\n')
            profile_path.symlink_to('profile-target')
        elif profile is not None:
            profile_path.write_text(('invalid' if profile == 'invalid' else profile) + '\n')
        marker = path / 'lower/etc-marker'
        marker.write_text('immutable\n')
        fakebin = path / 'bin'
        (fakebin / 'mount').write_text(f'#!/bin/sh\necho "$*" >> {path}/mount-log\nexit 0\n')
        (fakebin / 'umount').write_text(f'#!/bin/sh\necho "$*" >> {path}/umount-log\n')
        (fakebin / 'mdev').write_text('#!/bin/sh\nexit 0\n')
        (fakebin / 'blkid').write_text(f'#!/bin/sh\necho {"vfat" if case == "unformatted" else "ext4"}\n')
        (fakebin / 'switch_root').write_text(f'#!/bin/sh\necho "$*" >> {path}/switch-log\n')
        dd_body = 'exit 1' if case == 'full' else 'for arg in "$@"; do case "$arg" in conv=*) exit 1 ;; esac; done\nexec /usr/bin/dd "$@"'
        (fakebin / 'dd').write_text(f'#!/bin/sh\n{dd_body}\n')
        for entry in fakebin.iterdir():
            entry.chmod(0o755)
        source = INIT.read_text()
        if mutation:
            before, after = mutation
            assert before in source
            source = source.replace(before, after, 1)
        source = source.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={fakebin}:/usr/bin:/bin')
        (path / 'cmdline').write_text('console=ttyS0 root=PARTUUID=abcd1234-01 ro\n')
        source = source.replace('/proc/cmdline', str(path / 'cmdline'))
        source = source.replace('. /sbin/discover-root', ':')
        source = source.replace('. /sbin/albox-mp-overlay-state',
                                'mp_read_lower_id() { MP_ID=single-0123456789abcdef; }; '
                                'mp_read_request() { MP_REQUEST_OP=; }')
        source = source.replace('if ! discover_root; then halt_boot "root selector invalid"; fi',
                                f'ROOT_DEV=/dev/fake-root; SLOT=single; DATA_DEV={"/dev/fake-data" if case in ("unformatted", "full") else ""}; DATA_REASON="{fallback_reason or reason}"')
        source = source.replace('/sbin/grow-data --mp-initramfs', '/bin/true')
        source = source.replace('while :; do sleep 60; done', 'exit 90')
        source = source.replace('/dev/console', str(path / 'console'))
        for old, new in (('/oldroot', str(path / 'lower')), ('/data', str(path / 'data')),
                         ('/merged', str(path / 'merged'))):
            source = source.replace(old, new)
        script = path / 'init'
        script.write_text(source)
        result = subprocess.run(['/bin/sh', str(script)], capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, (case, result, (path / 'console').read_text())
        assert reason in (path / 'console').read_text()
        assert (path / 'switch-log').read_text().startswith(str(path / 'lower'))
        assert marker.read_text() == 'immutable\n'
        mounts = (path / 'mount-log').read_text()
        assert 'overlay' not in mounts
        if case in ('missing', 'duplicate', 'unformatted'):
            assert '/dev/fake-data' not in mounts
        else:
            assert (path / 'umount-log').read_text().strip() == str(path / 'data')


def check_discovery(slot, case, mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        sysfs = path / 'sys/class/block'
        disk = path / 'sys/devices/mmcblk0'
        dev = path / 'dev'
        (path / 'proc').mkdir()
        (path / 'bin').mkdir()
        sysfs.mkdir(parents=True)
        disk.mkdir(parents=True)
        dev.mkdir()
        (dev / 'mmcblk0').touch()
        (sysfs / 'mmcblk0').symlink_to(disk)
        root_no = {'single': 1, 'A': 2, 'B': 3}[slot]
        data_no = 2 if slot == 'single' else 4
        for number in range(1, data_no + 1):
            part = disk / f'mmcblk0p{number}'
            part.mkdir()
            (part / 'partition').write_text(f'{number}\n')
            (sysfs / part.name).symlink_to(part)
            (dev / part.name).touch()
        partuuid = f'abcd1234-0{root_no}'
        (path / 'proc/cmdline').write_text(f'console=ttyS0 root=PARTUUID={partuuid} ro\n')
        labels = {data_no: 'data'}
        if case == 'missing' or case == 'unformatted':
            labels = {}
        if case == 'duplicate':
            labels[1 if data_no != 1 else 3] = 'data'
        fake = path / 'bin/blkid'
        fake.write_text('#!/bin/sh\n'
                        f'case "$*" in *PARTUUID*) echo {dev}/mmcblk0p{root_no};;\n'
                        + ''.join(f'*"{dev}/mmcblk0p{no}"*) echo {label};;\n' for no, label in labels.items())
                        + f'*TYPE*"{dev}/mmcblk0p{data_no}"*) echo {"" if case == "unformatted" else "ext4"};;\n'
                        + 'esac\n')
        fake.chmod(0o755)
        source = DISCOVER.read_text().replace('/proc/cmdline', str(path / 'proc/cmdline'))
        if mutation:
            before, after = mutation
            assert before in source
            source = source.replace(before, after, 1)
        source = source.replace('/sys/class/block', str(sysfs)).replace('/dev/', str(dev) + '/')
        source = source.replace(' -b ', ' -e ')
        script = path / 'discover'
        script.write_text(source + '\ndiscover_root || exit 1\nprintf "%s|%s|%s|%s\\n" "$ROOT_DEV" "$DATA_DEV" "$DATA_REASON" "$SLOT"\n')
        result = subprocess.run(['/bin/sh', str(script)], capture_output=True, text=True,
                                env={'PATH': f'{path / "bin"}:/usr/bin:/bin'}, timeout=5)
        assert result.returncode == 0, (slot, case, result)
        fields = result.stdout.strip().split('|')
        assert fields[0] == str(dev / f'mmcblk0p{root_no}') and fields[3] == slot, fields
        assert bool(fields[1]) == (case == 'healthy'), fields
        if case == 'duplicate':
            assert 'duplicate' in fields[2], fields
        if case == 'unformatted':
            assert 'unformatted' in fields[2], fields


def state_script(path, body, mutation=None, source_path=None):
    source = (source_path or STATE).read_text().replace('>/dev/console', f'>>{path}/console')
    if mutation:
        before, after = mutation
        assert before in source
        source = source.replace(before, after, 1)
    (path / 'state').write_text(source)
    runner = path / 'runner'
    runner.write_text(body + '\n')
    return subprocess.run(['/bin/sh', str(runner)], capture_output=True, text=True, timeout=10, cwd=path)


def check_state():
    id_a = 'single-' + 'a' * 64
    id_b = 'single-' + 'b' * 64
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        (lower / 'etc').mkdir(parents=True)
        data.mkdir()
        (lower / 'etc/albox-mp-lower-id').write_text(id_a + '\n')
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        first = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; ' +
                            'printf installed >"$MP_UPPER/opkg-marker"; printf "%s\\n" "$MP_UPPER"')
        assert first.returncode == 0 and (data / f'overlay/root/single/ids/{id_a}/upper/opkg-marker').read_text() == 'installed', first
        assert (data / 'overlay/root/single/active-id').read_text().strip() == id_a
        second = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                              'cat "$MP_UPPER/opkg-marker"')
        assert second.returncode == 0 and second.stdout.strip() == 'installed', second
        (lower / 'etc/albox-mp-lower-id').write_text(id_b + '\n')
        changed = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                               'test ! -e "$MP_UPPER/opkg-marker"; cat "$MP_DATA/overlay/root/single/active-id"')
        assert changed.returncode == 0 and changed.stdout.strip() == id_b, changed
        assert (data / f'overlay/root/single/retired/{id_a}').read_text().strip() == id_a
        assert (data / f'overlay/root/single/ids/{id_a}/upper/opkg-marker').read_text() == 'installed'
        (lower / 'etc/albox-mp-lower-id').write_text(id_a + '\n')
        rollback = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                                'cat "$MP_UPPER/opkg-marker"')
        assert rollback.returncode == 0 and rollback.stdout.strip() == 'installed', rollback
    print('PASS MP state: changed ID clean; same ID persistent; A rollback exact; old pair dormant')

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        (lower / 'etc').mkdir(parents=True)
        data.mkdir()
        (lower / 'etc/albox-mp-lower-id').write_text(id_a + '\n')
        legacy = data / 'overlay/root/single'
        (legacy / 'upper').mkdir(parents=True)
        (legacy / 'work').mkdir()
        (legacy / 'upper/legacy-marker').write_text('kept\n')
        (legacy / 'ids').mkdir(parents=True)
        (legacy / 'ids/.stage.left/upper').mkdir(parents=True)
        (legacy / f'ids/{id_a}/upper').mkdir(parents=True)
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        recovered = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                                 'test ! -e "$MP_UPPER/legacy-marker"')
        assert recovered.returncode == 0, recovered
        assert any((legacy / 'legacy').glob('pair.*/upper/legacy-marker'))
        assert not (legacy / 'ids/.stage.left').exists()
        assert (legacy / 'incomplete' / id_a).exists()
        assert (legacy / 'active-id').read_text().strip() == id_a
    print('PASS MP state: legacy pair quarantined; interrupted staging recovered before upper use')

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        (lower / 'etc').mkdir(parents=True)
        pair = data / 'overlay/root/single/ids' / id_a
        pair.parent.mkdir(parents=True)
        target = data / 'outside-pair'
        (target / 'upper').mkdir(parents=True)
        (target / 'work').mkdir()
        (target / 'upper/marker').write_text('untouched\n')
        pair.symlink_to(target, target_is_directory=True)
        (lower / 'etc/albox-mp-lower-id').write_text(id_a + '\n')
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        rejected = state_script(path, prefix + '. ./state; if mp_select_upper; then exit 77; fi; '
                                'test -z "${MP_UPPER:-}"')
        assert rejected.returncode == 0, rejected
        assert 'ID pair is a symlink' in (path / 'console').read_text()
        assert pair.is_symlink() and (target / 'upper/marker').read_text() == 'untouched\n'
    print('PASS MP state: symlinked ID pair rejected before upper selection')


def check_slot_symlink(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        outside = path / 'outside'
        (lower / 'etc').mkdir(parents=True)
        (data / 'overlay/root').mkdir(parents=True)
        outside.mkdir()
        (data / 'overlay/root/single').symlink_to(outside, target_is_directory=True)
        (lower / 'etc/albox-mp-lower-id').write_text('single-' + 'a' * 64 + '\n')
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        result = state_script(path, prefix + '. ./state; mp_select_upper', mutation)
        assert result.returncode != 0, result
        assert not list(outside.iterdir()), 'state was created outside the data filesystem'
        assert 'overlay state ancestor is unsafe' in (path / 'console').read_text()
    print('PASS MP state: symlinked slot directory rejected before upper selection')


def check_lower_id_symlink(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        (lower / 'etc').mkdir(parents=True)
        target = path / 'forged-id'
        target.write_text('single-' + 'a' * 64 + '\n')
        (lower / 'etc/albox-mp-lower-id').symlink_to(target)
        result = state_script(path, f'MP_LOWER={lower}; MP_SLOT=single\n. ./state; mp_read_lower_id', mutation)
        assert result.returncode != 0, result
        assert 'lower ID is missing or not a regular file' in (path / 'console').read_text()
    print('PASS MP state: symlinked lower ID rejected')


def check_unconfirmed_factory(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        data = path / 'data'
        data.mkdir()
        (data / 'user-marker').write_text('keep\n')
        result = state_script(path, f'MP_DATA={data}; MP_ID=single-' + 'a' * 64 +
                              '\nMP_SLOT=single\n. ./state; mp_process_reset factory no-confirm ""', mutation)
        assert result.returncode != 0, result
        assert (data / 'user-marker').read_text() == 'keep\n'
        assert 'factory reset needs confirm=ERASE-DATA' in (path / 'console').read_text()
    print('PASS MP reset: unconfirmed factory request preserves data')


def check_packaged_init(discover_mutation=None):
    recipe = MP_INIT_RECIPE.read_text()
    body = recipe.split('do_install() {\n', 1)[1].split('\n}', 1)[0]
    discover_recipe = DISCOVER_RECIPE.read_text()
    if discover_mutation:
        before, after = discover_mutation
        assert before in discover_recipe
        discover_recipe = discover_recipe.replace(before, after)
    discover_body = discover_recipe.split('do_install() {\n', 1)[1].split('\n}', 1)[0]
    initramfs_recipe = INITRAMFS_RECIPE.read_text()
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        env = dict(os.environ, D=str(path), WORKDIR=str(INIT.parent), base_sbindir='/sbin', sbindir='/usr/sbin')
        result = subprocess.run(['/bin/sh', '-ec', body], capture_output=True, text=True, env=env)
        assert result.returncode == 0, result
        discover_env = dict(os.environ, D=str(path), WORKDIR=str(DISCOVER.parent), base_sbindir='/sbin', sbindir='/usr/sbin')
        result = subprocess.run(['/bin/sh', '-ec', discover_body], capture_output=True, text=True, env=discover_env)
        assert result.returncode == 0, result
        installed_init = (path / 'init').read_text()
        assert '. /sbin/albox-mp-overlay-state' in installed_init
        assert (path / 'sbin/albox-mp-overlay-state').is_file()
        assert 'FILES:${PN} = "/init /sbin/albox-mp-overlay-state"' in recipe
        assert '. /sbin/discover-root' in installed_init
        assert (path / 'sbin/discover-root').is_file(), 'discover-root missing from /sbin in D'
        assert 'FILES:${PN} = "${base_sbindir}/discover-root"' in discover_recipe
        assert '/sbin/grow-data' in installed_init and 'ln -snf /etc/init.d/grow-data ${IMAGE_ROOTFS}/sbin/grow-data' in initramfs_recipe
    print('PASS MP package: /init sources helpers and discover-root at their installed /sbin paths')


def check_reset():
    nonce_factory = 'factory2'
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        (lower / 'etc').mkdir(parents=True)
        data.mkdir()
        (lower / 'etc/albox-mp-lower-id').write_text('single-' + 'a' * 64 + '\n')
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        setup = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                             'printf installed >"$MP_UPPER/opkg-marker"; printf user >"$MP_DATA/user-marker"')
        assert setup.returncode == 0, setup
        assert (data / ('overlay/root/single/ids/single-' + 'a' * 64 + '/upper/opkg-marker')).read_text() == 'installed'
        (data / 'another-file').write_text('old')
        factory = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_write_request factory ' +
                               nonce_factory + ' ERASE-DATA; mp_read_request; '
                               'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"')
        assert factory.returncode == 0, factory
        assert not (data / 'user-marker').exists() and not (data / 'another-file').exists()
        assert not (data / 'overlay').exists()
        assert (data / f'.mp-control/consumed/{nonce_factory}').exists()

        (data / 'after-factory').write_text('new')
        replay = state_script(path, prefix + '. ./state; mp_write_request factory ' + nonce_factory +
                              ' ERASE-DATA; mp_read_request; '
                              'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"')
        assert replay.returncode == 0 and 'already consumed' in (path / 'console').read_text(), replay
        assert (data / 'after-factory').read_text() == 'new', 'a completed nonce repeated the factory wipe'
        assert not (data / '.mp-control/reset-request').exists()

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        (lower / 'etc').mkdir(parents=True)
        data.mkdir()
        (lower / 'etc/albox-mp-lower-id').write_text('single-' + 'a' * 64 + '\n')
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        (data / 'user-marker').write_text('old')
        interrupted = state_script(
            path, prefix + '. ./state; mp_read_lower_id; mp_write_request factory interrupt ERASE-DATA; '
            'mp_read_request; mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"; '
            'exit 0',
            mutation=('mp_reset_factory || return 1',
                      'find "$MP_DATA" -xdev -mindepth 1 -maxdepth 1 ! -name .mp-control -print | '
                      'head -n 1 | while IFS= read -r entry; do rm -rf "$entry"; done\nexit 3'))
        assert interrupted.returncode == 3, interrupted
        assert (data / '.mp-control/reset-request').exists(), 'durable intent vanished during a partial wipe'
        resumed = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_read_request; '
                               'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"; '
                               'test ! -e "$MP_DATA/user-marker"')
        assert resumed.returncode == 0 and (data / '.mp-control/consumed/interrupt').exists(), resumed
    print('PASS MP reset: factory removes user marker; interruption resumes before upper mount')


def check_factory_control(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        data = path / 'data'
        data.mkdir()
        outside = path / 'outside'
        outside.write_text('untouched\n')
        prefix = f'MP_DATA={data}; MP_SLOT=single\n'
        queued = state_script(path, prefix + '. ./state; mp_write_request factory cleanup ERASE-DATA')
        assert queued.returncode == 0, queued
        control = data / '.mp-control'
        (control / 'stale').write_text('old\n')
        (control / '.hidden').write_text('old\n')
        (control / 'old-dir').mkdir()
        (control / 'old-dir/child').write_text('old\n')
        (control / 'old-link').symlink_to(outside)
        (control / 'consumed/prior-valid').write_text('prior-valid\n')
        (control / 'consumed/stale-consumed').write_text('old\n')
        (control / 'consumed/.hidden').write_text('old\n')
        (control / 'consumed/old-dir').mkdir()
        (control / 'consumed/old-link').symlink_to(outside)
        (data / 'user-marker').write_text('old\n')
        body = prefix + '. ./state; mp_read_request || exit 1; '
        body += 'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"'
        wiped = state_script(path, body, mutation)
        assert wiped.returncode == 0, wiped
        assert not (data / 'user-marker').exists()
        assert outside.read_text() == 'untouched\n'
        assert set(p.name for p in control.iterdir()) == {'consumed'}
        assert (control / 'consumed/cleanup').is_file()
        assert {p.name for p in (control / 'consumed').iterdir()} == {'prior-valid', 'cleanup'}
        (data / 'after-wipe').write_text('new\n')
        replay = state_script(path, prefix + '. ./state; mp_write_request factory cleanup ERASE-DATA; '
                              'mp_read_request; mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"')
        assert replay.returncode == 0 and (data / 'after-wipe').read_text() == 'new\n', replay
    print('PASS MP reset: command factory clears stale control and invalid consumed entries; nonce cannot replay')


def check_factory_find_failure(after_entry):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        data = path / 'data'
        data.mkdir()
        (data / 'user-marker').write_text('old\n')
        (data / 'other-marker').write_text('old\n')
        (path / 'bin').mkdir()
        fake = path / 'bin/find'
        if after_entry:
            fake.write_text(f'#!/bin/sh\n/bin/rm -f {data}/user-marker\nprintf "%s\\n" {data}/user-marker\nexit 7\n')
        else:
            fake.write_text('#!/bin/sh\nexit 7\n')
        fake.chmod(0o755)
        prefix = f'MP_DATA={data}; MP_SLOT=single\n'
        queued = state_script(path, prefix + '. ./state; mp_write_request factory retry ERASE-DATA')
        assert queued.returncode == 0, queued
        body = f'PATH={path}/bin:$PATH; export PATH\n' + prefix
        body += '. ./state; mp_read_request || exit 1; mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"'
        failed = state_script(path, body)
        assert failed.returncode != 0, failed
        assert (data / '.mp-control/reset-request').is_file()
        assert not (data / '.mp-control/consumed/retry').exists()
        assert (data / 'other-marker').is_file()
        assert 'scan or deletion failed' in (path / 'console').read_text()
        resumed = state_script(path, prefix + '. ./state; mp_read_request || exit 1; '
                               'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"')
        assert resumed.returncode == 0, resumed
        assert not (data / 'other-marker').exists()
        assert (data / '.mp-control/consumed/retry').is_file()
    print('PASS MP reset: failed find scan retains request and resumes' + (' after partial deletion' if after_entry else ''))


def check_factory_delete_failure():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        data = path / 'data'
        data.mkdir()
        (data / 'user-marker').write_text('old\n')
        (path / 'bin').mkdir()
        fake = path / 'bin/rm'
        fake.write_text('#!/bin/sh\nexit 7\n')
        fake.chmod(0o755)
        prefix = f'MP_DATA={data}; MP_SLOT=single\n'
        queued = state_script(path, prefix + '. ./state; mp_write_request factory retry-delete ERASE-DATA')
        assert queued.returncode == 0, queued
        body = f'PATH={path}/bin:$PATH; export PATH\n' + prefix
        body += '. ./state; mp_read_request || exit 1; mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"'
        failed = state_script(path, body)
        assert failed.returncode != 0, failed
        assert (data / 'user-marker').is_file()
        assert (data / '.mp-control/reset-request').is_file()
        assert not (data / '.mp-control/consumed/retry-delete').exists()
        resumed = state_script(path, prefix + '. ./state; mp_read_request || exit 1; '
                               'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"')
        assert resumed.returncode == 0 and not (data / 'user-marker').exists(), resumed
    print('PASS MP reset: failed deletion retains request and resumes')


def check_reset_command(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        (path / 'bin').mkdir()
        (path / 'data').mkdir()
        mounts = ('overlay / overlay rw,relatime 0 0\n'
                  '/dev/loop0 /mnt/albox-lower ext4 ro,relatime 0 0\n'
                  f'/dev/loop1 {path / "data"} ext4 rw,nodev,nosuid 0 0\n')
        (path / 'mounts').write_text(mounts)
        (path / 'data/user-marker').write_text('keep\n')
        (path / 'bin/reboot').write_text('#!/bin/sh\necho REBOOT-CALLED\n')
        (path / 'bin/reboot').chmod(0o755)
        source = RESET.read_text().replace('/mnt/data', str(path / 'data'))
        source = source.replace('/proc/mounts', str(path / 'mounts'))
        source = source.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={path}/bin:/usr/bin:/bin')
        if mutation:
            for before, after in mutation:
                assert before in source, before
                source = source.replace(before, after, 1)
        script = path / 'albox-mp-reset'
        script.write_text(source)
        script.chmod(0o755)
        env = dict(os.environ, PATH=f'{path}/bin:/usr/bin:/bin')
        soft = subprocess.run([str(script), '--soft', '--confirm-erase-data'],
                              capture_output=True, text=True, env=env, timeout=5)
        assert soft.returncode != 0 and 'usage: albox-mp-reset --factory --confirm-erase-data' in soft.stderr, soft
        assert (path / 'data/user-marker').read_text() == 'keep\n'
        assert not (path / 'data/.mp-control').exists()
        queued = subprocess.run([str(script), '--factory', '--confirm-erase-data'],
                                capture_output=True, text=True, env=env, timeout=5)
        assert queued.returncode == 0 and 'REBOOT-CALLED' in queued.stdout, queued
        request = (path / 'data/.mp-control/reset-request').read_text()
        assert 'op=factory' in request and 'nonce=' in request and 'confirm=ERASE-DATA' in request
        assert (path / 'data/user-marker').read_text() == 'keep\n'
        assert not list((path / 'data/.mp-control/consumed').iterdir())

        unconfirmed = subprocess.run([str(script), '--factory'], capture_output=True, text=True, env=env, timeout=5)
        assert unconfirmed.returncode != 0 and '--confirm-erase-data' in unconfirmed.stderr, unconfirmed
        assert (path / 'data/user-marker').read_text() == 'keep\n'
        shutil.rmtree(path / 'data/.mp-control')
        outside = path / 'outside-control'
        outside.mkdir()
        (path / 'data/.mp-control').symlink_to(outside, target_is_directory=True)
        refused = subprocess.run([str(script), '--factory', '--confirm-erase-data'],
                                 capture_output=True, text=True, env=env, timeout=5)
        assert refused.returncode != 0 and 'reset control path is unsafe' in refused.stderr, refused
        assert not list(outside.iterdir())
        state_prefix = f'MP_DATA={path / "data"}; MP_SLOT=single\n'
        for operation in ('mp_read_request', 'mp_write_request bogus blocked'):
            result = state_script(path, state_prefix + '. ./state; ' + operation)
            assert result.returncode != 0, result
        assert not list(outside.iterdir())
    print('PASS MP reset command: soft flag refused; factory queues a synced request and reboots; never deletes a live upper')
    print('PASS MP reset: symlinked control refused without outside writes')


def tree_bytes(path):
    return {str(entry.relative_to(path)): entry.read_bytes()
            for entry in sorted(path.rglob('*')) if entry.is_file() and not entry.is_symlink()}


def check_soft_refused(state_mutation=None, init_mutation=None):
    id_a = 'single-' + 'a' * 64
    nonce = 'soft-refused'
    for source in ('bootarg', 'request'):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            lower = path / 'lower'
            data = path / 'data'
            (lower / 'etc').mkdir(parents=True)
            (lower / 'etc/albox-boot-profile').write_text('mp\n')
            data.mkdir()
            (lower / 'etc/albox-mp-lower-id').write_text(id_a + '\n')
            state_prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'

            def state(body):
                return state_script(path, body, state_mutation)

            setup = state(state_prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                          'printf installed >"$MP_UPPER/opkg-marker"; printf user >"$MP_DATA/user-marker"')
            assert setup.returncode == 0, setup
            upper = data / f'overlay/root/single/ids/{id_a}/upper'
            assert (upper / 'opkg-marker').read_bytes() == b'installed'
            if source == 'request':
                control = data / '.mp-control'
                control.mkdir()
                (control / 'reset-request').write_text(f'op=soft\nnonce={nonce}\n')
            snapshot = tree_bytes(data)

            if source == 'request':
                console = path / 'console'
                for operation in ('mp_read_request', 'mp_write_request soft ' + nonce,
                                  'mp_process_reset soft ' + nonce + ' ""'):
                    console.write_text('')
                    refused = state(state_prefix + '. ./state; ' + operation)
                    assert refused.returncode != 0, refused
                    assert 'unsupported reset operation soft; only factory is supported' in console.read_text(), (
                        source, operation, console.read_text())
                    assert tree_bytes(data) == snapshot, (source, operation)

            (path / 'merged').mkdir()
            (path / 'bin').mkdir()
            (path / 'bin/mount').write_text(f'#!/bin/sh\necho "$*" >> {path}/mount-log\nexit 0\n')
            (path / 'bin/umount').write_text('#!/bin/sh\nexit 0\n')
            (path / 'bin/mdev').write_text('#!/bin/sh\nexit 0\n')
            (path / 'bin/blkid').write_text('#!/bin/sh\necho ext4\n')
            (path / 'bin/switch_root').write_text(f'#!/bin/sh\necho "$*" >> {path}/switch-log\n')
            for entry in (path / 'bin').iterdir():
                entry.chmod(0o755)
            cmdline = ('console=ttyS0 root=PARTUUID=abcd1234-01 ro albox.mp.reset=soft:n1\n'
                       if source == 'bootarg' else 'console=ttyS0 root=PARTUUID=abcd1234-01 ro\n')
            (path / 'cmdline').write_text(cmdline)
            state_source = STATE.read_text().replace('>/dev/console', f'>>{path}/console')
            if state_mutation:
                before, after = state_mutation
                assert before in state_source, before
                state_source = state_source.replace(before, after, 1)
            (path / 'state').write_text(state_source)
            source_init = INIT.read_text()
            if init_mutation:
                before, after = init_mutation
                assert before in source_init, before
                source_init = source_init.replace(before, after, 1)
            source_init = source_init.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={path}/bin:/usr/bin:/bin')
            source_init = source_init.replace('/proc/cmdline', str(path / 'cmdline'))
            source_init = source_init.replace('. /sbin/discover-root', ':')
            source_init = source_init.replace('. /sbin/albox-mp-overlay-state', '. ./state')
            source_init = source_init.replace('if ! discover_root; then halt_boot "root selector invalid"; fi',
                                              'ROOT_DEV=/dev/fake-root; SLOT=single; DATA_DEV=/dev/fake-data; DATA_REASON=')
            source_init = source_init.replace('/sbin/grow-data --mp-initramfs', '/bin/true')
            source_init = source_init.replace('while :; do sleep 60; done', 'exit 90')
            source_init = source_init.replace('>/dev/console', f'>>{path}/console')
            source_init = source_init.replace('/dev/console', str(path / 'console'))
            for old, new in (('/oldroot', str(lower)), ('/data', str(data)), ('/merged', str(path / 'merged'))):
                source_init = source_init.replace(old, new)
            (path / 'init').write_text(source_init)
            result = subprocess.run(['/bin/sh', str(path / 'init')], capture_output=True, text=True,
                                    cwd=path, timeout=5)
            console_path = path / 'console'
            assert result.returncode == 0, (source, result, console_path.read_text() if console_path.exists() else '')
            console = console_path.read_text()
            expected = ('unsupported MP boot argument albox.mp.reset=soft:n1; only factory reset is supported'
                        if source == 'bootarg' else 'unsupported reset operation soft; only factory is supported')
            assert expected in console, (source, console)
            assert 'overlay' not in (path / 'mount-log').read_text()
            assert tree_bytes(data) == snapshot, source
    print('PASS MP soft refusal: unsupported boot argument and op=soft request leave data and upper byte-identical')


def check_boot_modes():
    text = INIT.read_text()
    function = text.split('parse_boot_mode() {\n', 1)[1].split('\n}\nmount_present /proc proc', 1)[0]
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        for cmdline, expected in (
            ('console=ttyS0 root=PARTUUID=abcd1234-01 ro albox.mp.safe=1', 'safe=1 op= nonce= confirm= reason='),
            ('root=PARTUUID=abcd1234-01 albox.mp.reset=factory:f1 albox.mp.confirm=ERASE-DATA',
             'safe=0 op=factory nonce=f1 confirm=ERASE-DATA reason='),
            ('root=PARTUUID=abcd1234-01 albox.mp.reset=factory:f1', 'reason=factory reset needs confirm=ERASE-DATA'),
            ('root=PARTUUID=abcd1234-01 albox.mp.safe=1 albox.mp.reset=factory:f1 albox.mp.confirm=ERASE-DATA',
             'reason=safe and reset boot'),
            ('root=PARTUUID=abcd1234-01 albox.mp.safe=1 albox.mp.safe=1', 'reason=duplicate safe boot argument'),
            ('root=PARTUUID=abcd1234-01 albox.mp.reset=factory:bad! albox.mp.confirm=ERASE-DATA', 'reason=invalid reset nonce'),
        ):
            (path / 'cmdline').write_text(cmdline + '\n')
            source = ('parse_boot_mode() {\n' + function + '\n}\n'
                      'parse_boot_mode\n'
                      'printf "safe=%s op=%s nonce=%s confirm=%s reason=%s\\n" '
                      '"$MP_SAFE" "$MP_RESET_OP" "$MP_RESET_NONCE" "$MP_RESET_CONFIRM" "$MP_MODE_REASON"\n')
            source = source.replace('/proc/cmdline', str(path / 'cmdline'))
            result = subprocess.run(['/bin/sh', '-c', source], capture_output=True, text=True, timeout=5)
            assert result.returncode == 0 and expected in result.stdout, (cmdline, result)
    assert '"${MP_SAFE:-0}" = 1' in DISCOVER.read_text(), 'safe mode did not skip data discovery'
    print('PASS MP boot modes: exact safe, one-shot factory nonce; conflicts and unconfirmed factory plain ro')


def check_dev_profile_boot():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        for name in ('lower/etc', 'lower/home', 'lower/root', 'lower/proc', 'lower/sys', 'lower/dev', 'data/.mp-control', 'bin'):
            (path / name).mkdir(parents=True, exist_ok=True)
        for name in ('merged/mnt/albox-lower/home', 'merged/mnt/albox-lower/root', 'merged/opt/apps'):
            (path / name).mkdir(parents=True, exist_ok=True)
        (lower / 'etc/albox-boot-profile').write_text('dev\n')
        request = data / '.mp-control/reset-request'
        request.write_text('op=factory\nnonce=queued\n')
        fakebin = path / 'bin'
        for name, body in {
            'mount': f'#!/bin/sh\necho "$*" >> {path}/mount-log\nexit 0\n',
            'umount': '#!/bin/sh\nexit 0\n',
            'mdev': '#!/bin/sh\nexit 0\n',
            'blkid': '#!/bin/sh\necho ext4\n',
            'switch_root': f'#!/bin/sh\necho "$*" > {path}/switch-log\nexit 0\n',
        }.items():
            target = fakebin / name
            target.write_text(body)
            target.chmod(0o755)
        source = INIT.read_text()
        source = source.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={fakebin}:/usr/bin:/bin')
        (path / 'cmdline').write_text('console=ttyS0 root=PARTUUID=abcd1234-01 ro\n')
        source = source.replace('/proc/cmdline', str(path / 'cmdline'))
        source = source.replace('. /sbin/discover-root', ':')
        source = source.replace('. /sbin/albox-mp-overlay-state', '''
mp_read_lower_id() { MP_ID=single-0123456789abcdef; }
mp_select_upper() { MP_UPPER=/data/overlay/root/upper; MP_WORK=/data/overlay/root/work; mkdir -p "$MP_UPPER" "$MP_WORK"; }
mp_read_request() { echo called > "''' + str(path / 'read-request-called') + '''"; MP_REQUEST_OP=; }
mp_process_reset() { echo called > "''' + str(path / 'reset-called') + '''"; }
''')
        source = source.replace('if ! discover_root; then halt_boot "root selector invalid"; fi',
                                'ROOT_DEV=/dev/fake-root; SLOT=single; DATA_DEV=/dev/fake-data; DATA_REASON=')
        source = source.replace('/sbin/grow-data --mp-initramfs', '/bin/true')
        source = source.replace('while :; do sleep 60; done', 'exit 90')
        source = source.replace('/dev/console', str(path / 'console'))
        for old, new in (('/oldroot', str(lower)), ('/data', str(data)), ('/merged', str(path / 'merged'))):
            source = source.replace(old, new)
        (path / 'init').write_text(source)
        result = subprocess.run(['/bin/sh', str(path / 'init')], capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, (result, (path / 'console').read_text())
        assert not (path / 'read-request-called').exists(), 'dev profile read the queued MP reset request'
        assert not (path / 'reset-called').exists(), 'dev profile processed an MP reset request'
        assert request.read_text() == 'op=factory\nnonce=queued\n', 'dev profile changed the queued request'
        mounts = (path / 'mount-log').read_text()
        assert 'overlay overlay -o' in mounts and '--bind ' + str(data / 'identity/dropbear') in mounts, mounts
        assert f'{path / "merged"} /sbin/init' in (path / 'switch-log').read_text()

        (path / 'cmdline').write_text(
            'console=ttyS0 root=PARTUUID=abcd1234-01 ro albox.mp.reset=factory:x albox.mp.confirm=ERASE-DATA\n')
        result = subprocess.run(['/bin/sh', str(path / 'init')], capture_output=True, text=True, timeout=5)
        assert result.returncode == 0 and 'reset arguments are unavailable in dev profile' in (path / 'console').read_text()
        assert request.read_text() == 'op=factory\nnonce=queued\n'
    print('PASS overlay dev profile: queued reset stays untouched; explicit reset selector falls back plain ro')


def check_apps_bind_mount(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        merged = path / 'merged'
        for name in ('lower/etc', 'lower/home', 'lower/root', 'lower/proc', 'lower/sys', 'lower/dev',
                     'data/.mp-control', 'data/apps', 'bin', 'merged/mnt/albox-lower/home', 'merged/mnt/albox-lower/root',
                     'merged/opt/apps'):
            (path / name).mkdir(parents=True, exist_ok=True)
        (merged / 'opt/apps/seed').mkdir()
        (lower / 'etc/albox-boot-profile').write_text('mp\n')
        fakebin = path / 'bin'
        for name, body in {
            'mount': f'#!/bin/sh\necho "$*" >> {path}/mount-log\nexit 0\n',
            'umount': '#!/bin/sh\nexit 0\n',
            'mdev': '#!/bin/sh\nexit 0\n',
            'blkid': '#!/bin/sh\necho ext4\n',
            'switch_root': f'#!/bin/sh\necho "$*" > {path}/switch-log\nexit 0\n',
        }.items():
            target = fakebin / name
            target.write_text(body)
            target.chmod(0o755)
        source = INIT.read_text()
        if mutation:
            before, after = mutation
            assert before in source
            source = source.replace(before, after, 1)
        source = source.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={fakebin}:/usr/bin:/bin')
        (path / 'cmdline').write_text('console=ttyS0 root=PARTUUID=abcd1234-01 ro\n')
        source = source.replace('/proc/cmdline', str(path / 'cmdline'))
        source = source.replace('. /sbin/discover-root', ':')
        source = source.replace('. /sbin/albox-mp-overlay-state', '''
mp_read_lower_id() { MP_ID=single-0123456789abcdef; }
mp_select_upper() { MP_UPPER=/data/overlay/root/upper; MP_WORK=/data/overlay/root/work; mkdir -p "$MP_UPPER" "$MP_WORK"; }
mp_read_request() { MP_REQUEST_OP=; }
''')
        source = source.replace('if ! discover_root; then halt_boot "root selector invalid"; fi',
                                'ROOT_DEV=/dev/fake-root; SLOT=single; DATA_DEV=/dev/fake-data; DATA_REASON=')
        source = source.replace('/sbin/grow-data --mp-initramfs', '/bin/true')
        source = source.replace('while :; do sleep 60; done', 'exit 90')
        source = source.replace('/dev/console', str(path / 'console'))
        for old, new in (('/oldroot', str(lower)), ('/merged', str(merged)), ('/data', str(data))):
            source = source.replace(old, new)
        (path / 'init').write_text(source)
        result = subprocess.run(['/bin/sh', str(path / 'init')], capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, (result, (path / 'console').read_text())
        mounts = (path / 'mount-log').read_text()
        assert f'--bind {merged}/mnt/{str(data).lstrip("/")}/apps {merged}/opt/apps' in mounts, mounts
        assert (data / 'apps').is_dir() and not (data / 'apps').is_symlink()
    print('PASS MP apps bind: /mnt/data/apps -> /opt/apps after home and root')


def check_factory_apps_wipe(mutation=None):
    id_a = 'single-' + 'a' * 64
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        lower = path / 'lower'
        data = path / 'data'
        (lower / 'etc').mkdir(parents=True)
        data.mkdir()
        (lower / 'etc/albox-mp-lower-id').write_text(id_a + '\n')
        prefix = f'MP_DATA={data}; MP_LOWER={lower}; MP_SLOT=single\n'
        if mutation:
            before, after = mutation
            assert before in STATE.read_text()
            state_source = STATE.read_text().replace(before, after, 1)
            (path / 'state-mutant').write_text(state_source)
            state_path = path / 'state-mutant'
        else:
            state_path = STATE
        setup = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_select_upper; '
                             'mkdir -p "$MP_DATA/apps/flutter-hello-sgc" "$MP_DATA/albox-install/info"; '
                             'printf code >"$MP_DATA/apps/flutter-hello-sgc/app.toml"; '
                             'printf pkg >"$MP_DATA/albox-install/status"', source_path=state_path)
        assert setup.returncode == 0, setup
        assert (data / 'apps/flutter-hello-sgc/app.toml').read_text() == 'code'
        factory = state_script(path, prefix + '. ./state; mp_read_lower_id; mp_write_request factory wipe-apps ERASE-DATA; '
                               'mp_read_request; '
                               'mp_process_reset "$MP_REQUEST_OP" "$MP_REQUEST_NONCE" "$MP_REQUEST_CONFIRM"',
                               source_path=state_path)
        assert factory.returncode == 0, factory
        assert not (data / 'apps').exists()
        assert not (data / 'albox-install').exists()
        assert (data / '.mp-control/consumed/wipe-apps').exists()
    print('PASS MP factory reset: albox-install apps and database are removed with data')


def check_dropbear_overlay_guard(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        init_dir = path / 'init.d'
        init_dir.mkdir()
        shutil.copyfile(ROOT / 'poky/meta/recipes-core/dropbear/dropbear/init', init_dir / 'dropbear')
        subprocess.run(['patch', '--batch', '-p0', '-i', str(DROPBEAR_PATCH)], cwd=init_dir,
                       check=True, capture_output=True, text=True)
        etc = path / 'etc'
        proc = path / 'proc/self'
        bin_dir = path / 'bin'
        for directory in (etc / 'default', etc / 'dropbear', proc, bin_dir, path / 'var/run'):
            directory.mkdir(parents=True, exist_ok=True)
        (etc / 'albox-boot-profile').write_text('dev\n')
        mounts = path / 'proc/mounts'
        mountinfo = proc / 'mountinfo'
        mounts.write_text('overlay / overlay rw,relatime 0 0\n/dev/fake /mnt/data ext4 rw,nodev,nosuid 0 0\n')
        mountinfo.write_text('36 25 179:4 /identity/dropbear /etc/dropbear rw,relatime - ext4 /dev/fake rw\n')
        (etc / 'default/dropbear').write_text(f'DROPBEAR_RSAKEY_DIR={etc / "dropbear"}\n')
        daemon_log = path / 'daemon.log'
        (bin_dir / 'dropbear').write_text('#!/bin/sh\nexit 0\n')
        (bin_dir / 'dropbear').chmod(0o755)
        (bin_dir / 'dropbearkey').write_text('#!/bin/sh\nwhile [ "$#" -gt 0 ]; do if [ "$1" = -f ]; then f=$2; shift 2; else shift; fi; done\n: > "$f"\n')
        (bin_dir / 'dropbearkey').chmod(0o755)
        (bin_dir / 'start-stop-daemon').write_text(f'#!/bin/sh\necho "$*" >> {daemon_log}\nexit 0\n')
        (bin_dir / 'start-stop-daemon').chmod(0o755)
        init_script = init_dir / 'dropbear'
        source = init_script.read_text()
        source = source.replace('PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin',
                                f'PATH={bin_dir}:/bin:/usr/bin')
        source = source.replace('/etc/default/dropbear', str(etc / 'default/dropbear'))
        source = source.replace('/etc/albox-boot-profile', str(etc / 'albox-boot-profile'))
        source = source.replace('/proc/self/mountinfo', str(mountinfo)).replace('/proc/mounts', str(mounts))
        source = source.replace('/usr/sbin/dropbear', str(bin_dir / 'dropbear'))
        source = source.replace('/var/run/dropbear.pid', str(path / 'var/run/dropbear.pid'))
        if mutation:
            before, after = mutation
            assert before in source
            source = source.replace(before, after, 1)
        init_script.write_text(source)
        init_script.chmod(0o755)
        valid = subprocess.run([str(init_script), 'start'], capture_output=True, text=True, timeout=5)
        key = etc / 'dropbear/dropbear_rsa_host_key'
        assert valid.returncode == 0 and key.exists() and (key.stat().st_mode & 0o777) == 0o600, valid
        assert daemon_log.exists() and ' -r ' in daemon_log.read_text()

        for case, mnt, info in (
            ('plain-ro', '/dev/fake / ext4 ro,relatime 0 0\n/dev/fake /mnt/data ext4 rw,nodev,nosuid 0 0\n', ''),
            ('missing-identity-bind', 'overlay / overlay rw,relatime 0 0\n/dev/fake /mnt/data ext4 rw,nodev,nosuid 0 0\n', ''),
            ('readonly-data', 'overlay / overlay rw,relatime 0 0\n/dev/fake /mnt/data ext4 ro,nodev,nosuid 0 0\n', ''),
        ):
            mounts.write_text(mnt)
            mountinfo.write_text(info)
            daemon_log.unlink(missing_ok=True)
            key.unlink(missing_ok=True)
            refused = subprocess.run([str(init_script), 'start'], capture_output=True, text=True, timeout=5)
            assert refused.returncode == 0 and 'Dropbear skipped: persistent identity unavailable' in refused.stderr, (case, refused)
            assert not key.exists() and not daemon_log.exists(), case
    if mutation is None:
        print('PASS Solovox Dropbear guard: rw identity bind starts with 0600 key; plain-ro, unbound, or ro data skips')


def mutation_killed(label, check):
    try:
        check()
    except (AssertionError, subprocess.CalledProcessError):
        print(f'PASS mutation killed: {label}')
    else:
        raise AssertionError(f'mutation survived: {label}')


def check_mount_present(source):
    function = source.split('mount_present() {\n', 1)[1].split('\n}\n', 1)[0]
    with tempfile.TemporaryDirectory() as temp:
        mounts = Path(temp) / 'mounts'
        function = function.replace('/proc/mounts', str(mounts))
        script = 'mount_present() {\n' + function + '\n}\nmount_present /proc proc\n'
        missing = subprocess.run(['/bin/sh', '-c', script], capture_output=True, text=True)
        assert missing.returncode == 1 and missing.stderr == '', missing
        mounts.write_text('proc /proc proc rw 0 0\n')
        present = subprocess.run(['/bin/sh', '-c', script], capture_output=True, text=True)
        assert present.returncode == 0 and present.stderr == '', present


def check_mp_mount_rewrite(source):
    # Run the shared image shell through its common fstab/inittab rewrite.
    body = source.split('albox_overlay_rootfs() {\n', 1)[1].split('\n}\n', 1)[0]
    body = body.split('\n\tinstall -d "$root/sbin"', 1)[0]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / 'etc').mkdir()
        original_init = INITTAB.read_text()
        original_fstab = FSTAB.read_text()
        duo_fstab = original_fstab + 'LABEL=boot /boot ext4 defaults 0 2\n'
        script = 'bbfatal() { echo "$*" >&2; exit 90; }\nalbox_overlay_rootfs() {\n' + body + '\n}\nalbox_overlay_rootfs\n'

        def run(layout, init_text=original_init, fstab_text=None):
            if fstab_text is None:
                fstab_text = duo_fstab if layout == 'duo' else original_fstab
            (root / 'etc/inittab').write_text(init_text)
            (root / 'etc/fstab').write_text(fstab_text)
            result = subprocess.run(['/bin/sh', '-c', script], env={**os.environ, 'IMAGE_ROOTFS': str(root),
                                   'ALBOX_ROOTFS_LAYOUT': layout, 'ALBOX_OVERLAY_ENABLED': '1',
                                   'ALBOX_BOOT_PROFILE': 'mp', 'MACHINE': 'solovox-z8pro'},
                                     capture_output=True, text=True)
            return result, (root / 'etc/inittab').read_text(), (root / 'etc/fstab').read_text()

        result, inittab, fstab = run('duo')
        assert result.returncode == 0, result
        for entry in ('proc proc /proc', 'sysfs sysfs /sys', 'devtmpfs devtmpfs /dev'):
            assert '::sysinit:/bin/mount -t ' + entry not in inittab
        for entry in ('::sysinit:/bin/mount -t devpts devpts /dev/pts',
                      '::sysinit:/bin/mount -a', '::sysinit:/etc/init.d/rcS'):
            assert entry in inittab
        assert inittab.count('::sysinit:/sbin/albox-root-mount-policy') == 1
        assert fstab.count('LABEL=boot /boot ext4 defaults 0 2') == 1
        profile_file = root / 'etc/albox-boot-profile'
        assert profile_file.exists() and profile_file.read_text() == 'mp\n'
        assert sum(line.startswith('LABEL=data ') for line in fstab.splitlines()) == 1
        assert '/rootfs-B' not in fstab

        result, _, single_fstab = run('single')
        assert result.returncode == 0 and 'LABEL=boot /boot' not in single_fstab, result
        ro_init = original_init.replace('mount -o remount,rw /', 'mount -o remount,ro /')
        result, ro_inittab, _ = run('single', ro_init)
        assert result.returncode == 0 and ro_inittab.count('::sysinit:/sbin/albox-root-mount-policy') == 1
        for entry in ('::sysinit:/bin/mount -t proc proc /proc',
                      '::sysinit:/bin/mount -t sysfs sysfs /sys',
                      '::sysinit:/bin/mount -t devtmpfs devtmpfs /dev'):
            result, _, _ = run('duo', original_init.replace(entry + '\n', ''))
            assert result.returncode != 0 and 'mount anchor changed' in result.stderr, (entry, result)


def check_profile_lower_id_separation():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        etc = root / 'etc'
        etc.mkdir()
        (etc / 'config').write_text('same lower contents\n')
        helper = ROOT / 'meta-albox/recipes-core/images/files/albox-mp-lower-id.py'
        values = []
        for profile in ('mp', 'dev'):
            (etc / 'albox-boot-profile').write_text(profile + '\n')
            result = subprocess.run([sys.executable, str(helper), str(root), 'duo'],
                                    capture_output=True, text=True, check=True)
            values.append(result.stdout.strip())
        assert all(value.startswith('duo-') for value in values)
        assert values[0] != values[1], 'MP and dev profiles reused the same lower ID'
    print('PASS overlay lower ID: MP and dev profiles use the same format but different upper generations')


def main():
    recipe = RECIPE.read_text()
    common = COMMON.read_text()
    init = INIT.read_text()
    adapter = DISCOVER.read_text()
    append = APPEND.read_text()
    solovox_common = SOLOVOX_IMAGE_COMMON.read_text()
    inittab = INITTAB.read_text()
    fstab = FSTAB.read_text()
    assert 'read-only-rootfs' in recipe and 'overlayfs-etc' not in recipe
    assert 'ALBOX_BOOT_PROFILE = "mp"' in recipe
    assert 'albox_overlay_rootfs' in common and 'albox_mp_read_only_rootfs' not in recipe
    assert '::sysinit:/bin/mount -a' in inittab
    assert '::sysinit:/bin/mount -o remount,rw /' in inittab
    assert '::sysinit:/bin/mount -a' in inittab and '::sysinit:/etc/init.d/rcS' in inittab
    assert 'noauto,ro' in common and 'defaults,noauto,nodev,nosuid' in common
    assert 'LABEL=rootfs / ext4' in fstab and 'LABEL=data /mnt/data ext4' in fstab
    assert 'S06grow-data' in solovox_common and 'rm ${IMAGE_ROOTFS}/etc/rcS.d/S06grow-data' in solovox_common
    assert 'exec switch_root /merged /sbin/init' in init
    assert 'exec switch_root /oldroot /sbin/init' in init
    assert 'ro,noload' in init and 'rw,nodev,nosuid' in init
    assert 'root=PARTUUID=' in adapter and all(x in adapter for x in ('abcd1234-01', 'abcd1234-02', 'abcd1234-03'))
    assert 'INITRD /boot/albox-mp-initramfs.cpio.gz' in solovox_common
    awk = re.search(r"\n\tawk '(.*?)' \"\$conf\" > \"\$conf.overlay\"", solovox_common, re.S)
    assert awk, 'shared overlay selector rewrite missing'
    for layout, conf, expected in (('single', SINGLE_CONF, ('bsp',)),
                                   ('duo', DUO_CONF, ('bsp-A', 'bsp-B'))):
        output = subprocess.run(['awk', awk.group(1)], input=conf.read_text(),
                                capture_output=True, text=True, check=True).stdout
        for label in expected:
            entry = output.split(f'LABEL {label}\n', 1)[1].split('\nLABEL ', 1)[0]
            assert 'INITRD /boot/albox-mp-initramfs.cpio.gz' in entry
            assert ' ro ' in entry and ' rw ' not in entry
        if layout == 'single':
            flash = output.split('LABEL flash\n', 1)[1]
            assert 'INITRD /boot/albox-flash-initramfs.cpio.gz' in flash
            assert 'albox-mp-initramfs' not in flash
    assert '--mp-initramfs' in GROW.read_text() and 'refusing active overlay root' in GROW.read_text()
    print('PASS MP policy: single/duo anchors; mount-a and rcS keep overlay rw or plain ro')

    check_mount_present(init)
    mutation_killed('unreadable proc mounts guard', lambda: check_mount_present(
        init.replace('\t[ -r /proc/mounts ] || return 1\n', '', 1)))
    check_mp_mount_rewrite(common)
    check_profile_lower_id_separation()
    mutation_killed('MP inittab mount anchor guard', lambda: check_mp_mount_rewrite(
        common.replace('\t\t[ "$(grep -Fxc "$entry" "$inittab")" -eq 1 ] || bbfatal "Overlay BusyBox mount anchor changed: $entry"\n', '', 1)))
    mutation_killed('MP duplicate mount removal', lambda: check_mp_mount_rewrite(
        common.replace('\t\tsed -i ', '\t\t: # sed -i ', 1)))
    mutation_killed('shared profile installer', lambda: check_mp_mount_rewrite(
        common.replace('printf \'%s\\n\' "${ALBOX_BOOT_PROFILE}" > "$profile" || bbfatal "Cannot write boot profile"', ':', 1)))
    print('PASS MP mount rewrite: silent early proc probe, MP-only inittab and duo boot fstab guards')

    overlay = 'overlay / overlay rw,relatime 0 0\n/dev/loop0 /mnt/albox-lower ext4 ro,relatime 0 0\n/dev/loop1 /mnt/data ext4 rw,nodev,nosuid 0 0\n'
    assert check_policy(overlay, 0) == ''
    assert 'overlay lower' in check_policy(overlay.replace('ro,relatime', 'rw,relatime'), 90)
    assert 'overlay root' in check_policy(overlay.replace('rw,relatime', 'ro,relatime', 1), 90)
    assert check_policy('/dev/loop0 / ext4 ro,relatime 0 0\n', 0) == ''
    assert 'unexpected root' in check_policy('tmpfs / tmpfs rw 0 0\n', 90)
    print('PASS MP policy: overlay rw with ro lower; plain ext4 ro; unknown roots halt')

    for case, evidence in [('missing', 'missing LABEL=data'), ('duplicate', 'duplicate LABEL=data'),
                           ('unformatted', 'not formatted ext4'), ('full', 'unwritable or full')]:
        assert evidence in (init + adapter)
        check_fallback(case, evidence)
        print(f'PASS MP fallback: {case}; no data mount; lower unchanged')
    check_fallback('missing-profile', 'missing or invalid /etc/albox-boot-profile', profile=None)
    check_fallback('invalid-profile', 'missing or invalid /etc/albox-boot-profile', profile='invalid')
    check_fallback('symlink-profile', 'missing or invalid /etc/albox-boot-profile', profile='symlink')
    mutation_killed('profile validation', lambda: check_fallback(
        'invalid-profile', 'missing or invalid /etc/albox-boot-profile',
        ('case "$BOOT_PROFILE" in mp|dev) ;; *) return 1 ;; esac',
         'case "$BOOT_PROFILE" in mp|dev|invalid) ;; *) return 1 ;; esac'), profile='invalid',
        fallback_reason='missing LABEL=data'))
    for slot in ('single', 'A', 'B'):
        for case in ('healthy', 'missing', 'duplicate', 'unformatted'):
            check_discovery(slot, case)
    print('PASS MP discovery: single/duo root PARTUUID and same-disk data guards')

    mutation_killed('missing-data fallback', lambda: check_fallback(
        'missing', 'missing LABEL=data', ('[ -n "$DATA_DEV" ] || plain_boot "$DATA_REASON"', ':')))
    synced_probe = '{ dd if=/dev/zero of=/data/.albox-write-probe bs=4096 count=1 >/dev/null 2>&1 && sync; } || plain_boot "data is unwritable or full"'
    assert 'conv=fsync' not in init and synced_probe in init
    mutation_killed('full-data synced probe', lambda: check_fallback(
        'full', 'unwritable or full', (synced_probe, ':')))
    _check_dd_conv_init()
    mutation_killed('busybox unsupported dd conv', lambda: _check_dd_conv_init(
        (synced_probe, 'dd if=/dev/zero of=/data/.albox-write-probe bs=4096 count=1 conv=fsync >/dev/null 2>&1 || plain_boot "data is unwritable or full"')
    ))
    mutation_killed('duplicate-label guard', lambda: check_discovery(
        'A', 'duplicate', ('[ "$data_count" -gt 1 ]', '[ "$data_count" -gt 99 ]')))
    mutation_killed('unformatted guard', lambda: check_discovery(
        'single', 'unformatted', ('[ "$data_count" -eq 0 ] && [ -n "$expected_device" ]',
                                   '[ "$data_count" -eq 99 ] && [ -n "$expected_device" ]')))
    mutated_awk = awk.group(1).replace('gsub(/ rw /, " ro ")', 'gsub(/ rw /, " rw ")')
    assert mutated_awk != awk.group(1)
    mutation_killed('selector ro', lambda: assert_selector_ro(mutated_awk, SINGLE_CONF.read_text().replace(' ro ', ' rw ')))

    assert 'albox_overlay_write_lower_id' in common and 'albox-mp-lower-id.py' in common
    assert 'ROOTFS_POSTPROCESS_COMMAND:append = " ${@\'albox_overlay_write_lower_id;' in common
    assert 'do_rootfs[file-checksums] += "${ALBOX_OVERLAY_FILES_DIR}/albox-mp-lower-id.py:True"' in common
    assert 'do_rootfs[vardeps] += "ALBOX_OVERLAY_ID_SLOT ALBOX_OVERLAY_ENABLED"' in common
    assert 'IMAGE_PREPROCESS_COMMAND:append' not in common
    assert 'albox-mp-reset' in common and '/sbin/albox-mp-overlay-state' in init
    assert 'mp_select_upper || plain_boot' in init and 'mp_process_reset' in init
    assert 'lowerdir=/oldroot,upperdir=$MP_UPPER,workdir=$MP_WORK' in init
    check_packaged_init()
    mutation_killed('discover-root installed to sbindir', lambda: check_packaged_init((
        '${base_sbindir}', '${sbindir}')))
    check_state()
    check_slot_symlink()
    check_lower_id_symlink()
    check_unconfirmed_factory()
    mutation_killed('symlinked slot directory', lambda: check_slot_symlink((
        '[ -d "$1" ] && [ ! -L "$1" ] || return 1',
        '[ -d "$1" ] || return 1')))
    mutation_killed('symlinked lower ID', lambda: check_lower_id_symlink((
        'mp_file_ok() { [ -f "$1" ] && [ ! -L "$1" ]; }',
        'mp_file_ok() { [ -f "$1" ]; }')))
    mutation_killed('unconfirmed factory reset', lambda: check_unconfirmed_factory((
        '[ "$confirm" = ERASE-DATA ] || { mp_fail "factory reset needs confirm=ERASE-DATA"; return 1; }',
        ':')))
    check_reset()
    check_factory_control()
    check_factory_find_failure(False)
    check_factory_find_failure(True)
    check_factory_delete_failure()
    mutation_killed('stale factory control cleanup', lambda: check_factory_control((
        'find "$control" -xdev -mindepth 1 -maxdepth 1 ! -name reset-request ! -name consumed ! -name factory-in-progress -exec rm -rf -- {} +',
        ':')))
    mutation_killed('invalid consumed ledger cleanup', lambda: check_factory_control((
        'mp_prune_consumed || return 1', ':')))
    check_reset_command()
    check_soft_refused()
    soft_op = 'case "$op" in factory) ;; *) { mp_fail "unsupported reset operation $op; only factory is supported"; return 1; } ;; esac'
    soft_op_mutant = 'case "$op" in factory | soft) ;; *) { mp_fail "unsupported reset operation $op; only factory is supported"; return 1; } ;; esac'
    soft_request = 'case "$MP_REQUEST_OP" in factory) ;; *) { mp_fail "unsupported reset operation $MP_REQUEST_OP; only factory is supported"; return 1; } ;; esac'
    soft_request_mutant = 'case "$MP_REQUEST_OP" in factory | soft) ;; *) { mp_fail "unsupported reset operation $MP_REQUEST_OP; only factory is supported"; return 1; } ;; esac'
    mutation_killed('boot argument soft refusal', lambda: check_soft_refused(init_mutation=(
        '\t\t\talbox.mp.*) MP_MODE_REASON="unsupported MP boot argument $word; only factory reset is supported" ;;',
        '\t\t\talbox.mp.*) ;;')))
    mutation_killed('write request soft refusal', lambda: check_soft_refused(state_mutation=(
        '\t' + soft_op + '\n\tmp_control_validate || return 1\n\tmkdir -p "$control/consumed"',
        '\t' + soft_op_mutant + '\n\tmp_control_validate || return 1\n\tmkdir -p "$control/consumed"')))
    mutation_killed('read request soft refusal', lambda: check_soft_refused(state_mutation=(
        '\t' + soft_request, '\t' + soft_request_mutant)))
    mutation_killed('process reset soft refusal', lambda: check_soft_refused(state_mutation=(
        '\t' + soft_op + '\n\tmp_control_validate || return 1\n\tif [ -e "$control/reset-request" ]; then',
        '\t' + soft_op_mutant + '\n\tmp_control_validate || return 1\n\tif [ -e "$control/reset-request" ]; then')))
    mutation_killed('reset command soft refusal', lambda: check_reset_command((
        ('\t\t*) fail "usage: albox-mp-reset --factory --confirm-erase-data" ;;',
         '\t\t--soft)\n\t\t\top=soft\n\t\t\t;;'),
        ('[ "$op" = factory ] || fail "usage: albox-mp-reset --factory --confirm-erase-data"',
         'case "$op" in factory | soft) ;; *) fail "usage: albox-mp-reset --factory --confirm-erase-data" ;; esac'))))
    check_boot_modes()
    check_dev_profile_boot()
    check_apps_bind_mount()
    mutation_killed('apps bind mount', lambda: check_apps_bind_mount(
        ('mount --bind /merged/mnt/data/apps /merged/opt/apps || halt_boot "apps bind failed"', ':')))
    check_factory_apps_wipe()
    mutation_killed('factory wipe of apps and database', lambda: check_factory_apps_wipe(
        ('find "$MP_DATA" -xdev -mindepth 1 -maxdepth 1 ! -path "$control" -exec rm -rf -- {} + || { mp_fail "factory wipe scan or deletion failed"; return 1; }',
         ':')))
    check_resolv_conf()
    mutation_killed('ro-rootfs resolv.conf symlink', lambda: check_resolv_conf(mutation='omit-symlink'))
    check_dropbear_key_path()
    check_dropbear_overlay_guard()
    mutation_killed('Dropbear persistent identity guard', lambda: check_dropbear_overlay_guard(
        ('! albox_persistent_identity_ready', 'false')))
    mutation_killed('dropbear ro key-dir fallback', lambda: check_dropbear_key_path(mutation='ignore-ro'))
    check_dropbear_disabled_at_boot()
    mutation_killed('dropbear boot-disable postprocess', lambda: check_dropbear_disabled_at_boot(mutation='skip-rm'))


def _check_dd_conv_init(mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        for name in ('lower/proc', 'lower/sys', 'lower/dev', 'lower/etc', 'data', 'merged/opt/apps', 'bin'):
            (path / name).mkdir(parents=True)
        (path / 'lower/etc/albox-boot-profile').write_text('mp\n')
        fakebin = path / 'bin'
        (fakebin / 'mount').write_text('#!/bin/sh\nexit 0\n')
        (fakebin / 'umount').write_text('#!/bin/sh\nexit 0\n')
        (fakebin / 'mdev').write_text('#!/bin/sh\nexit 0\n')
        (fakebin / 'blkid').write_text('#!/bin/sh\necho ext4\n')
        (fakebin / 'switch_root').write_text('#!/bin/sh\nexit 0\n')
        (fakebin / 'dd').write_text('#!/bin/sh\nfor arg in "$@"; do case "$arg" in conv=*) exit 1 ;; esac; done\nexec /usr/bin/dd "$@"\n')
        for entry in fakebin.iterdir():
            entry.chmod(0o755)
        source = INIT.read_text()
        if mutation:
            before, after = mutation
            assert before in source
            source = source.replace(before, after, 1)
        source = source.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={fakebin}:/usr/bin:/bin')
        (path / 'cmdline').write_text('console=ttyS0 root=PARTUUID=abcd1234-01 ro\n')
        source = source.replace('/proc/cmdline', str(path / 'cmdline'))
        source = source.replace('. /sbin/discover-root', ':')
        source = source.replace('. /sbin/albox-mp-overlay-state',
                                'mp_read_lower_id() { MP_ID=single-0123456789abcdef; }; '
                                'mp_read_request() { MP_REQUEST_OP=; }; '
                                'mp_select_upper() { echo PROBE_OK > ' + str(path / 'probe-ok') + '; exit 0; }')
        source = source.replace('if ! discover_root; then halt_boot "root selector invalid"; fi',
                                'ROOT_DEV=/dev/fake-root; SLOT=single; DATA_DEV=/dev/fake-data; DATA_REASON=""')
        source = source.replace('/sbin/grow-data --mp-initramfs', '/bin/true')
        source = source.replace('while :; do sleep 60; done', 'exit 90')
        source = source.replace('/dev/console', str(path / 'console'))
        for old, new in (('/oldroot', str(path / 'lower')), ('/data', str(path / 'data')),
                         ('/merged', str(path / 'merged'))):
            source = source.replace(old, new)
        script = path / 'init'
        script.write_text(source)
        res = subprocess.run(['/bin/sh', str(script)], capture_output=True, text=True, timeout=5)
        assert res.returncode == 0, res.stderr
        assert (path / 'probe-ok').exists(), 'albox-mp-init fell back instead of passing write probe'


def check_resolv_conf(mutation=None):
    recipe = COMMON.read_text()
    assert 'ln -snf /run/resolv.conf "$root/etc/resolv.conf"' in recipe
    assert 'tmpfs' in FSTAB.read_text() and '/run' in FSTAB.read_text()
    script_src = UDHCPC_SCRIPT.read_text()
    for ro_etc in (True, False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            etc = root / 'etc'
            run = root / 'run'
            sbin = root / 'sbin'
            etc.mkdir()
            run.mkdir()
            sbin.mkdir()
            (sbin / 'ip').write_text('#!/bin/sh\nexit 0\n')
            (sbin / 'ip').chmod(0o755)
            if mutation != 'omit-symlink':
                (etc / 'resolv.conf').symlink_to(run / 'resolv.conf')
            udhcpc = root / '50default'
            udhcpc.write_text(
                script_src.replace('/SBIN_DIR', str(sbin)).replace('RESOLV_CONF="/etc/resolv.conf"', f'RESOLV_CONF="{etc}/resolv.conf"')
            )
            udhcpc.chmod(0o755)
            env = dict(os.environ, interface='eth0', ip='192.0.2.2', mask='24', dns='1.1.1.1 8.8.8.8')
            if ro_etc:
                etc.chmod(0o555)
            try:
                res = subprocess.run([str(udhcpc), 'bound'], env=env, capture_output=True, text=True, timeout=5)
            finally:
                etc.chmod(0o755)
            assert res.returncode == 0, res.stderr
            assert "can't create" not in res.stderr and 'cannot create' not in res.stderr, res.stderr
            assert (run / 'resolv.conf').read_text() == 'nameserver 1.1.1.1\nnameserver 8.8.8.8\n'
            assert (etc / 'resolv.conf').is_symlink()
    if mutation is None:
        print('PASS MP resolv.conf: /etc/resolv.conf -> /run/resolv.conf writable in overlay and ro fallback')


def check_dropbear_key_path(mutation=None):
    dropbear_init = ROOT / 'poky/meta/recipes-core/dropbear/dropbear/init'
    init_src = dropbear_init.read_text()
    for ro_key_parent in (False, True):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            etc_default = root / 'etc/default'
            var_lib = root / 'var/lib'
            bin_dir = root / 'bin'
            for d in (etc_default, var_lib, bin_dir):
                d.mkdir(parents=True)
            key_dir = var_lib / 'dropbear'
            key_file = key_dir / 'dropbear_rsa_host_key'
            (etc_default / 'dropbear').write_text(
                f'DROPBEAR_EXTRA_ARGS="-B"\nDROPBEAR_RSAKEY_DIR={key_dir}\n'
            )
            daemon_log = root / 'daemon.log'
            (bin_dir / 'dropbearkey').write_text(
                '#!/bin/sh\n'
                'f=""\n'
                'while [ "$#" -gt 0 ]; do\n'
                '  if [ "$1" = "-f" ]; then f="$2"; shift 2; continue; fi\n'
                '  shift\n'
                'done\n'
                'printf "ssh-rsa-test-key\\n" > "$f"\n'
            )
            (bin_dir / 'dropbearkey').chmod(0o755)
            (bin_dir / 'start-stop-daemon').write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$*" >> {daemon_log}\nexit 0\n'
            )
            (bin_dir / 'start-stop-daemon').chmod(0o755)
            init_script = root / 'dropbear-init'
            init_script.write_text(
                init_src.replace('/etc/default/dropbear', str(etc_default / 'dropbear'))
                .replace('/usr/sbin/dropbear', str(bin_dir / 'dropbearkey'))
                .replace('PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={bin_dir}:/bin:/usr/bin')
            )
            init_script.chmod(0o755)
            if ro_key_parent and mutation != 'ignore-ro':
                var_lib.chmod(0o555)
            try:
                res1 = subprocess.run([str(init_script), 'start'], capture_output=True, text=True, timeout=5)
                if not ro_key_parent:
                    assert res1.returncode == 0, res1.stderr
                    assert key_file.is_file() and key_file.read_text() == 'ssh-rsa-test-key\n'
                    assert f'-r {key_file}' in daemon_log.read_text()
                    key_file.write_text('persisted-key\n')
                    res2 = subprocess.run([str(init_script), 'start'], capture_output=True, text=True, timeout=5)
                    assert res2.returncode == 0, res2.stderr
                    assert key_file.read_text() == 'persisted-key\n'
                else:
                    assert res1.returncode != 0, 'expected ro /var/lib fallback to fail'
                    assert not daemon_log.exists(), 'daemon must not start when key generation fails'
            finally:
                var_lib.chmod(0o755)
    if mutation is None:
        print('PASS MP dropbear: /var/lib/dropbear/dropbear_rsa_host_key writable and persistent on overlay rw; ro fallback fails without starting daemon')


def check_dropbear_disabled_at_boot(mutation=None):
    recipe = RECIPE.read_text()
    assert 'dropbear' in recipe, 'MP recipe must keep dropbear installed'
    assert 'albox_mp_disable_dropbear_boot' in recipe, 'MP recipe missing albox_mp_disable_dropbear_boot'
    bbappend = (ROOT / 'meta-albox/recipes-core/dropbear/dropbear_%.bbappend').read_text()
    assert 'S50dropbear' in bbappend, 'shared dropbear_%.bbappend must keep S50dropbear for non-MP'
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / 'usr/sbin').mkdir(parents=True)
        (root / 'etc/init.d').mkdir(parents=True)
        (root / 'usr/sbin/dropbear').write_text('bin\n')
        (root / 'etc/init.d/dropbear').write_text('#!/bin/sh\n')
        for rc_dir, link_name in (('rc5.d', 'S50dropbear'), ('rc2.d', 'S20dropbear'), ('rc0.d', 'K20dropbear')):
            d = root / 'etc' / rc_dir
            d.mkdir(parents=True)
            (d / link_name).symlink_to('../init.d/dropbear')
        if mutation != 'skip-rm':
            fn_start = recipe.index('albox_mp_disable_dropbear_boot() {')
            fn_body = recipe[fn_start:].split('\n}', 1)[0] + '\n}'
            script = f'IMAGE_ROOTFS="{root}"\n{fn_body}\nalbox_mp_disable_dropbear_boot\n'
            res = subprocess.run(['/bin/sh', '-c', script], capture_output=True, text=True, timeout=5)
            assert res.returncode == 0, res.stderr
        remaining = list((root / 'etc').glob('rc*.d/*dropbear*'))
        assert not remaining, f'dropbear rc links still present: {remaining}'
        assert (root / 'usr/sbin/dropbear').exists() and (root / 'etc/init.d/dropbear').exists()
    if mutation is None:
        print('PASS MP dropbear-off: albox_mp_disable_dropbear_boot removes /etc/rc*.d/*dropbear* while keeping dropbear installed and bbappend unchanged')


def check_rootfs_tarball(tar_path):
    path = Path(tar_path)
    with tarfile.open(path, 'r:*') as tf:
        members = {m.name.lstrip('./'): m for m in tf.getmembers()}
        resolv = members.get('etc/resolv.conf')
        assert resolv is not None and resolv.issym() and resolv.linkname == '/run/resolv.conf', resolv
        assert 'etc/udhcpc.d/50default' in members
        fstab_m = members.get('etc/fstab')
        assert fstab_m is not None
        fstab_text = tf.extractfile(fstab_m).read().decode()
        assert any(line.split()[:3] == ['tmpfs', '/run', 'tmpfs'] for line in fstab_text.splitlines() if line.strip() and not line.strip().startswith('#'))
    print(f'PASS MP rootfs resolv.conf: {path.name} links /etc/resolv.conf -> /run/resolv.conf')


def assert_selector_ro(program, conf):
    text = conf.read_text() if hasattr(conf, 'read_text') else conf
    output = subprocess.run(['awk', program], input=text, capture_output=True, text=True, check=True).stdout
    assert ' ro ' in output and ' rw ' not in output


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--check-rootfs':
        check_rootfs_tarball(sys.argv[2])
    else:
        main()
