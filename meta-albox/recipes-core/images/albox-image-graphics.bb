SUMMARY = "Albox embedded Linux image with graphics userspace"
LICENSE = "MIT"
require recipes-core/images/albox-image-headless.bb
require recipes-core/images/albox-image-graphics-common.inc

IMAGE_INSTALL:append = " glmark2"
IMAGE_INSTALL:append:solovox-z8pro = " sgc-examples"
