SUMMARY = "User-space .ipk package manager for Albox user apps"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://LICENSE;md5=01edcebaebf0388288bbee3bd28a2456"

SRC_URI = "git://github.com/lulkien/albox-install.git;protocol=https;branch=main \
           file://0001-read-symlink-target-from-tar-header.patch \
           "
SRCREV = "7b054766926a7edbde9442aa9f77451ad174da6a"
S = "${WORKDIR}/git"

inherit cargo cargo-update-recipe-crates

require albox-install-crates.inc

CARGO_BUILD_TARGET = "aarch64-unknown-linux-musl"
do_configure:prepend() {
	export CARGO_BUILD_TARGET="${CARGO_BUILD_TARGET}"
}

do_compile:append() {
	unset CARGO_BUILD_TARGET
	bbnote "Running albox-install regression tests"
	cargo test --offline --manifest-path ${S}/Cargo.toml
}
