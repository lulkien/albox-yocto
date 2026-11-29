SUMMARY = "Solovox DRM lease demonstration"
LICENSE = "CLOSED"

SRC_URI = "git://github.com/sg-project/sgc-examples.git;protocol=https;branch=main;name=examples;destsuffix=sgc-examples \
           git://github.com/sg-project/simple-graphics.git;protocol=https;branch=main;name=simple-graphics;destsuffix=simple-graphics"
SRC_URI += " file://0001-add-sgc-demo-slint.patch"
SRCREV_examples = "ad18d2da2f501d7515ba6c37637cc53df0259438"
SRCREV_simple-graphics = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be"
SRCREV_FORMAT = "examples_simple-graphics"

S = "${WORKDIR}/sgc-examples"
DEPENDS += "fontconfig pkgconfig-native mesa"
RDEPENDS:${PN} += "fontconfig"
CARGO_BUILD_FLAGS:append = " -p sgc-demo -p sgc-demo-slint"

inherit cargo cargo-update-recipe-crates

require sgc-examples-crates.inc

do_configure:append() {
    sed -i \
        -e 's#libsgc-rs = { git = "https://github.com/sg-project/simple-graphics", rev = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be" }#libsgc-rs = { path = "../../simple-graphics/crates/libsgc-rs" }#' \
        -e 's#simple-graphics-protocol = { git = "https://github.com/sg-project/simple-graphics", rev = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be" }#simple-graphics-protocol = { path = "../../simple-graphics/crates/protocol" }#' \
        ${S}/sgc-demo/Cargo.toml
    sed -i \
        -e 's#libsgc-rs = { git = "https://github.com/sg-project/simple-graphics", rev = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be" }#libsgc-rs = { path = "../../simple-graphics/crates/libsgc-rs" }#' \
        -e 's#simple-graphics-protocol = { git = "https://github.com/sg-project/simple-graphics", rev = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be" }#simple-graphics-protocol = { path = "../../simple-graphics/crates/protocol" }#' \
        ${S}/sgc-demo-slint/Cargo.toml
    sed -i '/^source = "git+https:\/\/github.com\/sg-project\/simple-graphics?/d' ${S}/Cargo.lock
}
python __anonymous() {
    postfuncs = (d.getVarFlag("do_configure", "postfuncs") or "").split()
    postfuncs.remove("cargo_common_do_patch_paths")
    d.setVarFlag("do_configure", "postfuncs", " ".join(postfuncs))
}

