SUMMARY = "Minimal Albox embedded Linux image"
LICENSE = "MIT"
inherit core-image

# Use the core boot group because some board BSPs provide a monolithic kernel.
CORE_IMAGE_BASE_INSTALL = "packagegroup-core-boot"
IMAGE_INSTALL:append = " dropbear openssh-ssh openssh-keygen opkg tzdata e2fsprogs-resize2fs dosfstools init-ifupdown busybox-udhcpc ca-certificates"
IMAGE_INSTALL:append = " shadow"
IMAGE_INSTALL:append = " wireless-regdb-static"
IMAGE_FEATURES += "empty-root-password allow-empty-password allow-root-login package-management"
IMAGE_INSTALL:append:rpi = " kernel-modules"
IMAGE_INSTALL:append:solovox-z8pro = " firmware-aic8800"
