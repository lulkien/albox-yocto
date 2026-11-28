SUMMARY = "Minimal Alpine-like embedded Linux image"
LICENSE = "MIT"
inherit core-image

# Use the core boot group because some board BSPs provide a monolithic kernel.
CORE_IMAGE_BASE_INSTALL = "packagegroup-core-boot"
IMAGE_INSTALL:append = " dropbear openssh-ssh openssh-keygen opkg tzdata e2fsprogs-resize2fs dosfstools init-ifupdown busybox-udhcpc"
IMAGE_INSTALL:append:rpi = " kernel-modules"
IMAGE_FEATURES += "package-management"
