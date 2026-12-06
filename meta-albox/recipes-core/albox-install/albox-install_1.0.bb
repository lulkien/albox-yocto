SUMMARY = "User-space .ipk package manager for Albox user apps"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://LICENSE;md5=01edcebaebf0388288bbee3bd28a2456"

SRC_URI = "git://github.com/lulkien/albox-install.git;protocol=https;branch=main \
           "
SRCREV = "eed46b9542a4b44c8adc7128794ef3275e645cdb"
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
