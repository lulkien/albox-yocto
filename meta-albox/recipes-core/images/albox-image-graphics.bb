SUMMARY = "Albox embedded Linux image with graphics userspace"
LICENSE = "MIT"
require recipes-core/images/albox-image-headless.bb

IMAGE_INSTALL:append = " libgbm libegl-mesa libgles2-mesa mesa-megadriver libgcc ttf-dejavu-sans"
IMAGE_INSTALL:append:solovox-z8pro = " simple-graphics-controller sgc-examples"
