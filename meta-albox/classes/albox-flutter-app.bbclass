# T663: install Flutter bundles into the shared Albox app layout. The upstream
# flutter-app.inc do_install (meta-flutter/conf/include/flutter-app.inc:51-98)
# installs each runtime mode into FLUTTER_INSTALL_DIR; this override puts the
# configured mode under ${ALBOX_APP_DIR} and symlinks shared engine artifacts.

inherit flutter-app albox-app

ALBOX_FLUTTER_RUNNER ?= "flutter-drm-sgc-backend"
ALBOX_FLUTTER_RUNNER_PKG ?= "flutter-drm-sgc-backend"
ALBOX_APP_COMMAND = "${ALBOX_FLUTTER_RUNNER} -b ${ALBOX_APP_DIR}"

RDEPENDS:${PN} += "${ALBOX_FLUTTER_RUNNER_PKG}"

do_install() {
    FLUTTER_RUNTIME_MODES_FOUND="$(ls ${STAGING_DIR_TARGET}${datadir}/flutter/${FLUTTER_SDK_VERSION})"
    FLUTTER_RUNTIME_MODE=""
    for MODE in $FLUTTER_RUNTIME_MODES_FOUND; do
        if echo "${FLUTTER_APP_RUNTIME_MODES}" | grep -qw "$MODE"; then
            if [ -n "$FLUTTER_RUNTIME_MODE" ]; then
                bbfatal "multiple Flutter runtime modes configured: ${FLUTTER_APP_RUNTIME_MODES}"
            fi
            FLUTTER_RUNTIME_MODE="$MODE"
        fi
    done
    if [ -z "$FLUTTER_RUNTIME_MODE" ]; then
        bbfatal "no configured Flutter runtime mode found in ${FLUTTER_APP_RUNTIME_MODES}"
    fi

    bbnote "[${FLUTTER_RUNTIME_MODE}] Flutter Bundle: installing to ${ALBOX_APP_DIR}"
    install -d "${D}${ALBOX_APP_DIR}/data/flutter_assets" "${D}${ALBOX_APP_DIR}/lib"

    if [ -n "${APP_CONFIG}" ]; then
        install -m 0644 "${WORKDIR}/${APP_CONFIG}" "${D}${ALBOX_APP_DIR}/config.toml"
    fi

    cp -r "${S}/${FLUTTER_APPLICATION_PATH}/build/flutter_assets/." \
        "${D}${ALBOX_APP_DIR}/data/flutter_assets/"
    if [ "$FLUTTER_RUNTIME_MODE" = "release" ] || [ "$FLUTTER_RUNTIME_MODE" = "profile" ]; then
        cp "${S}/${FLUTTER_APPLICATION_PATH}/libapp.so" "${D}${ALBOX_APP_DIR}/lib/"
    fi

    ln -sfr "${D}${datadir}/flutter/${FLUTTER_SDK_VERSION}/${FLUTTER_RUNTIME_MODE}/data/icudtl.dat" \
        "${D}${ALBOX_APP_DIR}/data/icudtl.dat"
    ln -sfr "${D}${datadir}/flutter/${FLUTTER_SDK_VERSION}/${FLUTTER_RUNTIME_MODE}/lib/libflutter_engine.so" \
        "${D}${ALBOX_APP_DIR}/lib/libflutter_engine.so"
}
