#!/usr/bin/env python3

import gzip
import http.server
import os
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
for poky_path in ("poky/bitbake/lib", "poky/meta/lib"):
    sys.path.insert(0, str(ROOT / poky_path))

from oe.package_manager.ipk import OpkgPM
from oe.rootfs import Rootfs
from test_mp_app_feed import make_ipk, publisher

ARCHS = ("all", "cortexa53", "solovox_z8pro")
DEFAULT_URI = "http://10.21.50.2:8081"
OVERRIDE_URI = "http://feed.example.test:9999"
MP_URI = DEFAULT_URI + "/mp-apps"
MP_OVERRIDE_URI = OVERRIDE_URI + "/mp-apps"
ARCH_PRIORITIES = {
    "all": 1,
    "any": 6,
    "noarch": 11,
    "aarch64": 16,
    "armv8a": 21,
    "armv8a-crc": 26,
    "cortexa53": 31,
    "solovox_z8pro": 36,
}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def project_file(relative):
    return (ROOT / relative).read_text()


def check_static_files():
    distro = project_file("meta-albox/conf/distro/albox.conf")
    machine = project_file("meta-solovox/conf/machine/solovox-z8pro.conf")
    image_unit = project_file("scripts/yocto-images.service")
    ipk_unit = project_file("scripts/yocto-ipk.service")
    readme = project_file("README.md")
    mp_image = project_file("meta-albox/recipes-core/images/albox-image-simple-graphics-mp.bb")
    headless_image = project_file("meta-albox/recipes-core/images/albox-image-headless.bb")

    require(f'ALBOX_OPKG_FEED_URI ??= "{DEFAULT_URI}"' in distro, "distro default feed URI missing")
    require('PACKAGE_FEED_URIS ?= "${ALBOX_OPKG_FEED_URI}"' in distro, "distro does not derive feed URIs")
    require('PACKAGE_FEED_BASE_PATHS ?= ""' in distro, "distro base feed paths missing")
    require(f'PACKAGE_FEED_ARCHS ?= "{" ".join(ARCHS)}"' in machine, "machine feed archs missing")
    require("--directory %h/Projects/yocto/tmp/deploy/images" in image_unit, "image server root changed")
    require("8080" in image_unit and "8081" not in image_unit, "image server port changed")
    require(
        "ExecStart=/usr/bin/python3 -m http.server 8081 --bind 0.0.0.0 --directory %h/Projects/yocto/tmp/deploy/ipk"
        in ipk_unit,
        "feed unit does not serve tmp/deploy/ipk on :8081",
    )
    require("Restart=on-failure" in ipk_unit and "WantedBy=default.target" in ipk_unit, "feed unit is incomplete")
    require("## Serve opkg package feeds" in readme, "README feed section missing")
    for text in ("scripts/yocto-ipk.service", "bitbake package-index", "ALBOX_OPKG_FEED_URI", "unsigned", "same checkout state"):
        require(text in readme, f"README omits {text}")
    require(f'ALBOX_MP_APP_FEED_URI ??= "{MP_URI}"' in mp_image, "MP app feed URI default missing")
    require('PACKAGE_FEED_URIS = "${ALBOX_MP_APP_FEED_URI}"' in mp_image, "MP image does not select the app feed")
    require("package-management" in mp_image, "MP image lost package management")
    require("package-management" in headless_image, "headless image lost package management")
    print("static files: :8080 server untouched, :8081 unit, README and MP recipe checked")


class FakeData:
    def __init__(self, feed_uris, feed_archs, image_features="package-management"):
        self.values = {
            "IMAGE_FEATURES": image_features,
            "PACKAGE_FEED_URIS": feed_uris,
            "PACKAGE_FEED_BASE_PATHS": "",
            "PACKAGE_FEED_ARCHS": feed_archs,
        }

    def getVar(self, name, expand=True):
        return self.values.get(name)

    def expand(self, value):
        return value


def generated_config(rootfs, data, feed_archs):
    pm = object.__new__(OpkgPM)
    pm.d = data
    pm.target_rootfs = str(rootfs)
    pm.pkg_archs = feed_archs
    Rootfs._insert_feed_uris(types.SimpleNamespace(d=data, pm=pm))
    config = pathlib.Path(rootfs) / "etc/opkg/base-feeds.conf"
    return config.read_text().splitlines() if config.exists() else []


def expected_lines(uri, archs):
    return [f"src/gz uri-{arch}-0 {uri.rstrip('/')}/{arch}" for arch in archs]


def check_poky_feed_generation(feed_archs):
    archs = feed_archs.split()
    require(archs == list(ARCHS), f"feed archs {archs!r} do not match {list(ARCHS)!r}")
    with tempfile.TemporaryDirectory(prefix="opkg-config-", dir="/tmp/agentboard/scratch") as tmp:
        base = pathlib.Path(tmp)
        default_lines = generated_config(base / "default", FakeData(DEFAULT_URI, feed_archs), feed_archs)
        require(default_lines == expected_lines(DEFAULT_URI, archs), f"default config wrong: {default_lines!r}")
        for line in default_lines:
            print(f"generated config: {line}")

        override_lines = generated_config(base / "override", FakeData(OVERRIDE_URI, feed_archs), feed_archs)
        require(override_lines == expected_lines(OVERRIDE_URI, archs), f"override config wrong: {override_lines!r}")
        for line in override_lines:
            print(f"override config: {line}")

        mp_lines = generated_config(
            base / "mp",
            FakeData(MP_URI, feed_archs, image_features="read-only-rootfs package-management"),
            feed_archs,
        )
        require(mp_lines == expected_lines(MP_URI, archs), f"MP app feed config wrong: {mp_lines!r}")
        for line in mp_lines:
            print(f"MP config: {line}")


def bitbake_environment(target="albox-image-simple-graphics", assignments=None):
    init = shlex.quote(str(ROOT / "poky/oe-init-build-env"))
    build_dir = shlex.quote(str(ROOT))
    target = shlex.quote(target)
    if not assignments:
        bitbake_command = f"bitbake -e {target}"
    else:
        lines = "".join(f'{name} = "{value}"\n' for name, value in assignments.items())
        bitbake_command = (
            'f=/dev/shm/albox-feed-override.conf; '
            f"printf '%s' {shlex.quote(lines)} > \"$f\"; "
            f'bitbake -R "$f" -e {target}; status=$?; rm -f "$f"; exit $status'
        )
    inner = f"set +u; . {init} {build_dir} >/dev/null; set -u; {bitbake_command}"
    result = subprocess.run(
        [str(ROOT / "scripts/yocto-docker.sh"), "bash", "-c", inner],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    require(result.returncode == 0, f"bitbake -e failed: {result.stderr[-2000:]}")
    return result.stdout


def env_var(output, name):
    matches = re.findall(rf'^{re.escape(name)}="(.*)"$', output, re.MULTILINE)
    require(bool(matches), f"{name} missing from bitbake -e output")
    return matches[-1]


def check_bitbake_env():
    output = bitbake_environment()
    expected = {
        "ALBOX_OPKG_FEED_URI": DEFAULT_URI,
        "PACKAGE_FEED_URIS": DEFAULT_URI,
        "PACKAGE_FEED_BASE_PATHS": "",
        "PACKAGE_FEED_ARCHS": " ".join(ARCHS),
    }
    values = {name: env_var(output, name) for name in expected}
    for name, value in values.items():
        require(value == expected[name], f"{name}={value!r}, expected {expected[name]!r}")
        print(f'bitbake -e: {name}="{value}"')

    override_output = bitbake_environment(assignments={"ALBOX_OPKG_FEED_URI": OVERRIDE_URI})
    override_uri = env_var(override_output, "ALBOX_OPKG_FEED_URI")
    override_uris = env_var(override_output, "PACKAGE_FEED_URIS")
    require(override_uri == OVERRIDE_URI, f"override ALBOX_OPKG_FEED_URI={override_uri!r}")
    require(override_uris == OVERRIDE_URI, f"override PACKAGE_FEED_URIS={override_uris!r}")
    print(f'bitbake -e override: PACKAGE_FEED_URIS="{override_uris}"')

    mp_output = bitbake_environment("albox-image-simple-graphics-mp")
    mp_uri = env_var(mp_output, "ALBOX_MP_APP_FEED_URI")
    mp_uris = env_var(mp_output, "PACKAGE_FEED_URIS")
    require(mp_uri == MP_URI, f"MP feed URI default={mp_uri!r}")
    require(mp_uris == MP_URI, f"MP PACKAGE_FEED_URIS={mp_uris!r}")
    print(f'bitbake -e MP: PACKAGE_FEED_URIS="{mp_uris}"')

    mp_override_output = bitbake_environment(
        "albox-image-simple-graphics-mp",
        assignments={"ALBOX_MP_APP_FEED_URI": MP_OVERRIDE_URI},
    )
    mp_override_uris = env_var(mp_override_output, "PACKAGE_FEED_URIS")
    require(mp_override_uris == MP_OVERRIDE_URI, f"MP feed override={mp_override_uris!r}")
    print(f'bitbake -e MP override: PACKAGE_FEED_URIS="{mp_override_uris}"')
    return values["PACKAGE_FEED_ARCHS"]


def check_loopback_opkg_update(feed_archs):
    archs = feed_archs.split()
    opkg = ROOT / "tmp/sysroots-components/x86_64/opkg-native/usr/bin/opkg"
    libs = ROOT / "tmp/sysroots-components/x86_64"
    require(opkg.exists(), f"missing native opkg at {opkg}")
    with tempfile.TemporaryDirectory(prefix="opkg-loopback-", dir="/tmp/agentboard/scratch") as tmp:
        base = pathlib.Path(tmp)
        feed = base / "feed"
        for arch in archs:
            arch_dir = feed / arch
            arch_dir.mkdir(parents=True)
            package = f"feed-test-{arch}"
            index = (
                f"Package: {package}\n"
                "Version: 1.0\n"
                f"Architecture: {arch}\n"
                f"Filename: {package}_1.0_{arch}.ipk\n"
                "Description: loopback test package\n"
            )
            (arch_dir / "Packages").write_text(index)
            (arch_dir / "Packages.gz").write_bytes(gzip.compress(index.encode()))

        source = base / "source"
        for arch in archs:
            (source / arch).mkdir(parents=True)
        make_ipk(source / "all" / "mp-feed-app_1.0_all.ipk", "mp-feed-app", "1.0", "all")
        make_ipk(source / "all" / "busybox_1.0_all.ipk", "busybox", "1.0", "all")
        allowlist = base / "apps.txt"
        allowlist.write_text("mp-feed-app\n")
        manifest = base / "manifest"
        manifest.write_text("mp-app-helper 1.0\n")
        publisher.publish(source, feed / "mp-apps", allowlist, manifest)
        prior_index = (feed / "mp-apps/all/Packages").read_bytes()
        protected = base / "protected.txt"
        protected.write_text("busybox\n")
        try:
            publisher.publish(source, feed / "mp-apps", protected, manifest)
        except publisher.PublisherError:
            pass
        else:
            raise AssertionError("protected base package was accepted by the MP publisher")
        require((feed / "mp-apps/all/Packages").read_bytes() == prior_index, "failed publish changed prior index")

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(feed), **kwargs)

            def log_message(self, format, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            base_uri = f"http://127.0.0.1:{port}"
            env = os.environ.copy()
            library_paths = [
                str(libs / "libsolv-native/usr/lib"),
                str(libs / "opkg-native/usr/lib"),
            ]
            if env.get("LD_LIBRARY_PATH"):
                library_paths.append(env["LD_LIBRARY_PATH"])
            env["LD_LIBRARY_PATH"] = ":".join(library_paths)

            def update_and_list(uri, label):
                rootfs = base / f"{label}-rootfs"
                lists = base / f"{label}-lists"
                lists.mkdir()
                feed_lines = generated_config(rootfs, FakeData(uri, feed_archs), feed_archs)
                require(feed_lines == expected_lines(uri, archs), f"{label} config wrong: {feed_lines!r}")
                conf = base / f"{label}-opkg.conf"
                conf.write_text(
                    "\n".join(
                        [
                            f"option lists_dir {lists}",
                            f"option status_file {base / (label + '-status')}",
                            f"option info_dir {base / (label + '-info')}",
                        ]
                        + [f"arch {arch} {priority}" for arch, priority in ARCH_PRIORITIES.items()]
                        + feed_lines
                    )
                    + "\n"
                )
                command = [str(opkg), "-f", str(conf), "-o", str(rootfs), "--volatile-cache"]
                update = subprocess.run(command + ["update"], capture_output=True, text=True, env=env, timeout=120)
                require(update.returncode == 0, f"{label} opkg update failed: {update.stdout}\n{update.stderr}")
                updated = [line for line in update.stdout.splitlines() if line.startswith("Updated source")]
                require(len(updated) == len(archs), f"{label} opkg updated {updated!r}, expected {len(archs)} feeds")
                print(f"{label} opkg update -> {updated[-1]}")
                listing = subprocess.run(command + ["list"], capture_output=True, text=True, env=env, timeout=120)
                require(listing.returncode == 0, f"{label} opkg list failed: {listing.stdout}\n{listing.stderr}")
                return listing.stdout

            plain_listing = update_and_list(base_uri, "plain")
            for arch in archs:
                package = f"feed-test-{arch}"
                matches = [line for line in plain_listing.splitlines() if line.startswith(package + " ")]
                require(bool(matches), f"{package} missing from plain opkg list")
                print(f"opkg list -> {matches[0]}")

            mp_listing = update_and_list(base_uri + "/mp-apps", "mp")
            app = [line for line in mp_listing.splitlines() if line.startswith("mp-feed-app ")]
            require(bool(app), "allowed app missing from MP opkg list")
            require(not [line for line in mp_listing.splitlines() if line.startswith("busybox ")], "protected base in MP list")
            print(f"MP opkg list -> {app[0]}")
            print("PASS MP app feed: three app URLs, override, allowed app visible, protected base absent; failed publish retains prior index", flush=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def main():
    pathlib.Path("/tmp/agentboard/scratch").mkdir(parents=True, exist_ok=True)
    check_static_files()
    feed_archs = check_bitbake_env()
    check_poky_feed_generation(feed_archs)
    check_loopback_opkg_update(feed_archs)
    print("opkg feed checks passed")


if __name__ == "__main__":
    main()
