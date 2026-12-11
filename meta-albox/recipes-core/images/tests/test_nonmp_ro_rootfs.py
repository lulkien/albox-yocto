#!/usr/bin/env python3
"""Static, behavioural, mutation, and rootfs-tarball tests for non-MP ro rootfs."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]


def read_text(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


def extract_shell_fn(bb_text: str, fn_name: str) -> str:
    pattern = re.compile(rf"^{re.escape(fn_name)}\(\)\s*\{{(.*?)^\}}", re.M | re.S)
    m = pattern.search(bb_text)
    assert m is not None, f"Missing shell function {fn_name}"
    return m.group(1)


def check_recipes_and_configs() -> None:
    headless = read_text("meta-albox/recipes-core/images/albox-image-headless.bb")
    assert "read-only-rootfs" in headless, "albox-image-headless.bb missing read-only-rootfs"
    assert 'ROOTFS_RO_UNNEEDED = ""' in headless, "albox-image-headless.bb missing ROOTFS_RO_UNNEEDED"
    assert "albox_nonmp_read_only_rootfs" in headless, "missing albox_nonmp_read_only_rootfs"
    assert "ROOTFS_POSTPROCESS_COMMAND:append" in headless
    graphics = read_text("meta-albox/recipes-core/images/albox-image-simple-graphics.bb")
    common = read_text("meta-albox/recipes-core/images/albox-image-common.inc")
    assert 'ALBOX_BOOT_PROFILE:solovox-z8pro = "dev"' in graphics
    assert 'IMAGE_FEATURES:remove:solovox-z8pro = "read-only-rootfs"' in graphics
    assert 'albox_overlay_rootfs()' in common

    albox_conf = read_text("meta-albox/conf/distro/albox.conf")
    assert 'CMDLINE_ROOTFS:append:rpi = " ro"' in albox_conf, "albox.conf missing rpi ro cmdline"

    extlinux = read_text("meta-solovox/recipes-kernel/linux/files/extlinux.conf")
    for line in extlinux.splitlines():
        if "APPEND root=" in line:
            assert " ro " in line and " rw " not in line, f"extlinux.conf not ro: {line}"

    extlinux_duo = read_text("meta-solovox/recipes-core/images/files/extlinux-duo.conf")
    for line in extlinux_duo.splitlines():
        if "APPEND root=" in line:
            assert " ro " in line and " rw " not in line, f"extlinux-duo.conf not ro: {line}"

    qemu_test = read_text("meta-solovox/tests/test_mp_boot_qemu.py")
    assert "::sysinit:/sbin/albox-root-mount-policy" in qemu_test, "test_mp_boot_qemu.py missing shared overlay policy"


def run_postprocess_sim(root: Path, machine: str = "", profile: str = "") -> subprocess.CompletedProcess[str]:
    headless = read_text("meta-albox/recipes-core/images/albox-image-headless.bb")
    fn_body = extract_shell_fn(headless, "albox_nonmp_read_only_rootfs")
    script = (
        "set -eu\n"
        "bbfatal() { echo \"BBFATAL: $*\" >&2; exit 1; }\n"
        f'MACHINE="{machine}"\nALBOX_BOOT_PROFILE="{profile}"\n'
        f'IMAGE_ROOTFS="{root}"\n'
        + fn_body
    )
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True)


def check_postprocess_and_mutations() -> None:
    # 1. Solovox duo/single fstab + dropbear + resolv.conf + rcS
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "etc/default").mkdir(parents=True)
        (root / "etc/inittab").write_text("::sysinit:/bin/mount -o remount,ro /\n::sysinit:/bin/mount -a\n")
        (root / "etc/fstab").write_text(
            "# comment\n"
            "PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\n"
            "proc /proc proc defaults 0 0\n"
            "tmpfs /run tmpfs mode=0755,nodev,nosuid,strictatime 0 0\n"
        )
        (root / "etc/default/dropbear").write_text(
            'DROPBEAR_EXTRA_ARGS="-B"\nDROPBEAR_RSAKEY_DIR=/var/lib/dropbear\n'
        )
        (root / "etc/default/rcS").write_text("ROOTFS_READ_ONLY=no\n")

        res = run_postprocess_sim(root)
        assert res.returncode == 0, f"postprocess failed: {res.stderr}"

        fstab = (root / "etc/fstab").read_text()
        root_lines = [l for l in fstab.splitlines() if not l.startswith("#") and len(l.split()) >= 6 and l.split()[1] == "/"]
        assert len(root_lines) == 1
        fields = root_lines[0].split()
        assert "ro" in fields[3].split(","), f"ro missing from {fields[3]}"
        assert fields[5] == "0", f"fs_passno not 0: {fields[5]}"
        assert any(len(l.split()) >= 2 and l.split()[1] == "/tmp" for l in fstab.splitlines()), "missing /tmp"

        assert (root / "etc/resolv.conf").is_symlink()
        assert os.readlink(root / "etc/resolv.conf") == "/run/resolv.conf"

        db = (root / "etc/default/dropbear").read_text()
        assert "DROPBEAR_RSAKEY_DIR=/run/dropbear" in db
        assert 'DROPBEAR_EXTRA_ARGS="-B"' in db
        assert "ROOTFS_READ_ONLY=yes" in (root / "etc/default/rcS").read_text()

        # Solovox dev graphics delegates root policy to the shared overlay boot.
        (root / "etc/inittab").write_text("::sysinit:/bin/mount -o remount,ro /\n::sysinit:/bin/mount -a\n")
        (root / "etc/fstab").write_text("PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\n")
        (root / "etc/default/dropbear").write_text('DROPBEAR_EXTRA_ARGS="-B"\nDROPBEAR_RSAKEY_DIR=/etc/dropbear\n')
        direct_root_fstab = (root / "etc/fstab").read_text()
        direct_root_inittab = (root / "etc/inittab").read_text()
        result = run_postprocess_sim(root, "solovox-z8pro", "dev")
        assert result.returncode == 0
        assert (root / "etc/fstab").read_text() == direct_root_fstab
        assert (root / "etc/inittab").read_text() == direct_root_inittab
        assert "DROPBEAR_RSAKEY_DIR=/run/dropbear" not in (root / "etc/default/dropbear").read_text()

        # Mutation: missing remount,ro in inittab must fail
        (root / "etc/inittab").write_text("::sysinit:/bin/mount -o remount,rw /\n")
        bad = run_postprocess_sim(root)
        assert bad.returncode != 0, "mutation: remount,rw inittab should fail"

        # Mutation: missing / in fstab must fail
        (root / "etc/inittab").write_text("::sysinit:/bin/mount -o remount,ro /\n")
        (root / "etc/fstab").write_text("proc /proc proc defaults 0 0\n")
        bad2 = run_postprocess_sim(root)
        assert bad2.returncode != 0, "mutation: missing / in fstab should fail"

        # Mutation: duplicate / in fstab must fail (root_seen != 1)
        (root / "etc/fstab").write_text(
            "PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\n"
            "PARTUUID=abcd1234-03 / ext4 noatime,errors=remount-ro 0 1\n"
        )
        bad3 = run_postprocess_sim(root)
        assert bad3.returncode != 0, "mutation: duplicate / in fstab should fail"

        # Mutation: /ro/ substring match instead of /(^|,)ro(,|$)/ would miss errors=remount-ro
        headless = read_text("meta-albox/recipes-core/images/albox-image-headless.bb")
        fn_body = extract_shell_fn(headless, "albox_nonmp_read_only_rootfs")
        mutated_fn = fn_body.replace("$4 !~ /(^|,)ro(,|$)/", "$4 !~ /ro/")
        assert mutated_fn != fn_body
        (root / "etc/fstab").write_text("PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\n")
        mut_res = subprocess.run(
            ["sh", "-c", f'set -eu\nbbfatal() {{ exit 1; }}\nIMAGE_ROOTFS="{root}"\n' + mutated_fn],
            capture_output=True, text=True,
        )
        assert mut_res.returncode == 0
        mut_fields = [l.split() for l in (root / "etc/fstab").read_text().splitlines() if " / " in l][0]
        assert "ro" not in mut_fields[3].split(","), "mutation: /ro/ should have failed to add ro"

    # 2. Solovox single (LABEL=rootfs) and duo-B (albox-duo-finalize.sh slot-B sed)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "etc/default").mkdir(parents=True)
        (root / "etc/inittab").write_text("::sysinit:/bin/mount -o remount,ro /\n")
        (root / "etc/fstab").write_text("LABEL=rootfs / ext4 noatime,errors=remount-ro 0 1\n")
        assert run_postprocess_sim(root).returncode == 0
        single_fstab = (root / "etc/fstab").read_text()
        assert "ro,noatime,errors=remount-ro 0 0" in single_fstab
        slot_b = subprocess.run(
            ["sed", "1s|^[^ ]* |PARTUUID=abcd1234-03 |"],
            input=single_fstab, capture_output=True, text=True, check=True,
        ).stdout
        assert slot_b.startswith("PARTUUID=abcd1234-03 / ext4 ro,noatime,errors=remount-ro 0 0")

    # 3. RPi (/dev/root / auto defaults 1 1 -> ro 1 0)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "etc/default").mkdir(parents=True)
        (root / "etc/inittab").write_text("::sysinit:/bin/mount -o remount,ro /\n")
        (root / "etc/fstab").write_text("/dev/root / auto defaults 1 1\n")
        assert run_postprocess_sim(root).returncode == 0
        rpi_lines = [l for l in (root / "etc/fstab").read_text().splitlines() if l.startswith("/dev/root ")]
        assert len(rpi_lines) == 1 and rpi_lines[0] == "/dev/root / auto ro 1 0"


def check_runtime_probes() -> None:
    # Probe 1: resolv.conf symlink target in writable /run works when /etc is 0555
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        etc = base / "etc"
        run = base / "run"
        etc.mkdir()
        run.mkdir()
        os.symlink(str(run / "resolv.conf"), etc / "resolv.conf")
        os.chmod(etc, 0o555)
        try:
            (etc / "resolv.conf").write_text("nameserver 1.1.1.1\n")
            assert (run / "resolv.conf").read_text() == "nameserver 1.1.1.1\n"
        finally:
            os.chmod(etc, 0o755)

    # Probe 2: dropbear key dir in writable /run/dropbear succeeds when /var/lib and /etc are 0555
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        etc = base / "etc"
        var_lib = base / "var/lib"
        run_db = base / "run/dropbear"
        etc.mkdir()
        var_lib.mkdir(parents=True)
        os.chmod(etc, 0o555)
        os.chmod(var_lib, 0o555)
        try:
            run_db.mkdir(parents=True, exist_ok=True)
            (run_db / "dropbear_rsa_host_key").write_text("ephemeral-key\n")
            assert (run_db / "dropbear_rsa_host_key").is_file()
        finally:
            os.chmod(etc, 0o755)
            os.chmod(var_lib, 0o755)


def check_rootfs_tarball(tar_path: Path) -> list[str]:
    failures: list[str] = []
    with tarfile.open(tar_path, "r:*") as tf:
        members = {m.name.lstrip("./"): m for m in tf.getmembers()}

        def read_member(name: str) -> str | None:
            m = members.get(name)
            if m is None or not m.isfile():
                return None
            f = tf.extractfile(m)
            return f.read().decode("utf-8", errors="replace") if f else None

        extlinux = read_member("boot/extlinux/extlinux.conf")
        if extlinux is None:
            failures.append("missing boot/extlinux/extlinux.conf")
        else:
            for line in extlinux.splitlines():
                if "APPEND root=" in line and (" ro " not in line or " rw " in line):
                    failures.append(f"extlinux.conf has rw or lacks ro: {line.strip()}")

        inittab = read_member("etc/inittab")
        if inittab is None or "::sysinit:/bin/mount -o remount,ro /" not in inittab:
            failures.append("etc/inittab missing ::sysinit:/bin/mount -o remount,ro /")

        fstab = read_member("etc/fstab")
        if fstab is None:
            failures.append("missing etc/fstab")
        else:
            root_ok = False
            tmp_ok = False
            run_ok = False
            for line in fstab.splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                cols = line.split()
                if len(cols) >= 6 and cols[1] == "/":
                    if "ro" in cols[3].split(",") and cols[5] == "0":
                        root_ok = True
                    else:
                        failures.append(f"etc/fstab / not ro with passno 0: {line}")
                if len(cols) >= 2 and cols[1] == "/tmp":
                    tmp_ok = True
                if len(cols) >= 2 and cols[1] == "/run":
                    run_ok = True
            if not root_ok:
                failures.append("etc/fstab missing valid ro / entry")
            if not tmp_ok:
                failures.append("etc/fstab missing /tmp tmpfs entry")
            if not run_ok:
                failures.append("etc/fstab missing /run tmpfs entry")

        resolv = members.get("etc/resolv.conf")
        if resolv is None or not resolv.issym() or resolv.linkname != "/run/resolv.conf":
            failures.append("etc/resolv.conf is not a symlink to /run/resolv.conf")

        dropbear = read_member("etc/default/dropbear")
        if dropbear is None or "DROPBEAR_RSAKEY_DIR=/run/dropbear" not in dropbear:
            failures.append("etc/default/dropbear missing DROPBEAR_RSAKEY_DIR=/run/dropbear")

        if "sbin/albox-root-mount-policy" in members:
            failures.append("non-MP image must not contain sbin/albox-root-mount-policy")

    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-rootfs", type=Path, help="Verify a built non-MP rootfs tarball")
    args = parser.parse_args()

    if args.check_rootfs is not None:
        failures = check_rootfs_tarball(args.check_rootfs)
        if failures:
            for f in failures:
                print(f"FAIL: {f}", file=sys.stderr)
            return 1
        print(
            "PASS non-MP rootfs tarball: ro cmdline/fstab/inittab, tmpfs /tmp+/run, "
            "resolv.conf symlink, dropbear /run/dropbear, no policy lock"
        )
        return 0

    check_recipes_and_configs()
    check_postprocess_and_mutations()
    check_runtime_probes()
    print("PASS non-MP ro-rootfs: recipes, cmdline, fstab, inittab, resolv.conf, dropbear and mutation checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
