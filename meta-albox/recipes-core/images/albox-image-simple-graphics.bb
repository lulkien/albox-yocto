SUMMARY = "Albox embedded Linux image with graphics userspace"
LICENSE = "MIT"
require recipes-core/images/albox-image-headless.bb
require recipes-core/images/albox-image-simple-graphics-common.inc

ALBOX_BOOT_PROFILE:solovox-z8pro = "dev"
IMAGE_FEATURES:remove:solovox-z8pro = "read-only-rootfs"

IMAGE_INSTALL:append = " glmark2"
IMAGE_INSTALL:append:solovox-z8pro = " sgc-examples"
