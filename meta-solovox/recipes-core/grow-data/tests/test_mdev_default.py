#!/usr/bin/env python3
"""Proof that the Solovox mdev default keeps the duo slots out of /run/media."""

import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[4]
MDEV_DEFAULT = ROOT / "meta-solovox/recipes-core/grow-data/files/mdev.default"
MDEV_MOUNT = ROOT / "meta-albox/recipes-core/busybox/files/mdev-mount.sh"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T605-mdev-default")

STUBS = {
    "blkid": """#!/bin/sh
printf 'blkid %s\\n' "$*" >> "$T605_BLKID_TRACE"
printf '/dev/%s: LABEL="%s" TYPE="ext4"\\n' "${1##*/}" "$T605_LABEL"
""",
    "mount": """#!/bin/sh
printf 'mount %s\\n' "$*" >> "$T605_TRACE"
case "$1" in
  -t) exit 0 ;;
  *) exit 1 ;;
esac
""",
}


def run_case(name, label, mdev, action, install_default=True):
    case = SCRATCH / name
    shutil.rmtree(case, ignore_errors=True)
    (case / "bin").mkdir(parents=True)
    (case / "proc/self").mkdir(parents=True)
    (case / "proc/mounts").write_text("")
    (case / "proc/self/mountinfo").write_text("")
    if install_default:
        (case / "etc/default").mkdir(parents=True)
        (case / "etc/default/mdev").write_text(MDEV_DEFAULT.read_text())
    for stub_name, body in STUBS.items():
        stub = case / "bin" / stub_name
        stub.write_text(body)
        stub.chmod(0o755)

    replacements = {
        "/etc/default/mdev": str(case / "etc/default/mdev"),
        "MDEV_AUTOMOUNT_ROOT=/run/media": "MDEV_AUTOMOUNT_ROOT=" + str(case / "run/media"),
        "/proc/mounts": str(case / "proc/mounts"),
        "/proc/self/mountinfo": str(case / "proc/self/mountinfo"),
        "/dev/nomount.${DEVBASE}": str(case / "nomount") + ".${DEVBASE}",
    }
    script = MDEV_MOUNT.read_text()
    for original, replacement in replacements.items():
        assert original in script, original
        script = script.replace(original, replacement)
    runner = case / "mdev-mount.sh"
    runner.write_text(script)

    env = dict(os.environ)
    env.update({
        "PATH": str(case / "bin") + os.pathsep + env.get("PATH", ""),
        "MDEV": mdev,
        "ACTION": action,
        "T605_LABEL": label,
        "T605_TRACE": str(case / "mount.trace"),
        "T605_BLKID_TRACE": str(case / "blkid.trace"),
    })
    result = subprocess.run(["/bin/sh", str(runner)], env=env, text=True,
                            capture_output=True, timeout=20)
    trace = case / "mount.trace"
    blkid_trace = case / "blkid.trace"
    return (case, result,
            trace.read_text().splitlines() if trace.exists() else [],
            blkid_trace.read_text().splitlines() if blkid_trace.exists() else [])


def check_excluded(label, mdev, actions):
    for action in actions:
        case, result, mounts, blkid_calls = run_case(
            "%s-%s" % (label, action or "reread"), label, mdev, action)
        assert result.returncode == 0, (label, action, result.stdout, result.stderr)
        assert len(blkid_calls) == 1, (label, action, blkid_calls)
        assert mounts == [], (label, action, mounts)
        assert not (case / "run/media" / mdev).exists(), (label, action)
    print("PASS %s: no automount of /dev/%s (%s)" %
          (label, mdev, ", ".join(action or "ACTION=''" for action in actions)))


def check_allowed(name, label, mdev, install_default=True):
    case, result, mounts, blkid_calls = run_case(name, label, mdev, "add", install_default)
    assert result.returncode == 0, (name, result.stdout, result.stderr)
    automount = str(case / "run/media" / mdev)
    assert mounts == ["mount /dev/%s" % mdev,
                      "mount -t auto /dev/%s %s" % (mdev, automount)], (name, mounts)
    assert (case / "run/media" / mdev).is_dir(), name
    assert len(blkid_calls) == (1 if install_default else 0), (name, blkid_calls)
    print("PASS %s: LABEL=%s automounts at /run/media/%s" % (name, label, mdev))


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    check_excluded("rootfs-A", "mmcblk2p2", ("add", ""))
    check_excluded("rootfs-B", "mmcblk2p3", ("add", ""))
    check_excluded("data", "mmcblk2p4", ("add",))
    check_allowed("boot", "boot", "mmcblk2p1")
    check_allowed("usb-stick", "usb-stick", "sda1")
    check_allowed("non-solovox", "rootfs-B", "mmcblk2p3", install_default=False)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print("FAIL: %s" % error, file=sys.stderr)
        sys.exit(1)
