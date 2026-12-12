SUMMARY = "Albox Wayland compositor proof-of-concept image"
LICENSE = "MIT"
require recipes-core/images/albox-image-headless.bb

ALBOX_BOOT_PROFILE:solovox-z8pro = "dev"
IMAGE_FEATURES:remove:solovox-z8pro = "read-only-rootfs"

IMAGE_INSTALL:append = " seatd wayland wayland-utils libinput libdrm libgbm mesa-megadriver libegl-mesa libgles2-mesa libxkbcommon xkeyboard-config ir-keytable solovox-ir-keymap albox-compositor"
