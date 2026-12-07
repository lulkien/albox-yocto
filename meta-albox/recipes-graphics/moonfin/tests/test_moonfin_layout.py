import io
import os
import re
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
FILES = REPO / "meta-albox/recipes-graphics/moonfin/files"
DEPLOY = REPO / "tmp/deploy/ipk/cortexa53"
APP_IPK = "moonfin_3.1.1-r0_cortexa53.ipk"
USR_IPK = "moonfin-usr_3.1.1-r0_cortexa53.ipk"
BUNDLE = REPO / "downloads/flutter-pub-cache-moonfin-bundle-1bb62c6e0d4835492a826850cdf743d8-3.50.1.tar.bz2"
MOONFIN_GIT = REPO / "downloads/git2/github.com.Moonfin-Client.Moonfin-Core.git"
PINNED_MOONFIN = "d71d84604fbacfb5f2deb0589b1486cb22f43244"

CHANNEL_RE = re.compile(
    r"(?:MethodChannel|EventChannel|BasicMessageChannel)\(\s*(?:const\s*)?"
    r"'([A-Za-z0-9_.$/\\-]+)'")
CHANNEL_NAME_RE = re.compile(
    r"'(dev\.flutter\.pigeon\.[A-Za-z0-9_.]+)(\$pigeonVar_messageChannelSuffix)?'")

PLATFORM_GATED = re.compile(
    r"(apple|ios|macos|tvos|android|windows|web|carplay|_ \$|_\$|\$\{)",
    re.IGNORECASE)

PIGEON_DESKTOP = (
    "url_launcher_linux",
    "wakelock_plus_platform_interface",
)

METHOD_RE = re.compile(r"invoke(?:List)?Method<[^>]*>\('([A-Za-z0-9_]+)'")
NON_NULL_PATH_METHODS = {
    "getTemporaryDirectory",
    "getApplicationSupportDirectory",
    "getApplicationDocumentsDirectory",
    "getApplicationCacheDirectory",
    "getDownloadsDirectory",
}

RESOLVER_MAIN = r'''
#include <iostream>
#include "bundle_path.h"

int main(int argc, char** argv) {
  if (argc != 2) return 2;
  std::cout << ResolveBundlePath(argv[1]) << "\n";
  return 0;
}
'''

def source_channels(path, text):
    if PLATFORM_GATED.search(str(path)):
        return set()
    return {name for name in CHANNEL_RE.findall(text)
            if not PLATFORM_GATED.search(name)}


def pigeon_channels(text):
    names = set()
    for name, suffix in CHANNEL_NAME_RE.findall(text):
        if suffix and not any(package in name for package in PIGEON_DESKTOP):
            continue
        if any(package in name for package in PIGEON_DESKTOP):
            names.add(name)
    return names


def bundle_sources():
    if not BUNDLE.exists():
        return {}
    sources = {}
    with tarfile.open(BUNDLE, "r:bz2") as archive:
        for member in archive.getmembers():
            if (member.isfile() and member.name.endswith(".dart")
                    and "/test/" not in member.name
                    and "/example/" not in member.name):
                sources[member.name] = archive.extractfile(member).read().decode(
                    "utf-8", "replace")
    return sources


def moonfin_sources():
    if not MOONFIN_GIT.exists():
        return {}
    names = subprocess.run(
        ["git", "-C", str(MOONFIN_GIT), "ls-tree", "-r", "--name-only",
         PINNED_MOONFIN], check=True, capture_output=True, text=True).stdout.splitlines()
    sources = {}
    for name in names:
        if not name.endswith(".dart") or name.startswith(("test/", "example/")):
            continue
        text = subprocess.run(
            ["git", "-C", str(MOONFIN_GIT), "show", f"{PINNED_MOONFIN}:{name}"],
            check=True, capture_output=True, text=True).stdout
        sources[name] = text
    return sources


def expected_channels(sources):
    channels = set()
    for path, text in sources.items():
        channels |= source_channels(path, text)
        channels |= pigeon_channels(text)
    return channels


def path_provider_methods(sources):
    methods = set()
    for path, text in sources.items():
        if "path_provider_platform_interface" not in path:
            continue
        methods |= set(METHOD_RE.findall(text))
    return methods & NON_NULL_PATH_METHODS


def data_tar(ipk):
    data = subprocess.run(
        ["sh", "-c", f'ar p "{ipk}" data.tar.zst | zstd -d -q'],
        check=True, capture_output=True).stdout
    return tarfile.open(fileobj=io.BytesIO(data))


def ipk_entries(ipk):
    with data_tar(ipk) as tar:
        return [(member.name.lstrip("./"), member.issym())
                for member in tar.getmembers()]


def app_toml(ipk):
    with data_tar(ipk) as tar:
        member = next(m for m in tar.getmembers()
                      if m.name.lstrip("./").endswith("/app.toml"))
        return tomllib.load(tar.extractfile(member))


def control_field(ipk, field):
    control = subprocess.run(
        ["sh", "-c", f'ar p "{ipk}" control.tar.gz | tar -xOz ./control'],
        check=True, capture_output=True).stdout.decode()
    for line in control.splitlines():
        key, separator, value = line.partition(":")
        if separator and key == field:
            return value.strip()
    return ""


def ipk_file(ipk, name):
    with data_tar(ipk) as tar:
        member = next(m for m in tar.getmembers() if m.name.lstrip("./") == name)
        return tar.extractfile(member).read()


def test_ipk_layout():
    path = DEPLOY / APP_IPK
    if not path.exists():
        pytest.skip(f"{path} not built")
    entries = ipk_entries(path)
    entry_map = dict(entries)
    assert "usr/apps/moonfin/app.toml" in entry_map
    assert not any(name.startswith("opt/apps/") for name, _ in entries)
    assert not (DEPLOY / USR_IPK).exists()
    assert not any(is_symlink for _, is_symlink in entries)
    manifest = app_toml(path)
    assert manifest["name"] == "Moonfin"
    assert manifest["version"] == "3.1.1"
    assert manifest["command"] == ["moonfin-runner", "-b", "${ALBOX_APP_DIR}"]
    assert manifest["env"] == {
        "HOME": "${ALBOX_DATA_DIR}",
        "XDG_DATA_HOME": "${ALBOX_DATA_DIR}",
        "XDG_CONFIG_HOME": "${ALBOX_DATA_DIR}",
        "XDG_CACHE_HOME": "${ALBOX_DATA_DIR}",
    }


def test_albox_install_relocates_moonfin(tmp_path):
    ipk = DEPLOY / APP_IPK
    if not ipk.exists():
        pytest.skip(f"{ipk} not built")
    binary = Path(os.environ.get(
        "ALBOX_INSTALL_BIN", "/home/kiewn/Projects/albox-install/target/debug/albox-install"))
    if not binary.is_file():
        pytest.skip(f"{binary} not built")
    data = tmp_path / "data"
    data.mkdir()
    status = tmp_path / "status"
    depends = control_field(ipk, "Depends")
    status.write_text(
        "".join(
            f"Package: {name}\nStatus: install ok installed\nVersion: 1\n\n"
            for name in depends.split(",") if name.strip()),
        encoding="utf-8")

    env = dict(os.environ)
    env["ALBOX_INSTALL_DATA"] = str(data)
    env["ALBOX_INSTALL_OPKG_STATUS"] = str(status)
    subprocess.run([str(binary), "install", str(ipk)], env=env,
                   check=True, capture_output=True)

    installed_manifest = data / "apps/moonfin/app.toml"
    assert installed_manifest.is_file()
    installed = tomllib.loads(installed_manifest.read_text(encoding="utf-8"))
    assert installed["command"] == ["moonfin-runner", "-b", "${ALBOX_APP_DIR}"]
    assert installed["env"] == {
        "HOME": "${ALBOX_DATA_DIR}",
        "XDG_DATA_HOME": "${ALBOX_DATA_DIR}",
        "XDG_CONFIG_HOME": "${ALBOX_DATA_DIR}",
        "XDG_CACHE_HOME": "${ALBOX_DATA_DIR}",
    }
    bundle_lib = "usr/apps/moonfin/lib/libapp.so"
    assert (data / "apps/moonfin/lib/libapp.so").read_bytes() == ipk_file(ipk, bundle_lib)


def test_resolve_bundle_path(tmp_path):
    source = tmp_path / "resolver_main.cc"
    source.write_text(RESOLVER_MAIN, encoding="utf-8")
    binary = tmp_path / "resolver"
    subprocess.run(
        ["g++", "-std=c++17", "-I", str(FILES), str(source), "-o", str(binary)],
        check=True, capture_output=True)

    app_dir = tmp_path / "some" / "app" / "dir"
    app_dir.mkdir(parents=True)
    sub_dir = app_dir / "sub"
    sub_dir.mkdir()
    absolute = tmp_path / "absolute"
    absolute.mkdir()

    def resolve(value, cwd):
        return subprocess.run(
            [str(binary), value], cwd=cwd, check=True, capture_output=True,
            text=True).stdout.strip()

    assert resolve(".", app_dir) == str(app_dir.resolve())
    assert resolve("./sub", app_dir) == str(sub_dir.resolve())
    assert resolve(str(absolute), app_dir) == str(absolute)
    assert resolve("missing", app_dir) == f"{app_dir}/missing"
    assert not resolve(".", app_dir).startswith("/usr/bin")


def runner_channels():
    registrant = (FILES / "generated_plugin_registrant.cc").read_text(encoding="utf-8")
    video_plugin = (FILES / "moonfin_video_plugin.cc").read_text(encoding="utf-8")
    registered = set(re.findall(
        r'^\s*\{"([A-Za-z0-9_./-]+)"', registrant, re.MULTILINE))
    registered |= set(re.findall(
        r'^\s+"([A-Za-z0-9_./-]+)",$', registrant, re.MULTILINE))
    registered |= set(re.findall(r'"([A-Za-z0-9_./-]+)"', video_plugin))
    return registered


def test_runner_registers_bundle_channels():
    sources = {**bundle_sources(), **moonfin_sources()}
    assert sources, "bundle sources are needed for source-derived coverage"
    missing = expected_channels(sources) - runner_channels()
    assert not missing, f"runner does not register: {sorted(missing)}"


def test_path_provider_stubs_return_directories():
    sources = {**bundle_sources(), **moonfin_sources()}
    methods = path_provider_methods(sources)
    assert "getApplicationDocumentsDirectory" in methods
    registrant = (FILES / "generated_plugin_registrant.cc").read_text(encoding="utf-8")
    assert '{"plugins.flutter.io/path_provider", &PathProviderStubs()}' in registrant
    for method in methods:
        assert f'{{"{method}",' in registrant, f"{method} has no real path reply"
    assert '"ALBOX_DATA_DIR"' in registrant
    assert "XDG_DATA_HOME" in registrant
    assert "MakeDirectories(path)" in registrant
    assert "mkdir(path.c_str(), 0700)" in registrant


def test_startup_channels_have_non_null_replies():
    registrant = (FILES / "generated_plugin_registrant.cc").read_text(encoding="utf-8")
    for name in (
        "dev.flutter.pigeon.wakelock_plus_platform_interface.WakelockPlusApi.toggle",
        "dev.flutter.pigeon.wakelock_plus_platform_interface.WakelockPlusApi.isEnabled",
    ):
        assert f'"{name}"' in registrant
    assert '{"plugins.flutter.io/shared_preferences", &SharedPreferencesStubs()}' in registrant
    shared = registrant.split("SharedPreferencesStubs() {", 1)[1].split("\n}", 1)[0]
    assert '{"", {}, EncodableValue(true)}' in shared
