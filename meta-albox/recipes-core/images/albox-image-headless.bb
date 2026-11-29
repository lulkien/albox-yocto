SUMMARY = "Minimal Albox embedded Linux image"
LICENSE = "MIT"
require recipes-core/images/albox-image-common.inc

IMAGE_INSTALL:append = " dropbear openssh-ssh openssh-keygen dosfstools shadow"
IMAGE_FEATURES += "empty-root-password allow-empty-password allow-root-login package-management tools-debug dbg-pkgs"
