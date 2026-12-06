import io
import os
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
DEPLOY = REPO / "tmp/deploy/ipk/cortexa53"
APP_IPK = "moonfin_3.1.1-r0_cortexa53.ipk"
USR_IPK = "moonfin-usr_3.1.1-r0_cortexa53.ipk"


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
    assert manifest["command"] == ["moonfin-runner", "-b", "."]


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
    assert tomllib.loads(installed_manifest.read_text(encoding="utf-8"))["command"] == [
        "moonfin-runner", "-b", "."]
    bundle_lib = "usr/apps/moonfin/lib/libapp.so"
    assert (data / "apps/moonfin/lib/libapp.so").read_bytes() == ipk_file(ipk, bundle_lib)
