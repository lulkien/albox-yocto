SUMMARY = "AIC8800D80 SDIO firmware"
LICENSE = "CLOSED"

COMPATIBLE_MACHINE = "^solovox-z8pro$"

SRC_URI_BASE = "https://raw.githubusercontent.com/gtxaspec/aic8800-wifi/a870f7f15170a5899bf0b98769896fd1a7d4bf1e/SDIO/driver_fw/fw/aic8800D80"

FIRMWARE_FILES = " \
    aic_userconfig_8800d80.txt \
    fmacfw_8800d80_h_u02.bin \
    fmacfw_8800d80_u02.bin \
    fmacfwbt_8800d80_h_u02.bin \
    fmacfwbt_8800d80_u02.bin \
    fw_adid_8800d80_u02.bin \
    fw_patch_8800d80_u02.bin \
    fw_patch_8800d80_u02_ext0.bin \
    fw_patch_table_8800d80_u02.bin \
    lmacfw_rf_8800d80_u02.bin \
"

SRC_URI = " \
    ${SRC_URI_BASE}/aic_userconfig_8800d80.txt;downloadfilename=aic_userconfig_8800d80.txt;sha256sum=995dbb9e4f2e7b19db838291f52be39af9ab673ad51b270c988216ccff1a720e \
    ${SRC_URI_BASE}/fmacfw_8800d80_h_u02.bin;downloadfilename=fmacfw_8800d80_h_u02.bin;sha256sum=a621a99277bb6dcec0b9bad885b596974d46251923a0910d8583e5d4c8b3fb78 \
    ${SRC_URI_BASE}/fmacfw_8800d80_u02.bin;downloadfilename=fmacfw_8800d80_u02.bin;sha256sum=17a9fb36a9d6535e12325f05bc95e1f7e87dd4477813c5cab549cb3ee37ced96 \
    ${SRC_URI_BASE}/fmacfwbt_8800d80_h_u02.bin;downloadfilename=fmacfwbt_8800d80_h_u02.bin;sha256sum=c49b80d127f243989f5bc163e07ff26bb3cb5e1d77e176261eea33704c4667aa \
    ${SRC_URI_BASE}/fmacfwbt_8800d80_u02.bin;downloadfilename=fmacfwbt_8800d80_u02.bin;sha256sum=407a02731a06abbc058d27fab06077694fa9a85ca9ffce89ae1cb01497ae2bbe \
    ${SRC_URI_BASE}/fw_adid_8800d80_u02.bin;downloadfilename=fw_adid_8800d80_u02.bin;sha256sum=a526cbd02fcdc495f049f3ad6b5933cb08cd984b16790c716a060d582fee1a56 \
    ${SRC_URI_BASE}/fw_patch_8800d80_u02.bin;downloadfilename=fw_patch_8800d80_u02.bin;sha256sum=8249567fdeb544e963fd4579bcff52e623c02a06b4392aecb1e2662b11392903 \
    ${SRC_URI_BASE}/fw_patch_8800d80_u02_ext0.bin;downloadfilename=fw_patch_8800d80_u02_ext0.bin;sha256sum=b463647ae1f4aaac8ab72b5af24137c02da844aba0eced0668eb09eec2d5b14a \
    ${SRC_URI_BASE}/fw_patch_table_8800d80_u02.bin;downloadfilename=fw_patch_table_8800d80_u02.bin;sha256sum=fc1cb49136b840ec60f18d363ccd82621ef0f462db71cf8bc670b85525e2eaa8 \
    ${SRC_URI_BASE}/lmacfw_rf_8800d80_u02.bin;downloadfilename=lmacfw_rf_8800d80_u02.bin;sha256sum=b02db878f1d232923033c64ee71421be20d2c955076ac30f50edbab263603fa2 \
"

do_install() {
    install -d ${D}${nonarch_base_libdir}/firmware/aic8800_sdio
    for f in ${FIRMWARE_FILES}; do
        install -m 0644 ${WORKDIR}/$f ${D}${nonarch_base_libdir}/firmware/aic8800_sdio/
    done
}

FILES:${PN} = "${nonarch_base_libdir}/firmware/aic8800_sdio"
