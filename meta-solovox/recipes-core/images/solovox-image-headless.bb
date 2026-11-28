SUMMARY = "Minimal Alpine-like Solovox Z8Pro image"
LICENSE = "MIT"
inherit core-image

# The generic extended group assumes a kernel built by kernel.bbclass and adds
# many per-module package recommendations. The prebuilt BSP is one monolithic
# package, so the image opts into only the core boot group and its explicit set.
CORE_IMAGE_BASE_INSTALL = "packagegroup-core-boot"
IMAGE_INSTALL:append = " dropbear openssh-ssh openssh-keygen opkg tzdata e2fsprogs-resize2fs dosfstools linux-solovox-bsp init-ifupdown busybox-udhcpc"
IMAGE_FEATURES += "package-management"
IMAGE_FSTYPES += "wic wic.gz tar.gz"
do_image_wic[depends] += "u-boot-solovox-bsp:do_deploy"
