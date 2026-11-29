SUMMARY = "Albox embedded Linux graphics image for mass production"
LICENSE = "MIT"
require recipes-core/images/albox-image-common.inc
require recipes-core/images/albox-image-graphics-common.inc

IMAGE_INSTALL:append:solovox-z8pro = " sgc-examples"
IMAGE_FEATURES += "package-management"
