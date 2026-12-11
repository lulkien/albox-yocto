#!/usr/bin/env python3
"""Publish an application-only IPK feed for the MP image."""

import argparse
import gzip
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARCHS = ("all", "cortexa53", "solovox_z8pro")
PROTECTED_NAMES = {
    "busybox",
    "opkg",
    "base-files",
    "base-passwd",
    "shadow",
    "update-rc.d",
    "musl",
    "libc6",
    "kernel",
}
PROTECTED_PREFIXES = (
    "linux",
    "kernel",
    "u-boot",
    "base-",
    "musl",
    "libgcc",
    "libstdc++",
    "gcc-runtime",
    "update-alternatives",
    "opkg-",
)


class PublisherError(Exception):
    pass


def is_protected(name):
    return name in PROTECTED_NAMES or name.startswith(PROTECTED_PREFIXES)


def load_allowlist(path):
    names = []
    seen = set()
    for line in path.read_text().splitlines():
        name = line.split("#", 1)[0].strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if is_protected(name):
            raise PublisherError(f"refusing protected package in MP allowlist: {name}")
        names.append(name)
    if not names:
        raise PublisherError(f"empty MP application allowlist: {path}")
    return names


def load_manifest(path):
    packages = set()
    for line in path.read_text().splitlines():
        fields = line.split()
        if fields and not fields[0].startswith("#"):
            packages.add(fields[0])
    if not packages:
        raise PublisherError(f"empty MP installed manifest: {path}")
    return packages


def ar_payloads(path):
    data = path.read_bytes()
    if not data.startswith(b"!<arch>\n"):
        raise PublisherError(f"not an ar archive: {path}")
    position = len(b"!<arch>\n")
    payloads = {}
    while position + 60 <= len(data):
        header = data[position:position + 60]
        if header[58:60] != b"`\n":
            raise PublisherError(f"bad ar header in {path}")
        size = header[48:58].decode("ascii", "strict").strip()
        if not size.isdigit():
            raise PublisherError(f"bad ar member size in {path}")
        length = int(size)
        name = header[:16].decode("ascii", "strict").rstrip().rstrip("/")
        payloads[name] = data[position + 60:position + 60 + length]
        position += 60 + length + (length % 2)
    return payloads


def control_fields(ipk):
    payloads = ar_payloads(ipk)
    member_name = next(
        (name for name in ("control.tar.gz", "control.tar.xz", "control.tar") if name in payloads),
        None,
    )
    if member_name is None:
        raise PublisherError(f"no control archive in {ipk}")
    with tarfile.open(fileobj=io.BytesIO(payloads[member_name]), mode="r:*") as archive:
        member = next((item for item in archive.getmembers() if pathlib.PurePosixPath(item.name).name == "control"), None)
        if member is None or not member.isfile():
            raise PublisherError(f"no control file in {ipk}")
        stream = archive.extractfile(member)
        text = stream.read().decode("utf-8")

    fields = {}
    previous = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[0].isspace() and previous:
            fields[previous] += " " + line.strip()
        elif ":" in line:
            key, value = line.split(":", 1)
            previous = key.strip()
            fields[previous] = value.strip()
    return fields


def dependency_names(fields):
    names = []
    for clause in fields.get("Depends", "").split(","):
        clause = clause.strip()
        if not clause:
            continue
        name = re.split(r"[ (|]", clause, maxsplit=1)[0]
        if name:
            names.append(name)
    return names


def select_packages(source, allowlist):
    selected = []
    for arch in ARCHS:
        arch_dir = source / arch
        if not arch_dir.is_dir():
            continue
        for name in allowlist:
            for ipk in sorted(arch_dir.glob(name + "_*.ipk")):
                fields = control_fields(ipk)
                if fields.get("Package") != name:
                    raise PublisherError(f"package name mismatch in {ipk}: {fields.get('Package')!r}")
                if fields.get("Architecture") != arch:
                    raise PublisherError(f"{ipk} declares architecture {fields.get('Architecture')!r}, expected {arch}")
                selected.append((arch, ipk, fields))
    return selected


def validate_packages(selected, allowlist, installed):
    available = set(allowlist) | installed
    for arch, ipk, fields in selected:
        for dependency in dependency_names(fields):
            if dependency not in available:
                raise PublisherError(f"{ipk.name}: dependency {dependency} is neither installed nor an allowed app")


def find_manifest():
    candidates = [
        path
        for workdir in (ROOT / "tmp/work").glob("*/albox-image-simple-graphics-mp/*")
        for path in workdir.glob("deploy-*/albox-image-simple-graphics-mp-*.manifest")
        if path.is_file()
    ]
    if not candidates:
        raise PublisherError("no MP image manifest found; pass --manifest")
    return max(candidates, key=lambda path: path.stat().st_mtime)


def default_indexer():
    native = ROOT / "tmp/sysroots-components/x86_64/opkg-utils-native/usr/bin/opkg-make-index"
    return str(native) if native.is_file() else "opkg-make-index"


def publish(source, output, allowlist, manifest, indexer=None):
    allowlist = pathlib.Path(allowlist)
    manifest = pathlib.Path(manifest)
    source = pathlib.Path(source)
    output = pathlib.Path(output)
    allowed = load_allowlist(allowlist)
    installed = load_manifest(manifest)
    selected = select_packages(source, allowed)
    validate_packages(selected, allowed, installed)

    indexer = pathlib.Path(indexer) if indexer else pathlib.Path(default_indexer())
    env = os.environ.copy()
    if indexer.is_absolute() and indexer.parent.is_dir():
        env["PATH"] = str(indexer.parent) + os.pathsep + env.get("PATH", "")

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = pathlib.Path(tempfile.mkdtemp(prefix=".mp-apps-stage-", dir=output.parent))
    backup = output.with_name(output.name + ".previous")
    try:
        for arch in ARCHS:
            (stage / arch).mkdir()
        for arch, ipk, _ in selected:
            shutil.copy2(ipk, stage / arch / ipk.name)
        for arch in ARCHS:
            arch_dir = stage / arch
            subprocess.run(
                [str(indexer), "-p", "Packages", "--checksum", "sha256", "."],
                cwd=arch_dir,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            (arch_dir / "Packages.stamps").unlink(missing_ok=True)
            index = arch_dir / "Packages"
            (arch_dir / "Packages.gz").write_bytes(gzip.compress(index.read_bytes(), mtime=0))

        if backup.exists():
            raise PublisherError(f"refusing to overwrite existing backup: {backup}")
        restored = False
        if output.exists():
            os.replace(output, backup)
            try:
                os.replace(stage, output)
            except OSError:
                os.replace(backup, output)
                restored = True
                raise
        else:
            os.replace(stage, output)
        if not restored and backup.exists():
            shutil.rmtree(backup)
        return len(selected)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(ROOT / "tmp/deploy/ipk"))
    parser.add_argument("--output", default=None)
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--allowlist", default=str(ROOT / "scripts/mp-app-feed-allowlist.txt"))
    parser.add_argument("--indexer", default=None)
    args = parser.parse_args()
    source = pathlib.Path(args.source)
    output = pathlib.Path(args.output) if args.output else source / "mp-apps"
    manifest = args.manifest or find_manifest()
    try:
        count = publish(source, output, args.allowlist, manifest, args.indexer)
    except (PublisherError, OSError, subprocess.CalledProcessError) as error:
        print(f"MP app feed publish failed: {error}", file=sys.stderr)
        return 1
    print(f"published {count} MP application packages to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
