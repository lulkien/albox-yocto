PACKAGECONFIG:remove = "debug profile"
FLUTTER_ENGINE_PACKAGE = "flutter-engine-release"
# Poky musl's SONAME is libc.so rather than ld-musl-*/libc.musl-*, which trips meta-flutter's rule 3 regex.
FLUTTER_ENGINE_ABI_GATE = "0"
