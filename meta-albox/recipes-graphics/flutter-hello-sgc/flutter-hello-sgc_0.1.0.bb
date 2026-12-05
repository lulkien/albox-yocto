SUMMARY = "Minimal offline Flutter counter app for SGC DRM verification"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://LICENSE;md5=af86619e870e058889bf0ed61d87e410"

SRC_URI = " \
    file://LICENSE \
    file://pubspec.yaml \
    file://pubspec.lock \
    file://lib/main.dart \
"

S = "${WORKDIR}"

PUBSPEC_APPNAME = "flutter_hello_sgc"

inherit flutter-app
