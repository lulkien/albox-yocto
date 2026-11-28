SUMMARY = "Solovox display and input lease service"
LICENSE = "Unlicense"
SRC_URI = "git://github.com/sgc-project/simple-graphics-controller.git;protocol=https;branch=master;name=controller \
           git://github.com/sgc-project/simple-graphics-protocol.git;protocol=https;branch=master;name=protocol;destsuffix=git/simple-graphics-protocol"
SRCREV_controller = "8a4562a02b7fd3b5a9595e1cbf68b3a8f6a27a02"
SRCREV_protocol = "2ed4c588a7e8a9113fa6e0830b3c54af4e747f5c"
SRCREV_FORMAT = "controller_protocol"
S = "${WORKDIR}/git"

# Enable after adding meta-lts-mixins (scarthgap/rust) and generating the
# Cargo.lock include with cargo-update-recipe-crates.
SKIP_RECIPE[simple-graphics-controller] = "Requires newer Rust and generated crate checksums"
