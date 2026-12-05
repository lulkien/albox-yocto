SUMMARY = "Solovox boot firewall policy"
LICENSE = "CLOSED"

SRC_URI = "file://nftables file://nftables.conf"

RDEPENDS:${PN} = "nftables"
CONFFILES:${PN} = "${sysconfdir}/nftables.conf"
FILES:${PN} = "${sysconfdir}/nftables.conf ${sysconfdir}/init.d/nftables ${sysconfdir}/rcS.d/S35nftables"

do_install() {
    install -d ${D}${sysconfdir}/init.d ${D}${sysconfdir}/rcS.d
    install -m 0755 ${WORKDIR}/nftables ${D}${sysconfdir}/init.d/nftables
    install -m 0644 ${WORKDIR}/nftables.conf ${D}${sysconfdir}/nftables.conf
    ln -s ../init.d/nftables ${D}${sysconfdir}/rcS.d/S35nftables
}
