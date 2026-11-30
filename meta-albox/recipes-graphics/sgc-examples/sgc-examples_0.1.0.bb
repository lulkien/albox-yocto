SUMMARY = "Solovox DRM lease demonstration"
LICENSE = "CLOSED"

SRC_URI = "git://git@github.com/sg-project/sgc-examples.git;protocol=ssh;branch=main;name=examples;destsuffix=sgc-examples \
           git://github.com/sg-project/simple-graphics.git;protocol=https;branch=main;name=simple-graphics;destsuffix=simple-graphics"
SRCREV_examples = "706900ec3ef8581513c8167a4f81e888c9febce3"
SRCREV_simple-graphics = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be"
SRCREV_FORMAT = "examples_simple-graphics"

S = "${WORKDIR}/sgc-examples"
DEPENDS += "fontconfig pkgconfig-native mesa"
RDEPENDS:${PN} += "fontconfig"
CARGO_BUILD_FLAGS:append = " -p sgc-demo -p sgc-demo-slint"

inherit cargo cargo-update-recipe-crates

require sgc-examples-crates.inc

do_configure:append() {
    for manifest in ${S}/sgc-demo/Cargo.toml ${S}/sgc-demo-slint/Cargo.toml; do
        sed -i \
            -e 's#libsgc-rs = { git = "https://github.com/sg-project/simple-graphics", rev = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be" }#libsgc-rs = { path = "../../simple-graphics/crates/libsgc-rs" }#' \
            -e 's#simple-graphics-protocol = { git = "https://github.com/sg-project/simple-graphics", rev = "ee2e6355b146ad18ecb3b7a9541d4e62b291f6be" }#simple-graphics-protocol = { path = "../../simple-graphics/crates/protocol" }#' \
            "$manifest"
    done
    sed -i '/^source = "git+https:\/\/github.com\/sg-project\/simple-graphics?/d' ${S}/Cargo.lock
}
python __anonymous() {
    postfuncs = (d.getVarFlag("do_configure", "postfuncs") or "").split()
    postfuncs.remove("cargo_common_do_patch_paths")
    d.setVarFlag("do_configure", "postfuncs", " ".join(postfuncs))
}

