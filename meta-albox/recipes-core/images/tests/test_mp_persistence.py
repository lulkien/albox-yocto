#!/usr/bin/env python3
"""MP boot-policy and image wiring checks without a BitBake image build."""
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[4]
RECIPE = ROOT / 'meta-albox/recipes-core/images/albox-image-graphics-mp.bb'
POLICY = ROOT / 'meta-albox/recipes-core/images/files/albox-root-mount-policy'
INIT = ROOT / 'meta-albox/recipes-core/images/files/albox-mp-init'
DISCOVER = ROOT / 'meta-solovox/recipes-core/images/files/mp-initramfs/discover-root'
APPEND = ROOT / 'meta-solovox/recipes-core/images/albox-image-%.bbappend'
SINGLE_CONF = ROOT / 'meta-solovox/recipes-kernel/linux/files/extlinux.conf'
DUO_CONF = ROOT / 'meta-solovox/recipes-core/images/files/extlinux-duo.conf'
GROW = ROOT / 'meta-solovox/recipes-core/grow-data/files/grow-data'
INITTAB = ROOT / 'poky/meta/recipes-core/busybox/files/inittab'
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


def check_fallback(case, reason, mutation=None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        for name in ('lower/proc', 'lower/sys', 'lower/dev', 'data', 'merged', 'bin'):
            (path / name).mkdir(parents=True)
        marker = path / 'lower/etc-marker'
        marker.write_text('immutable\n')
        fakebin = path / 'bin'
        (fakebin / 'mount').write_text(f'#!/bin/sh\necho "$*" >> {path}/mount-log\nexit 0\n')
        (fakebin / 'umount').write_text(f'#!/bin/sh\necho "$*" >> {path}/umount-log\n')
        (fakebin / 'mdev').write_text('#!/bin/sh\nexit 0\n')
        (fakebin / 'blkid').write_text(f'#!/bin/sh\necho {"vfat" if case == "unformatted" else "ext4"}\n')
        (fakebin / 'switch_root').write_text(f'#!/bin/sh\necho "$*" >> {path}/switch-log\n')
        (fakebin / 'dd').write_text(f'#!/bin/sh\n{"exit 1" if case == "full" else "exec /usr/bin/dd \"$@\""}\n')
        for entry in fakebin.iterdir():
            entry.chmod(0o755)
        source = INIT.read_text()
        if mutation:
            before, after = mutation
            assert before in source
            source = source.replace(before, after, 1)
        source = source.replace('PATH=/sbin:/bin:/usr/sbin:/usr/bin', f'PATH={fakebin}:/usr/bin:/bin')
        source = source.replace('. /sbin/discover-root', ':')
        source = source.replace('if ! discover_root; then halt_boot "root selector invalid"; fi',
                                f'ROOT_DEV=/dev/fake-root; SLOT=single; DATA_DEV={"/dev/fake-data" if case in ("unformatted", "full") else ""}; DATA_REASON="{reason}"')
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


def mutation_killed(label, check):
    try:
        check()
    except (AssertionError, subprocess.CalledProcessError):
        print(f'PASS mutation killed: {label}')
    else:
        raise AssertionError(f'mutation survived: {label}')


def main():
    recipe = RECIPE.read_text()
    init = INIT.read_text()
    adapter = DISCOVER.read_text()
    append = APPEND.read_text()
    inittab = INITTAB.read_text()
    fstab = FSTAB.read_text()
    assert 'read-only-rootfs' in recipe and 'overlayfs-etc' not in recipe
    assert '::sysinit:/bin/mount -o remount,ro /' in recipe
    assert '::sysinit:/bin/mount -a' in recipe
    assert '::sysinit:/bin/mount -o remount,rw /' in inittab
    assert '::sysinit:/bin/mount -a' in inittab and '::sysinit:/etc/init.d/rcS' in inittab
    assert 'noauto,ro' in recipe and 'defaults,noauto,nodev,nosuid' in recipe
    assert 'LABEL=rootfs / ext4' in fstab and 'LABEL=data /mnt/data ext4' in fstab
    assert 'S06grow-data' in append and 'rm ${IMAGE_ROOTFS}/etc/rcS.d/S06grow-data' in append
    assert 'exec switch_root /merged /sbin/init' in init
    assert 'exec switch_root /oldroot /sbin/init' in init
    assert 'ro,noload' in init and 'rw,nodev,nosuid' in init
    assert 'root=PARTUUID=' in adapter and all(x in adapter for x in ('abcd1234-01', 'abcd1234-02', 'abcd1234-03'))
    assert 'INITRD /boot/albox-mp-initramfs.cpio.gz' in append
    awk = re.search(r"\n\tawk '(.*?)' \"\$conf\" > \"\$conf.mp\"", append, re.S)
    assert awk, 'MP selector rewrite missing'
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
    for slot in ('single', 'A', 'B'):
        for case in ('healthy', 'missing', 'duplicate', 'unformatted'):
            check_discovery(slot, case)
    print('PASS MP discovery: single/duo root PARTUUID and same-disk data guards')

    mutation_killed('missing-data fallback', lambda: check_fallback(
        'missing', 'missing LABEL=data', ('[ -n "$DATA_DEV" ] || plain_boot "$DATA_REASON"', ':')))
    mutation_killed('full-data synced probe', lambda: check_fallback(
        'full', 'unwritable or full',
        ('dd if=/dev/zero of=/data/.albox-write-probe bs=4096 count=1 conv=fsync >/dev/null 2>&1 || plain_boot "data is unwritable or full"', ':')))
    mutation_killed('duplicate-label guard', lambda: check_discovery(
        'A', 'duplicate', ('[ "$data_count" -gt 1 ]', '[ "$data_count" -gt 99 ]')))
    mutation_killed('unformatted guard', lambda: check_discovery(
        'single', 'unformatted', ('[ "$data_count" -eq 0 ] && [ -n "$expected_device" ]',
                                   '[ "$data_count" -eq 99 ] && [ -n "$expected_device" ]')))
    mutated_awk = awk.group(1).replace('gsub(/ rw /, " ro ")', 'gsub(/ rw /, " rw ")')
    assert mutated_awk != awk.group(1)
    mutation_killed('selector ro', lambda: assert_selector_ro(mutated_awk, SINGLE_CONF))


def assert_selector_ro(program, conf):
    output = subprocess.run(['awk', program], input=conf.read_text(), capture_output=True, text=True, check=True).stdout
    assert ' ro ' in output and ' rw ' not in output


if __name__ == '__main__':
    main()
