#!/usr/bin/env python3
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPT = REPO_ROOT / "meta-albox/recipes-core/busybox/files/mdev-input-udev-db.sh"
GRAPHICS_BB = REPO_ROOT / "meta-albox/recipes-core/images/albox-image-simple-graphics.bb"
GRAPHICS_MP_BB = REPO_ROOT / "meta-albox/recipes-core/images/albox-image-simple-graphics-mp.bb"
GRAPHICS_COMMON = REPO_ROOT / "meta-albox/recipes-core/images/albox-image-simple-graphics-common.inc"


def find_busybox_runner():
    busybox = shutil.which("busybox")
    if not busybox:
        raise RuntimeError("busybox binary not found in PATH")
    return [busybox, "sh"]


def make_sysfs_event(sys_dir: Path, evname: str, dev: str, caps: dict, props: str = "0"):
    ev_dir = sys_dir / evname
    cap_dir = ev_dir / "device" / "capabilities"
    cap_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "dev").write_text(dev + "\n")
    (ev_dir / "device" / "properties").write_text(props + "\n")
    for name in ("ev", "key", "rel", "abs", "sw"):
        (cap_dir / name).write_text(caps.get(name, "0") + "\n")


def run_hook(runner, sys_dir: Path, udev_dir: Path, env_extra: dict):
    env = {
        "PATH": os.environ.get("PATH", "/bin:/usr/bin"),
        "ALBOX_SYS_CLASS_INPUT": str(sys_dir),
        "ALBOX_UDEV_DATA_DIR": str(udev_dir),
        "ALBOX_INPUT_WORD_BITS": "64",
    }
    env.update(env_extra)
    return subprocess.run(
        runner + [str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def main():
    runner = find_busybox_runner()

    with tempfile.TemporaryDirectory(prefix="test-mdev-input-") as tmp:
        tmp_path = Path(tmp)
        sys_dir = tmp_path / "sys_class_input"
        udev_dir = tmp_path / "run_udev_data"
        sys_dir.mkdir()
        udev_dir.mkdir()

        # 1. Coldplug full USB keyboard (ACTION=add, MAJOR/MINOR unset -> reads sysfs/dev)
        make_sysfs_event(
            sys_dir,
            "event0",
            "13:64",
            {"ev": "120013", "key": "1000000000007 ff9f207ac14057ff febeffdfffefffff fffffffffffffffe"},
        )
        res = run_hook(runner, sys_dir, udev_dir, {"MDEV": "input/event0", "ACTION": "add"})
        assert res.returncode == 0, res.stderr
        db0 = (udev_dir / "c13:64").read_text().splitlines()
        assert "I:1000" in db0
        assert "E:ID_INPUT=1" in db0
        assert "E:ID_INPUT_KEY=1" in db0
        assert "E:ID_INPUT_KEYBOARD=1" in db0

        # 2. Coldplug IR remote / D-pad-only device (KEY_UP/DOWN/LEFT/RIGHT/ENTER/KEY_OK)
        # Bit 28 (KEY_ENTER), 103 (KEY_UP), 105 (KEY_LEFT), 106 (KEY_RIGHT), 108 (KEY_DOWN), 352 (KEY_OK=0x160)
        # 64-bit words: word 5 (bits 320..383): bit 352 = bit 32 -> 0x100000000
        # word 1 (bits 64..127): bits 103(39),105(41),106(42),108(44) -> 0x168000000000
        # word 0 (bits 0..63): bit 28 -> 0x10000000
        make_sysfs_event(
            sys_dir,
            "event1",
            "13:65",
            {"ev": "3", "key": "100000000 0 0 0 168000000000 10000000"},
        )
        res = run_hook(runner, sys_dir, udev_dir, {"MDEV": "input/event1", "ACTION": ""})
        assert res.returncode == 0, res.stderr
        db1 = (udev_dir / "c13:65").read_text().splitlines()
        assert "I:1000" in db1
        assert "E:ID_INPUT=1" in db1
        assert "E:ID_INPUT_KEY=1" in db1
        assert "E:ID_INPUT_KEYBOARD=1" not in db1

        # 3. Hotplug USB mouse (ACTION=add and ACTION=change, MAJOR=13, MINOR=68)
        make_sysfs_event(
            sys_dir,
            "event4",
            "13:68",
            {"ev": "7", "key": "70000 0 0 0 0", "rel": "103"},
        )
        for act in ("add", "change"):
            res = run_hook(
                runner,
                sys_dir,
                udev_dir,
                {"MDEV": "input/event4", "ACTION": act, "MAJOR": "13", "MINOR": "68"},
            )
            assert res.returncode == 0, res.stderr
            db4 = (udev_dir / "c13:68").read_text().splitlines()
            assert "E:ID_INPUT=1" in db4
            assert "E:ID_INPUT_MOUSE=1" in db4

        # 4a. Touchscreen (EV_ABS + BTN_TOUCH=330 -> word 5 bit 10 = 0x400)
        make_sysfs_event(
            sys_dir,
            "event2",
            "13:66",
            {"ev": "b", "key": "400 0 0 0 0 0", "abs": "3"},
        )
        res = run_hook(runner, sys_dir, udev_dir, {"MDEV": "input/event2", "ACTION": "add"})
        assert res.returncode == 0, res.stderr
        db2 = (udev_dir / "c13:66").read_text().splitlines()
        assert "E:ID_INPUT=1" in db2
        assert "E:ID_INPUT_TOUCHSCREEN=1" in db2

        # 4b. Accelerometer (INPUT_PROP_ACCELEROMETER=bit 6 -> 0x40)
        make_sysfs_event(
            sys_dir,
            "event3",
            "13:67",
            {"ev": "9", "abs": "7"},
            props="40",
        )
        res = run_hook(runner, sys_dir, udev_dir, {"MDEV": "input/event3", "ACTION": "add"})
        assert res.returncode == 0, res.stderr
        db3 = (udev_dir / "c13:67").read_text().splitlines()
        assert "E:ID_INPUT=1" in db3
        assert "E:ID_INPUT_ACCELEROMETER=1" in db3
        assert "E:ID_INPUT_MOUSE=1" not in db3
        assert "E:ID_INPUT_TOUCHSCREEN=1" not in db3

        # 5. Hotplug remove (ACTION=remove, MAJOR=13, MINOR=68 -> deletes c13:68)
        assert (udev_dir / "c13:68").exists()
        res = run_hook(
            runner,
            sys_dir,
            udev_dir,
            {"MDEV": "input/event4", "ACTION": "remove", "MAJOR": "13", "MINOR": "68"},
        )
        assert res.returncode == 0, res.stderr
        assert not (udev_dir / "c13:68").exists()

        # 6. Missing sysfs / non-event MDEV / unwritable /run -> exits 0, no .tmp.* files
        res = run_hook(runner, sys_dir, udev_dir, {"MDEV": "input/event99", "ACTION": "add"})
        assert res.returncode == 0
        res = run_hook(runner, sys_dir, udev_dir, {"MDEV": "input/mice", "ACTION": "add"})
        assert res.returncode == 0

        ro_dir = tmp_path / "ro_udev_data"
        ro_dir.mkdir()
        ro_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            res = run_hook(runner, sys_dir, ro_dir, {"MDEV": "input/event0", "ACTION": "add"})
            assert res.returncode == 0
        finally:
            ro_dir.chmod(stat.S_IRWXU)

        tmp_leftovers = [p.name for p in udev_dir.iterdir() if ".tmp." in p.name]
        assert not tmp_leftovers, f"leftover tmp files: {tmp_leftovers}"

    # 7. Static common-once check
    gfx_text = GRAPHICS_BB.read_text()
    gfx_mp_text = GRAPHICS_MP_BB.read_text()
    common_text = GRAPHICS_COMMON.read_text()
    assert "albox-image-simple-graphics-common.inc" in gfx_text
    assert "albox-image-simple-graphics-common.inc" in gfx_mp_text
    for pkg in ("libinput", "libxkbcommon", "xkeyboard-config"):
        assert pkg in common_text, f"{pkg} missing from common inc"
        assert pkg not in gfx_text, f"{pkg} duplicated in albox-image-simple-graphics.bb"
        assert pkg not in gfx_mp_text, f"{pkg} duplicated in albox-image-simple-graphics-mp.bb"

    script_text = SCRIPT.read_text()
    assert not re.search(r"\binstall\s", script_text), "mdev-input-udev-db.sh must not use install"

    print("PASS mdev-input-udev-db: all cases passed")


if __name__ == "__main__":
    main()
