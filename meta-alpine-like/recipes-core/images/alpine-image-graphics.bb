SUMMARY = "Alpine-like embedded Linux image with graphics userspace"
LICENSE = "MIT"
require recipes-core/images/alpine-image-headless.bb

IMAGE_INSTALL:append = " libgbm libegl-mesa libgles2-mesa mesa-megadriver libgcc ttf-dejavu-sans"
