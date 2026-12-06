#!/usr/bin/env python3
"""MP application feed publisher and opkg install preflight checks."""

import gzip
import importlib.util
import io
import os
import pathlib
import subprocess
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRATCH = pathlib.Path("/tmp/agentboard/scratch")
SPEC = importlib.util.spec_from_file_location("publish_mp_app_feed", ROOT / "scripts/publish-mp-app-feed.py")
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)

OVERLAY_MOUNTS = (
    "overlay / overlay rw,lowerdir=/lower,upperdir=/upper,workdir=/work 0 0\n"
    "/dev/root /mnt/albox-lower ext4 ro,relatime 0 0\n"
)
PLAIN_RO_MOUNTS = "/dev/root / ext4 ro,relatime 0 0\n"
OVERLAY_RO_MOUNTS = (
    "overlay / overlay ro,lowerdir=/lower,upperdir=/upper,workdir=/work 0 0\n"
    "/dev/root /mnt/albox-lower ext4 ro,relatime 0 0\n"
)
NO_LOWER_MOUNTS = "overlay / overlay rw,lowerdir=/lower,upperdir=/upper,workdir=/work 0 0\n"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def tar_bytes(members):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.GNU_FORMAT) as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def ar_member(name, payload):
    header = (
        f"{name:<16}{'0':<12}{'0':<6}{'0':<6}{'100644':<8}{len(payload):<10}`\n"
    ).encode()
    return header + payload + (b"\n" if len(payload) % 2 else b"")


def make_ipk(path, name, version, arch, depends=""):
    control = (
        f"Package: {name}\n"
        f"Version: {version}\n"
        f"Architecture: {arch}\n"
        "Maintainer: T615\n"
    )
    if depends:
        control += f"Depends: {depends}\n"
    control += "Description: MP feed test package\n"
    payload = (
        b"!<arch>\n"
        + ar_member("debian-binary", b"2.0\n")
        + ar_member("control.tar.gz", tar_bytes({"control": control.encode()}))
        + ar_member("data.tar.gz", tar_bytes({f"./usr/bin/{name}": b"#!/bin/sh\n"}))
    )
    path.write_bytes(payload)


def expect_failure(source, output, allowlist, manifest, message):
    try:
        publisher.publish(source, output, allowlist, manifest)
    except publisher.PublisherError as error:
        return str(error)
    raise AssertionError(f"{message}: publisher accepted the feed")


def check_publisher():
    with tempfile.TemporaryDirectory(prefix="mp-app-feed-", dir=SCRATCH) as tmp:
        base = pathlib.Path(tmp)
        source = base / "source"
        for arch in publisher.ARCHS:
            (source / arch).mkdir(parents=True)
        make_ipk(source / "all" / "mp-app-allowed_1.0_all.ipk", "mp-app-allowed", "1.0", "all")
        make_ipk(source / "all" / "mp-app-bad_1.0_all.ipk", "mp-app-bad", "1.0", "all", "missing-lib")
        make_ipk(source / "all" / "busybox_1.0_all.ipk", "busybox", "1.0", "all")

        allowlist = base / "apps.txt"
        allowlist.write_text("mp-app-allowed\n")
        manifest = base / "manifest"
        manifest.write_text("mp-app-helper\t1.0\n")
        output = base / "mp-apps"

        count = publisher.publish(source, output, allowlist, manifest)
        require(count == 1, f"published {count} packages, expected 1")
        index = (output / "all" / "Packages").read_bytes()
        compressed = (output / "all" / "Packages.gz").read_bytes()
        require(b"Package: mp-app-allowed" in index, "allowed app missing from index")
        require(b"busybox" not in index and b"mp-app-bad" not in index, "protected/bad app indexed")
        require(gzip.decompress(compressed) == index, "Packages.gz does not match Packages")

        protected = base / "protected.txt"
        protected.write_text("busybox\n")
        error = expect_failure(source, output, protected, manifest, "protected package")
        require("protected package" in error, f"unexpected protected rejection: {error}")

        unsatisfied = base / "unsatisfied.txt"
        unsatisfied.write_text("mp-app-bad\n")
        error = expect_failure(source, output, unsatisfied, manifest, "unsatisfied dependency")
        require("dependency missing-lib" in error, f"unexpected dependency rejection: {error}")

        require((output / "all" / "Packages").read_bytes() == index, "failed publish changed prior index")
        require((output / "all" / "Packages.gz").read_bytes() == compressed, "failed publish changed prior gzip")
        print("publisher: allowed app indexed; protected and unsatisfied apps refused without changing prior index")


def run_wrapper_case(wrapper_text, arguments, mount_text):
    with tempfile.TemporaryDirectory(prefix="mp-opkg-mutation-", dir=SCRATCH) as tmp:
        base = pathlib.Path(tmp)
        bin_dir = base / "bin"
        bin_dir.mkdir()
        df_stub = bin_dir / "df"
        df_stub.write_text(
            "#!/bin/sh\n"
            'echo "Filesystem 1K-blocks Used Available Use% Mounted on"\n'
            'echo "root 1000 100 ${MP_FREE_BLOCKS} 1% /"\n'
        )
        (bin_dir / "stat").write_text('#!/bin/sh\necho "$MP_FREE_INODES"\n')
        real = bin_dir / "real-opkg"
        real.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$MP_OPKG_MARKER"\n')
        for path in (df_stub, bin_dir / "stat", real):
            path.chmod(0o755)
        wrapper = base / "opkg"
        wrapper.write_text(wrapper_text)
        wrapper.chmod(0o755)
        mounts = base / "mounts"
        marker = base / "marker"
        env = os.environ.copy()
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
        env["ALBOX_MP_OPKG_REAL"] = str(real)
        env["ALBOX_MP_OPKG_MOUNTS"] = str(mounts)
        env["MP_OPKG_MARKER"] = str(marker)
        env["MP_FREE_BLOCKS"] = "102400"
        env["MP_FREE_INODES"] = "1000"

        mounts.write_text(mount_text)
        marker.write_text("")
        result = subprocess.run(
            [str(wrapper)] + arguments, env=env, capture_output=True, text=True
        )
        return result, marker.read_text()


def mutation_killed(label, original, checks):
    for mutation, check in checks:
        assert mutation[0] in original, f"mutation target missing: {mutation[0]}"
        try:
            check(original.replace(*mutation, 1))
        except AssertionError:
            continue
        raise AssertionError(f"mutation survived: {label}")
    print(f"PASS mutation killed: {label}")


def check_preflight():
    common = (ROOT / "meta-albox/recipes-core/images/albox-image-common.inc").read_text()
    source = ROOT / "meta-albox/recipes-core/images/files/albox-mp-opkg"
    require("albox_mp_install_opkg_guard" in common, "shared image include does not install the opkg guard")
    require("ALBOX_OVERLAY_ENABLED" in common, "opkg guard is not gated by the overlay profile")
    require(source.is_file(), f"MP opkg wrapper missing at {source}")
    wrapper_text = source.read_text()
    require(
        "df -P /" in wrapper_text
        and "blocks * 1024" in wrapper_text
        and "stat -f -c %f /" in wrapper_text,
        "preflight lacks byte or inode checks",
    )
    require("use albox-install" in wrapper_text, "overlay refusal does not point to albox-install")

    with tempfile.TemporaryDirectory(prefix="mp-opkg-preflight-", dir=SCRATCH) as tmp:
        base = pathlib.Path(tmp)
        bin_dir = base / "bin"
        bin_dir.mkdir()
        df_stub = bin_dir / "df"
        df_stub.write_text(
            "#!/bin/sh\n"
            'echo "Filesystem 1K-blocks Used Available Use% Mounted on"\n'
            'echo "root 1000 100 ${MP_FREE_BLOCKS} 1% /"\n'
        )
        stat_stub = bin_dir / "stat"
        stat_stub.write_text('#!/bin/sh\necho "$MP_FREE_INODES"\n')
        real = bin_dir / "real-opkg"
        real.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$MP_OPKG_MARKER"\n')
        for path in (df_stub, stat_stub, real):
            path.chmod(0o755)

        wrapper = base / "opkg"
        wrapper.write_bytes(source.read_bytes())
        wrapper.chmod(0o755)

        mounts = base / "mounts"
        marker = base / "marker"
        env = os.environ.copy()
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
        env["ALBOX_MP_OPKG_REAL"] = str(real)
        env["ALBOX_MP_OPKG_MOUNTS"] = str(mounts)
        env["MP_OPKG_MARKER"] = str(marker)
        env["MP_FREE_BLOCKS"] = "102400"
        env["MP_FREE_INODES"] = "1000"

        def run(arguments, mount_text, free_blocks=None, free_inodes=None):
            mounts.write_text(mount_text)
            marker.write_text("")
            if free_blocks is not None:
                env["MP_FREE_BLOCKS"] = str(free_blocks)
            if free_inodes is not None:
                env["MP_FREE_INODES"] = str(free_inodes)
            result = subprocess.run([str(wrapper)] + arguments, env=env, capture_output=True, text=True)
            return result, marker.read_text()

        for profile_mounts in (OVERLAY_MOUNTS, PLAIN_RO_MOUNTS):
            for query in (["list"], ["info", "busybox"], ["find", "busybox"]):
                result, invoked = run(query, profile_mounts)
                require(result.returncode == 0 and invoked == " ".join(query) + "\n",
                        f"read-only query blocked: {query}: {result.stderr}")

        result, invoked = run(["install", "boundary"], OVERLAY_MOUNTS, 16384, 1000)
        require(result.returncode != 0 and invoked == "", "overlay install was accepted")
        require("use albox-install" in result.stderr, f"wrong overlay refusal: {result.stderr}")

        rw_root = "/dev/root / ext4 rw,relatime 0 0\n"
        result, invoked = run(["install", "boundary"], rw_root, 16384, 1000)
        require(result.returncode == 0 and invoked == "install boundary\n",
                f"16 MiB boundary install refused: {result.stderr}")
        result, invoked = run(["install", "boundary"], rw_root, 16383, 1000)
        require(result.returncode != 0 and "free bytes" in result.stderr and invoked == "",
                "install accepted 1 KiB below the 16 MiB threshold")
        result, invoked = run(["install", "boundary"], rw_root, 102400, 127)
        require(result.returncode != 0 and "free inodes" in result.stderr and invoked == "",
                "install accepted below the inode threshold")

        for arguments, mount_text, expected in (
            (["install", "app"], OVERLAY_RO_MOUNTS, "not writable"),
            (["remove", "app"], OVERLAY_MOUNTS, "use albox-install"),
            (["-f", "--force-depends", "install", "app"], OVERLAY_MOUNTS, "use albox-install"),
            (["upgrade"], PLAIN_RO_MOUNTS, "not writable"),
            (["update"], OVERLAY_MOUNTS, "use albox-install"),
        ):
            result, invoked = run(arguments, mount_text)
            require(result.returncode != 0 and invoked == "", f"mutation accepted: {arguments}")
            require(expected in result.stderr, f"wrong refusal for {arguments}: {result.stderr}")
        print("rw-only regression: queries allowed; overlay mutations refused; ro lower mutations refused")


def check_opkg_mutations():
    source = ROOT / "meta-albox/recipes-core/images/files/albox-mp-opkg"
    original = source.read_text()

    def overlay_allows_install(text):
        result, invoked = run_wrapper_case(text, ["install", "app"], OVERLAY_MOUNTS)
        require(result.returncode != 0 and invoked == "", "overlay mutation guard was mutated away")

    def rw_accepts_no_space(text):
        result, invoked = run_wrapper_case(text, ["install", "app"], "/dev/root / ext4 rw,relatime 0 0\n")
        require(result.returncode != 0 and invoked == "", "free-space check was mutated away")

    def read_query_blocked(text):
        result, invoked = run_wrapper_case(text, ["list"], PLAIN_RO_MOUNTS)
        require(result.returncode == 0 and invoked == "list\n", "read-only query allowlist was mutated away")

    mutation_killed("opkg overlay mutation guard", original, [
        (('[ "$root_fs" != overlay ] || fail "${subcommand:-mutation}" "overlay root is read-only; use albox-install for user apps"\n[ "$root_fs" = ext4 ] || fail "${subcommand:-mutation}" "unexpected root filesystem $root_fs"',
          ':'), overlay_allows_install),
    ])
    mutation_killed("opkg free-space check", original, [
        (('[ "$bytes" -ge 16777216 ] || fail "${subcommand:-mutation}" "only $bytes free bytes on / (need 16777216)"',
          ':'), rw_accepts_no_space),
    ])
    mutation_killed("opkg read-only query allowlist", original, [
        (('if is_readonly_cmd "$subcommand"; then\n\texec "$real" "$@"\nfi',
          'if false; then\n\texec "$real" "$@"\nfi'), read_query_blocked),
    ])


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    check_publisher()
    check_preflight()
    check_opkg_mutations()
    print("PASS MP opkg preflight: mutations need genuinely rw root; queries allowed on ro/overlay", flush=True)


if __name__ == "__main__":
    main()
