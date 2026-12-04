import fcntl
import os
import subprocess
from pathlib import Path

LOOP_CTL_GET_FREE = 0x4C82


def _default_mknod(path, kind, major, minor, mode='0660'):
    subprocess.run(
        ['mknod', '-m', mode, str(path), kind, str(major), str(minor)],
        check=True,
    )


def _default_ioctl_get_free(loop_ctrl):
    fd = os.open(str(loop_ctrl), os.O_RDWR)
    try:
        return int(fcntl.ioctl(fd, LOOP_CTL_GET_FREE))
    finally:
        os.close(fd)


def ensure_loop_device(
    dev_dir=Path('/dev'),
    sys_block=Path('/sys/class/block'),
    mknod_fn=None,
    ioctl_fn=None,
):
    """Ensure /dev/loop-control and the free /dev/loop<N> node exist."""
    mknod_fn = mknod_fn or _default_mknod
    ioctl_fn = ioctl_fn or _default_ioctl_get_free
    dev_dir = Path(dev_dir)
    sys_block = Path(sys_block)

    loop_ctrl = dev_dir / 'loop-control'
    if not loop_ctrl.exists():
        mknod_fn(loop_ctrl, 'c', 10, 237, '0660')

    for entry in sorted(sys_block.glob('loop[0-9]*')):
        if entry.name[4:].isdigit() and (entry / 'dev').is_file():
            major, minor = (entry / 'dev').read_text().strip().split(':')
            node = dev_dir / entry.name
            if not node.exists():
                mknod_fn(node, 'b', int(major), int(minor), '0660')

    idx = ioctl_fn(loop_ctrl)
    sys_dev = sys_block / f'loop{idx}' / 'dev'
    if sys_dev.is_file():
        major_s, minor_s = sys_dev.read_text().strip().split(':')
        major, minor = int(major_s), int(minor_s)
    else:
        major, minor = 7, idx

    free_node = dev_dir / f'loop{idx}'
    if not free_node.exists():
        mknod_fn(free_node, 'b', major, minor, '0660')
    return free_node
