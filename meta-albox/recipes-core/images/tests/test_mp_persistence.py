#!/usr/bin/env python3
"""Run generated MP preinit against scratch directories with stubbed mounts."""

import os
import pathlib
import re
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[4]
TEMPLATE = ROOT / "meta-albox/recipes-core/images/files/overlayfs-etc-preinit.sh.in"
RECIPE = ROOT / "meta-albox/recipes-core/images/albox-image-graphics-mp.bb"
FSTAB = ROOT / "meta-solovox/recipes-core/base-files/files/fstab"
WKS = ROOT / "meta-solovox/wic/solovox-z8pro-single.wks.in"
SCRATCH = pathlib.Path("/tmp/agentboard/scratch/T556")


def render():
    source = TEMPLATE.read_text().replace("{{", "{").replace("}}", "}")
    return source.replace("{OVERLAYFS_ETC_FSTYPE}", "ext4").replace("{SBIN_INIT_NAME}", "/sbin/init.orig")


def seed_case(name, lower="g1", applied="g1", journal=None, missing_p2=False, empty_p2_label=False, bad_lower=False, bad_applied=False, missing_lower=False, missing_pair=False, ambiguous_initial=False, prior_backups=(), seed_users=True, mutation=None):
    case = SCRATCH / name
    shutil.rmtree(case, ignore_errors=True)
    root = case / "root"
    data = case / "data"
    state = data / "overlay/etc"
    for d in (root / "etc", root / "dev", root / "proc", root / "sys", root / "mnt/data", root / "home", root / "root", data, state):
        d.mkdir(parents=True, exist_ok=True)
    if not missing_lower:
        (root / "etc/albox-mp-generation").write_text(("bad/token" if bad_lower else lower) + "\n")
    (root / "etc/lower-marker").write_text("new-lower\n")
    (root / "home/profile").write_text("factory-home\n")
    (root / "root/profile").write_text("factory-root\n")
    (root / "dev/console").touch()
    (root / "proc/mounts").write_text("root / ext4 ro 0 0\n")
    (data / "marker").write_text("persistent-data\n")
    if seed_users:
        (data / "home").mkdir(exist_ok=True)
        (data / "home/profile").write_text("home-persistent\n")
        (data / "root").mkdir(exist_ok=True)
        (data / "root/profile").write_text("root-persistent\n")
    if applied is not None:
        (state / "applied-generation").write_text(("bad/token" if bad_applied else applied) + "\n")
        if not missing_pair:
            (state / "upper").mkdir(exist_ok=True)
            (state / "work").mkdir(exist_ok=True)
            (state / "upper/settings").write_text("old-settings\n")
    if ambiguous_initial:
        (state / "upper").mkdir(exist_ok=True)
        (state / "upper/settings").write_text("unexpected\n")
    if journal:
        old, new, phase = journal
        if phase == "bad-backup":
            backup = SCRATCH / f"{name}-outside-backup"
            shutil.rmtree(backup, ignore_errors=True)
        else:
            backup = state / "backup-0"
        backup.mkdir()
        (state / "transition").write_text(f"{old}\n{new}\n{backup}\n")
        if phase == "upper-moved":
            shutil.rmtree(state / "upper")
            (backup / "upper").mkdir()
            (backup / "upper/settings").write_text("old-settings\n")
        elif phase in ("both-moved", "stamp-written"):
            shutil.rmtree(state / "upper")
            shutil.rmtree(state / "work")
            for entry in ("upper", "work"):
                (backup / entry).mkdir()
            (backup / "upper/settings").write_text("old-settings\n")
            if phase == "stamp-written":
                (state / "upper").mkdir()
                (state / "work").mkdir()
                (state / "applied-generation").write_text(new + "\n")
        elif phase == "bad-backup":
            (backup / "upper").mkdir()
            (backup / "work").mkdir()
    for suffix, marker in prior_backups:
        backup = state / f"backup-{suffix}"
        (backup / "upper").mkdir(parents=True, exist_ok=True)
        (backup / "work").mkdir(exist_ok=True)
        (backup / "upper/marker").write_text(marker + "\n")
    fakebin = case / "bin"
    fakebin.mkdir()
    (fakebin / "mount").write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = --bind ]; then case \"$3\" in */home) [ \"${T557_FAIL_HOME_BIND:-0}\" = 0 ];; */root) [ \"${T557_FAIL_ROOT_BIND:-0}\" = 0 ];; esac; exit $?; fi\n"
        "case \"$*\" in\n"
        "  *'-t overlay'*) [ \"${T557_FAIL_OVERLAY:-0}\" = 0 ];;\n"
        "  *'-t ext4'*) [ \"${T557_FAIL_DATA_MOUNT:-0}\" = 0 ];;\n"
        "  *) exit 0;;\n"
        "esac\n"
    )
    (fakebin / "blkid").write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = -L ]; then [ \"${T557_MISSING_P2:-0}\" = 0 ] || exit 1; [ \"${T557_EMPTY_P2_LABEL:-0}\" = 0 ] || exit 0; echo /dev/fake-data; "
        "else [ \"${T557_MISSING_P2:-0}\" = 0 ] || exit 0; echo '/dev/fake-data: LABEL=\"data\"'; [ \"${T556_DUPLICATE_DATA_LABEL:-0}\" = 0 ] || echo '/dev/fake-data2: LABEL=\"data\"'; fi\n"
    )
    (fakebin / "mdev").write_text("#!/bin/sh\nexit 0\n")
    (fakebin / "mkdir").write_text(
        "#!/bin/sh\n"
        "case \"${T557_FAIL_MKDIR:-}\" in\n"
        " state) case \"$*\" in *overlay/etc*) exit 1;; esac;;\n"
        " pair) has_upper=0; has_work=0; for arg in \"$@\"; do case \"${arg##*/}\" in upper) has_upper=1;; work) has_work=1;; esac; done; [ \"$has_upper:$has_work\" != 1:1 ] || exit 1;;\n"
        " backup) case \"${1##*/}\" in backup-*) exit 1;; esac;;\n"
        " home) case \"$*\" in *'/home') exit 1;; esac;;\n"
        " root) case \"$*\" in *'/root') exit 1;; esac;;\n"
        "esac\nexec /bin/mkdir \"$@\"\n"
    )
    (fakebin / "cp").write_text(
        "#!/bin/sh\n"
        "case \"${T557_FAIL_CP:-}\" in home) case \"$3\" in */data/home/) exit 1;; esac;; root) case \"$3\" in */data/root/) exit 1;; esac;; esac\n"
        "exec /bin/cp \"$@\"\n"
    )
    (fakebin / "cat").write_text(
        "#!/bin/sh\n"
        "if [ \"${T557_FAIL_CAT:-}\" = applied ] && echo \"$*\" | grep -q applied-generation; then exit 1; fi\n"
        "exec /bin/cat \"$@\"\n"
    )
    (fakebin / "mv").write_text(
        "#!/bin/sh\n"
        "case \"${T557_FAIL_MV:-}\" in\n"
        " upper) case \"$2\" in */backup-*/upper) exit 1;; esac;;\n"
        " work) case \"$2\" in */backup-*/work) exit 1;; esac;;\n"
        " stamp) case \"$*\" in *applied-generation*) exit 1;; esac;;\n"
        " journal) case \"$*\" in *transition.tmp*) exit 1;; esac;;\n"
        "esac\nexec /bin/mv \"$@\"\n"
    )
    (fakebin / "rm").write_text(
        "#!/bin/sh\n"
        "if [ \"${T557_FAIL_RM:-}\" = prune ] && echo \"$*\" | grep -q 'backup-0'; then exit 1; fi\n"
        "if [ \"${T557_FAIL_RM:-}\" = journal ] && echo \"$*\" | grep -q '/transition'; then exit 1; fi\n"
        "exec /bin/rm \"$@\"\n"
    )
    for executable in fakebin.iterdir():
        executable.chmod(0o755)
    script = render()
    if mutation:
        original, replacement = mutation
        if original not in script:
            raise AssertionError(f"mutation source not found: {original}")
        script = script.replace(original, replacement, 1)
    pathmap = {
        "/mnt/data": data,
        "/etc": root / "etc",
        "/home": root / "home",
        "/root": root / "root",
        "/dev": root / "dev",
        "/proc": root / "proc",
        "/sys": root / "sys",
    }
    pattern = re.compile(r"(?<![A-Za-z0-9_])(?:/mnt/data|/etc|/home|/root|/dev|/proc|/sys)(?=/|\b)")
    script = pattern.sub(lambda match: str(pathmap[match.group(0)]), script)
    script = script.replace("PATH=/sbin:/bin:/usr/sbin:/usr/bin", f"PATH={fakebin}:/bin:/usr/bin")
    script = script.replace("[ -b \"$data_device\" ]", "[ -n \"$data_device\" ]")
    script = script.replace("[ -c", "[ -e")
    script = script.replace("while :; do sleep 3600; done", "echo PARKED; exit 90")
    script = script.replace("exec /sbin/init.orig", "echo INIT_REACHED")
    script = script.replace("2>/" + str(root / "dev/null"), "2>/dev/null")
    runner = case / "preinit.sh"
    runner.write_text(script)
    env = os.environ.copy()
    env["PATH"] = f"{fakebin}:/bin:/usr/bin"
    env["T557_MISSING_P2"] = "1" if missing_p2 else "0"
    env["T557_EMPTY_P2_LABEL"] = "1" if empty_p2_label else "0"
    env["T557_FAIL_OVERLAY"] = "0"
    env["T557_FAIL_HOME_BIND"] = "0"
    env["T557_FAIL_ROOT_BIND"] = "0"
    env["T557_FAIL_DATA_MOUNT"] = "0"
    env["T557_FAIL_MKDIR"] = ""
    env["T557_FAIL_CP"] = ""
    env["T557_FAIL_CAT"] = ""
    env["T557_FAIL_MV"] = ""
    env["T557_FAIL_RM"] = ""
    return case, root, data, state, runner, env


def run(name, faults=None, **kwargs):
    case, root, data, state, runner, env = seed_case(name, **kwargs)
    if faults:
        env.update(faults)
    p = subprocess.run(["/bin/sh", str(runner)], env=env, capture_output=True, text=True, timeout=5)
    return p, root, data, state, env


def mutation_was_killed(label, mutation, expected_stage=None, unsafe_state=None, faults=None, **kwargs):
    p, root, data, state, env = run(f"mutation-{label}", mutation=mutation, faults=faults, **kwargs)
    console = (root / "dev/console").read_text()
    if expected_stage is not None:
        assert expected_stage in console, f"mutation {label} escaped expected stage: {console} {p.stdout}"
    if unsafe_state == "init":
        assert "INIT_REACHED" in p.stdout, f"mutation {label} did not expose missing guard: {p.stdout} {console}"
    elif unsafe_state == "no-init":
        assert "INIT_REACHED" not in p.stdout, f"mutation {label} unexpectedly reached init"
    elif unsafe_state == "old-upper":
        assert (state / "upper/settings").exists(), f"mutation {label} did not retain stale upper"
    elif unsafe_state == "new-stamp-missing":
        assert (state / "applied-generation").read_text() == "g1\n" and "INIT_REACHED" in p.stdout, f"mutation {label} did not expose missing stamp guard"
    elif unsafe_state == "too-many-backups":
        assert len(list(state.glob("backup-*"))) == 3, f"mutation {label} did not expose failed pruning"
    elif unsafe_state == "journal-left":
        assert (state / "transition").exists() and "INIT_REACHED" in p.stdout, f"mutation {label} did not continue with pending journal"
    elif unsafe_state == "seed-missing":
        source = "home" if "home" in label else "root"
        assert not (data / source / "profile").exists() and "INIT_REACHED" in p.stdout, f"mutation {label} did not expose missing seed"
    print(f"PASS mutation killed: {label}")
    return p, root, data, state, env


def mutation_pair(label, mutation, baseline_stage, unsafe_state, faults=None, mutant_stage=None, **kwargs):
    p, root, _, _, _ = run(f"baseline-{label}", faults=faults, **kwargs)
    assert_fail_closed(p, root, baseline_stage)
    return mutation_was_killed(label, mutation, expected_stage=mutant_stage, unsafe_state=unsafe_state, faults=faults, **kwargs)


def assert_fail_closed(p, root, stage):
    console = (root / "dev/console").read_text()
    assert stage in console, (stage, console, p.stdout, p.stderr)
    assert "PARKED" in p.stdout and "INIT_REACHED" not in p.stdout, (p.stdout, p.stderr)
    assert "ro" in (root / "proc/mounts").read_text()
    print(f"PASS fail-closed {stage} (console stage, PARKED, no init, root ro)")


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    generated = render()
    subprocess.run(["/bin/sh", "-n"], input=generated, text=True, check=True)

    p, root, data, state, _ = run("first-boot", applied=None, seed_users=False)
    assert "INIT_REACHED" in p.stdout
    assert (state / "applied-generation").read_text() == "g1\n"
    assert (state / "upper").is_dir() and (state / "work").is_dir()
    assert (data / "home/profile").read_text() == "factory-home\n"
    assert (data / "root/profile").read_text() == "factory-root\n"
    print("PASS first-boot (stamp written; upper/work prepared; persistent data retained)")

    p, _, _, state, _ = run("same-generation", lower="g1", applied="g1")
    assert "INIT_REACHED" in p.stdout
    assert (state / "upper/settings").read_text() == "old-settings\n"
    assert not list(state.glob("backup-*"))
    print("PASS same-generation (settings survive; no backup created)")

    fstab = FSTAB.read_text()
    assert "LABEL=rootfs / ext4 noatime,errors=remount-ro 0 1" in fstab
    assert "LABEL=data /mnt/data ext4 defaults,nodev,nosuid 0 2" in fstab
    assert "9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90" not in fstab
    wks = WKS.read_text()
    assert "--label rootfs" in wks and "--fsuuid 9f1c7a3e-5b21-4f8d-9a1c-7b2d4e6f8a90" in wks
    recipe = RECIPE.read_text()
    sed_match = re.search(r"sed -i '([^']+)' \$\{IMAGE_ROOTFS\}", recipe)
    assert sed_match, "MP fstab rewrite is missing"
    sed_expr = sed_match.group(1)
    assert r"\1" in sed_expr and "LABEL=rootfs" not in sed_expr
    mp_fstab = subprocess.run(["sed", "-e", sed_expr], input=fstab, text=True,
                              capture_output=True, check=True).stdout
    assert mp_fstab.splitlines()[0] == "LABEL=rootfs / ext4 ro,noatime,errors=remount-ro 0 0"
    assert "LABEL=data /mnt/data ext4 defaults,nodev,nosuid 0 2" in mp_fstab
    duo_root = "PARTUUID=abcd1234-02 / ext4 noatime,errors=remount-ro 0 1\n"
    mp_duo = subprocess.run(["sed", "-e", sed_expr], input=duo_root, text=True,
                            capture_output=True, check=True).stdout
    assert mp_duo == "PARTUUID=abcd1234-02 / ext4 ro,noatime,errors=remount-ro 0 0\n"
    print("PASS fstab labels (rootfs/data entries; MP preserves field 1 and sets ro for single and duo)")

    p, _, data, state, _ = run("changed-generation", lower="g2", applied="g1")
    assert "INIT_REACHED" in p.stdout
    assert not (state / "upper/settings").exists()
    assert (state / "backup-0/upper/settings").read_text() == "old-settings\n"
    assert (state / "applied-generation").read_text() == "g2\n"
    assert (data / "marker").read_text() == "persistent-data\n"
    assert (data / "home/profile").read_text() == "home-persistent\n"
    assert (data / "root/profile").read_text() == "root-persistent\n"
    assert not list((state / "upper").glob("*"))  # Empty allowlist: zero migration.
    print("PASS changed-generation (clean upper; old upper backed up; zero migration; p2 data survives)")

    p, _, _, state, _ = run("rollback-backup-collision", lower="g1", applied="g2", prior_backups=((0, "older-backup"),))
    assert "INIT_REACHED" in p.stdout
    assert (state / "backup-0/upper/marker").read_text() == "older-backup\n"
    assert (state / "backup-1/upper/settings").read_text() == "old-settings\n"
    assert len(list(state.glob("backup-*"))) == 2
    print("PASS duplicate-token rollback (unique backup; prior backup intact; cap at two)")

    p, _, _, state, _ = run("backup-cap", lower="g2", applied="g1", prior_backups=((0, "oldest"), (1, "newer")))
    assert "INIT_REACHED" in p.stdout
    assert not (state / "backup-0").exists()
    assert (state / "backup-1/upper/marker").read_text() == "newer\n"
    assert (state / "backup-2/upper/settings").read_text() == "old-settings\n"
    assert len(list(state.glob("backup-*"))) == 2
    print("PASS backup cap (prunes oldest after committed transition; keeps newest two)")

    for phase in ("upper-moved", "both-moved", "stamp-written"):
        p, _, _, state, _ = run(f"recover-{phase}", lower="g2", applied="g1", journal=("g1", "g2", phase))
        assert "INIT_REACHED" in p.stdout
        assert (state / "applied-generation").read_text() == "g2\n"
        assert (state / "upper").is_dir() and (state / "work").is_dir()
        assert (state / "backup-0/upper/settings").read_text() == "old-settings\n"
        assert not (state / "transition").exists()
        print(f"PASS interrupted-transition recovery ({phase}; backup retained; init after consistency)")

    p, root, _, _, _ = run("missing-p2", missing_p2=True)
    assert_fail_closed(p, root, "data-label-resolution")
    p, root, _, _, env = run("duplicate-p2-label")
    env["T556_DUPLICATE_DATA_LABEL"] = "1"
    p = subprocess.run(["/bin/sh", str(SCRATCH / "duplicate-p2-label/preinit.sh")], env=env, capture_output=True, text=True, timeout=5)
    assert_fail_closed(p, root, "data-label-duplicate")
    p, root, _, _, env = run("p2-mount-failure")
    env["T557_FAIL_DATA_MOUNT"] = "1"
    p = subprocess.run(["/bin/sh", str(SCRATCH / "p2-mount-failure/preinit.sh")], env=env, capture_output=True, text=True, timeout=5)
    assert_fail_closed(p, root, "data-mount")
    p, root, _, _, _ = run("invalid-stamp", bad_lower=True)
    assert_fail_closed(p, root, "lower-generation-invalid")
    p, root, _, _, _ = run("invalid-applied-stamp", bad_applied=True)
    assert_fail_closed(p, root, "applied-generation-invalid")
    p, root, _, _, env = run("overlay-failure")
    env["T557_FAIL_OVERLAY"] = "1"
    p = subprocess.run(["/bin/sh", str(SCRATCH / "overlay-failure/preinit.sh")], env=env, capture_output=True, text=True, timeout=5)
    assert_fail_closed(p, root, "etc-overlay-mount")
    p, root, _, _, env = run("bind-failure")
    env["T557_FAIL_HOME_BIND"] = "1"
    p = subprocess.run(["/bin/sh", str(SCRATCH / "bind-failure/preinit.sh")], env=env, capture_output=True, text=True, timeout=5)
    assert_fail_closed(p, root, "home-bind")

    # Mutation probes alter only a scratch-rendered copy of preinit. Each
    # probe demonstrates that its behavioral assertion detects a removed guard.
    mutation_was_killed(
        "lower-token-validation",
        ('valid_token "$lower_generation" || fail_closed lower-generation-invalid', 'true'),
        unsafe_state="init", bad_lower=True,
    )
    mutation_was_killed(
        "p2-missing-label",
        ('[ -n "$data_device" ] || fail_closed data-label-resolution', 'true'),
        expected_stage="data-label-duplicate", empty_p2_label=True,
    )
    p, root, _, _, env = mutation_was_killed(
        "p2-mount-status",
        ('mount -t ext4 "$data_device" /mnt/data || fail_closed data-mount', 'mount -t ext4 "$data_device" /mnt/data'),
        unsafe_state="init", faults={"T557_FAIL_DATA_MOUNT": "1"},
    )
    mutation_was_killed(
        "generation-comparison",
        ('if [ "$applied_generation" != "$lower_generation" ]; then', 'if false; then'),
        unsafe_state="old-upper", lower="g2", applied="g1",
    )
    mutation_was_killed(
        "journal-recovery-before-overlay",
        ('recover_transition || fail_closed transition-recovery', ':'),
        expected_stage="transition-state-invalid", lower="g2", applied="g1",
        journal=("g1", "g2", "upper-moved"),
    )
    mutation_was_killed(
        "upper-move-status",
        ('mv "$upper" "$backup/upper" || fail_closed transition-upper-backup', 'mv "$upper" "$backup/upper"'),
        expected_stage="transition-upper-work-create", faults={"T557_FAIL_MV": "upper"}, lower="g2", applied="g1",
    )
    mutation_was_killed(
        "work-move-status",
        ('mv "$work" "$backup/work" || fail_closed transition-work-backup', 'mv "$work" "$backup/work"'),
        expected_stage="transition-upper-work-create", faults={"T557_FAIL_MV": "work"}, lower="g2", applied="g1",
    )
    p, root, _, state, env = mutation_was_killed(
        "applied-stamp-rename-status",
        ('atomic_stamp "$applied" "$lower_generation" || fail_closed transition-stamp-write', 'atomic_stamp "$applied" "$lower_generation"'),
        unsafe_state="new-stamp-missing", faults={"T557_FAIL_MV": "stamp"}, lower="g2", applied="g1",
    )
    p, root, _, _, env = mutation_was_killed(
        "home-bind-status",
        ('mount --bind /mnt/data/home /home || fail_closed home-bind', 'mount --bind /mnt/data/home /home'),
        unsafe_state="init", faults={"T557_FAIL_HOME_BIND": "1"},
    )
    p, root, _, _, env = mutation_was_killed(
        "overlay-mount-status",
        ('mount -t overlay overlay -o lowerdir=/etc,upperdir="$upper",workdir="$work" /etc || fail_closed etc-overlay-mount', 'mount -t overlay overlay -o lowerdir=/etc,upperdir="$upper",workdir="$work" /etc'),
        unsafe_state="init", faults={"T557_FAIL_OVERLAY": "1"},
    )
    p, root, _, state, env = mutation_was_killed(
        "backup-prune-status",
        ('rm -rf "$state/backup-$prune" || fail_closed backup-prune', 'rm -rf "$state/backup-$prune"'),
        unsafe_state="too-many-backups", faults={"T557_FAIL_RM": "prune"}, lower="g2", applied="g1",
        prior_backups=((0, "oldest"), (1, "newer")),
    )

    mutation_pair(
        "lower-stamp-read-status",
        ('lower_generation=$(cat /etc/albox-mp-generation 2>/dev/null) || fail_closed lower-generation-read', 'lower_generation=$(cat /etc/albox-mp-generation 2>/dev/null)'),
        "lower-generation-read", "no-init", mutant_stage="lower-generation-invalid", missing_lower=True,
    )
    mutation_pair(
        "applied-stamp-read-status",
        ('applied_generation=$(cat "$applied" 2>/dev/null) || fail_closed applied-generation-read', 'applied_generation=$(cat "$applied" 2>/dev/null)'),
        "applied-generation-read", "no-init", mutant_stage="applied-generation-invalid", faults={"T557_FAIL_CAT": "applied"},
    )
    mutation_pair(
        "applied-token-validation",
        ('valid_token "$applied_generation" || fail_closed applied-generation-invalid', 'true'),
        "applied-generation-invalid", "init", bad_applied=True,
    )
    mutation_pair(
        "state-directory-creation",
        ('mkdir -p "$state" || fail_closed state-directory-creation', 'mkdir -p "$state"'),
        "state-directory-creation", "init", faults={"T557_FAIL_MKDIR": "state"},
    )
    mutation_pair(
        "initial-state-ambiguity",
        ('[ ! -e "$upper" ] && [ ! -e "$work" ] || fail_closed initial-state-ambiguous', 'true'),
        "initial-state-ambiguous", "init", applied=None, ambiguous_initial=True,
    )
    mutation_pair(
        "initial-upper-work-creation",
        ('mkdir -p "$upper" "$work" || fail_closed initial-upper-work-creation', 'mkdir -p "$upper" "$work"'),
        "initial-upper-work-creation", "no-init", mutant_stage="upper-work-validation",
        faults={"T557_FAIL_MKDIR": "pair"}, applied=None,
    )
    p, root, _, state, _ = mutation_pair(
        "initial-stamp-rename",
        ('atomic_stamp "$applied" "$lower_generation" || fail_closed initial-stamp-write', 'atomic_stamp "$applied" "$lower_generation"'),
        "initial-stamp-write", "init", faults={"T557_FAIL_MV": "stamp"}, applied=None,
    )
    assert not (state / "applied-generation").exists()
    mutation_pair(
        "transition-state-validation",
        ('[ -d "$upper" ] && [ -d "$work" ] || fail_closed transition-state-invalid', 'true'),
        "transition-state-invalid", "no-init", mutant_stage="transition-upper-backup",
        lower="g2", applied="g1", missing_pair=True,
    )
    mutation_pair(
        "transition-journal-write",
        ('(umask 077; printf \'%s\\n%s\\n%s\\n\' "$applied_generation" "$lower_generation" "$backup" >"$journal.tmp.$$" && mv "$journal.tmp.$$" "$journal") || fail_closed transition-journal-write', '(umask 077; printf \'%s\\n%s\\n%s\\n\' "$applied_generation" "$lower_generation" "$backup" >"$journal.tmp.$$" && mv "$journal.tmp.$$" "$journal")'),
        "transition-journal-write", "init", faults={"T557_FAIL_MV": "journal"}, lower="g2", applied="g1",
    )
    mutation_pair(
        "transition-backup-creation",
        ('mkdir "$backup" || fail_closed transition-backup-create', 'mkdir "$backup"'),
        "transition-backup-create", "no-init", mutant_stage="transition-upper-backup",
        faults={"T557_FAIL_MKDIR": "backup"}, lower="g2", applied="g1",
    )
    mutation_pair(
        "transition-pair-creation",
        ('mkdir "$upper" "$work" || fail_closed transition-upper-work-create', 'mkdir "$upper" "$work"'),
        "transition-upper-work-create", "no-init", mutant_stage="upper-work-validation",
        faults={"T557_FAIL_MKDIR": "pair"}, lower="g2", applied="g1",
    )
    mutation_pair(
        "transition-journal-clear",
        ('rm -f "$journal" || fail_closed transition-journal-clear', 'rm -f "$journal"'),
        "transition-journal-clear", "journal-left", faults={"T557_FAIL_RM": "journal"}, lower="g2", applied="g1",
    )
    mutation_pair(
        "upper-work-validation",
        ('[ -d "$upper" ] && [ -d "$work" ] || fail_closed upper-work-validation', 'true'),
        "upper-work-validation", "init", applied="g1", missing_pair=True,
    )
    mutation_pair(
        "home-seed-status",
        ('seed_persistent_dir /home /mnt/data/home || fail_closed home-seed', 'seed_persistent_dir /home /mnt/data/home'),
        "home-seed", "seed-missing", faults={"T557_FAIL_CP": "home"}, applied=None, seed_users=False,
    )
    mutation_pair(
        "root-seed-status",
        ('seed_persistent_dir /root /mnt/data/root || fail_closed root-seed', 'seed_persistent_dir /root /mnt/data/root'),
        "root-seed", "seed-missing", faults={"T557_FAIL_CP": "root"}, applied=None, seed_users=False,
    )
    mutation_pair(
        "root-bind-status",
        ('mount --bind /mnt/data/root /root || fail_closed root-bind', 'mount --bind /mnt/data/root /root'),
        "root-bind", "init", faults={"T557_FAIL_ROOT_BIND": "1"},
    )
    mutation_pair(
        "journal-token-validation",
        ('valid_token "$old" && valid_token "$new" || return 1', 'true'),
        "transition-recovery", "init", lower="g2", applied="g1",
        journal=("bad/token", "g2", "upper-moved"),
    )
    mutation_pair(
        "journal-backup-path-validation",
        ('case "$backup" in "$state"/backup-*) ;; *) return 1 ;; esac', ':'),
        "transition-recovery", "init", lower="g2", applied="g1",
        journal=("g1", "g2", "bad-backup"),
    )

    recipe = RECIPE.read_text()
    assert re.search(r'ALBOX_MP_GENERATION\s*=\s*"[A-Za-z0-9._-]+"', recipe)
    assert "albox-mp-generation" in recipe
    print("PASS generated shell syntax and lower-root generation stamp")


if __name__ == "__main__":
    main()
