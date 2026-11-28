SUMMARY = "Alpine-like Solovox Z8Pro image with Mesa graphics userspace"
LICENSE = "MIT"
require solovox-image-headless.bb

# The Rust daemon is skipped until its newer toolchain and crate checksum setup are added; see README.md.
IMAGE_INSTALL:append = " libgbm libegl-mesa libgles2-mesa mesa-megadriver libgcc ttf-dejavu-sans"
