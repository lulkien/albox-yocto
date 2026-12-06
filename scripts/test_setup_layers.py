#!/usr/bin/env python3
"""Offline checks for scripts/setup-layers.sh against local git repositories."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETUP = ROOT / "scripts" / "setup-layers.sh"
LAYERS = ("poky", "meta-openembedded", "meta-raspberrypi", "meta-lts-mixins", "meta-clang", "meta-flutter")


def run(*args, cwd=None, check=True):
    env = dict(os.environ, GIT_ALLOW_PROTOCOL="file")
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, env=env)
    if check and result.returncode:
        raise AssertionError(f"{args} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def git(*args, cwd):
    return run("git", *args, cwd=cwd)


class SetupLayersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def commit(self, path, message):
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", message, cwd=path)

    def remote(self, name):
        path = self.base / f"remote-{name}"
        path.mkdir()
        git("init", "-q", "-b", "main", cwd=path)
        (path / "tracked").write_text(name)
        git("add", "tracked", cwd=path)
        self.commit(path, "pinned")
        (path / "tracked").write_text(name + "-head")
        git("add", "tracked", cwd=path)
        self.commit(path, "remote head")
        return path.as_uri()

    def superproject(self, remotes, pins, branch="main"):
        path = self.base / f"super-{branch}"
        path.mkdir()
        git("init", "-q", "-b", branch, cwd=path)
        (path / "scripts").mkdir()
        shutil.copy2(SETUP, path / "scripts" / "setup-layers.sh")
        with (path / ".gitmodules").open("w") as fh:
            for name, url in remotes.items():
                fh.write(f'[submodule "{name}"]\n\tpath = {name}\n\turl = {url}\n\tignore = dirty\n')
        git("add", ".gitmodules", "scripts/setup-layers.sh", cwd=path)
        self.commit(path, "add submodules")
        for name, pin in pins.items():
            git("update-index", "--add", "--cacheinfo", f"160000,{pin},{name}", cwd=path)
        self.commit(path, "pin layers")
        return path

    def setup(self, path):
        return run("sh", str(path / "scripts" / "setup-layers.sh"), cwd=path)

    def pins(self, remotes):
        pins = {}
        for name, url in remotes.items():
            work = self.base / f"pin-{name}"
            run("git", "clone", "-q", url, str(work))
            pins[name] = git("rev-list", "--max-parents=0", "HEAD", cwd=work)
        return pins

    def fresh_checkout(self, source):
        path = self.base / f"fresh-{len(list(self.base.glob('fresh-*')))}"
        path.mkdir()
        git("init", "-q", "-b", "main", cwd=path)
        git("fetch", "-q", str(source), "main", cwd=path)
        git("checkout", "-q", "--detach", "FETCH_HEAD", cwd=path)
        return path

    def test_fresh_clone_checks_out_pins_and_clean_status(self):
        remotes = {name: self.remote(name) for name in LAYERS}
        pins = self.pins(remotes)
        source = self.superproject(remotes, pins)
        checkout = self.fresh_checkout(source)
        self.setup(checkout)
        for name in LAYERS:
            self.assertEqual(git("rev-parse", "HEAD", cwd=checkout / name), pins[name])
        self.assertEqual(git("status", "--short", cwd=checkout), "")

    def test_ignore_dirty_hides_untracked_build_output(self):
        remotes = {name: self.remote(name) for name in LAYERS}
        pins = self.pins(remotes)
        source = self.superproject(remotes, pins)
        checkout = self.fresh_checkout(source)
        self.setup(checkout)
        (checkout / LAYERS[0] / "build-output").write_text("junk")
        self.assertEqual(git("status", "--short", cwd=checkout), "")

    def test_branch_switch_updates_gitlinks_and_restores_clean_status(self):
        remotes = {name: self.remote(name) for name in LAYERS}
        pins = self.pins(remotes)
        source = self.superproject(remotes, pins)
        checkout = self.fresh_checkout(source)
        self.setup(checkout)

        second_remote = self.base / "remote-second"
        second_remote.mkdir()
        git("init", "-q", "-b", "main", cwd=second_remote)
        (second_remote / "tracked").write_text("second")
        git("add", "tracked", cwd=second_remote)
        self.commit(second_remote, "second")
        new_pin = git("rev-parse", "HEAD", cwd=second_remote)

        remotes[LAYERS[0]] = second_remote.as_uri()
        pins[LAYERS[0]] = new_pin
        other = self.superproject(remotes, pins, branch="other")
        git("fetch", "-q", "--no-recurse-submodules", str(other), "other", cwd=checkout)
        git("checkout", "-q", "--detach", "FETCH_HEAD", cwd=checkout)
        self.assertIn("M " + LAYERS[0], git("status", "--short", cwd=checkout))
        self.setup(checkout)
        self.assertEqual(git("rev-parse", "HEAD", cwd=checkout / LAYERS[0]), new_pin)
        self.assertEqual(git("status", "--short", cwd=checkout), "")

    def test_absorbgitdirs_migrates_standalone_clone(self):
        remotes = {name: self.remote(name) for name in LAYERS}
        pins = self.pins(remotes)
        source = self.superproject(remotes, pins)
        checkout = self.fresh_checkout(source)
        name = LAYERS[0]
        git("-c", "protocol.file.allow=always", "clone", "-q", remotes[name], str(checkout / name), cwd=self.base)
        git("-C", name, "fetch", "-q", "--depth", "1", "origin", pins[name], cwd=checkout)
        git("-C", name, "checkout", "-q", "--detach", pins[name], cwd=checkout)
        self.assertTrue((checkout / name / ".git").is_dir())
        self.setup(checkout)
        self.assertFalse((checkout / name / ".git").is_dir())
        self.assertTrue((checkout / ".git" / "modules" / name).is_dir())
        self.assertEqual(git("status", "--short", cwd=checkout), "")

    def test_setup_script_has_no_duplicate_pin_table(self):
        text = SETUP.read_text()
        self.assertNotIn("https://", text)
        self.assertIsNone(re.search(r"\b[0-9a-f]{40}\b", text))
        self.assertIsNone(re.search(r"\bcheckout\s*\(", text))


if __name__ == "__main__":
    unittest.main(verbosity=2)
