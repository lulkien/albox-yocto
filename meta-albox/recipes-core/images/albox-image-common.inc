inherit core-image

CORE_IMAGE_BASE_INSTALL = "packagegroup-core-boot"

IMAGE_INSTALL:append = " tzdata e2fsprogs-resize2fs init-ifupdown busybox-udhcpc ca-certificates wireless-regdb-static"
IMAGE_INSTALL:append:rpi = " kernel-modules"
IMAGE_INSTALL:append:solovox-z8pro = " firmware-aic8800"
IMAGE_INSTALL:append:solovox-z8pro = " grow-data"
IMAGE_INSTALL:append:solovox-z8pro = " albox-nftables"
