import io
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
DEPLOY = REPO / "tmp/deploy/ipk/cortexa53"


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


@pytest.mark.parametrize("ipk,prefix", [
    ("moonfin_3.1.1-r0_cortexa53.ipk", "opt/apps/moonfin"),
    ("moonfin-usr_3.1.1-r0_cortexa53.ipk", "usr/apps/moonfin"),
])
def test_ipk_layout(ipk, prefix):
    path = DEPLOY / ipk
    if not path.exists():
        pytest.skip(f"{path} not built")
    entries = ipk_entries(path)
    assert f"{prefix}/app.toml" in dict(entries)
    assert not any(is_symlink for _, is_symlink in entries)
    manifest = app_toml(path)
    assert manifest["name"] == "Moonfin"
    assert manifest["version"] == "3.1.1"
    assert manifest["command"] == ["moonfin-runner", "-b", f"/{prefix}"]
