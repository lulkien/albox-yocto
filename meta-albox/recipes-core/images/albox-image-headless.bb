SUMMARY = "Minimal Albox embedded Linux image"
LICENSE = "MIT"
require recipes-core/images/albox-image-common.inc

IMAGE_INSTALL:append = " dropbear openssh-ssh openssh-keygen dosfstools shadow rsync"
IMAGE_FEATURES += "read-only-rootfs empty-root-password allow-empty-password allow-root-login package-management tools-debug dbg-pkgs"
ROOTFS_RO_UNNEEDED = ""

albox_nonmp_read_only_rootfs() {
    # Solovox graphics uses the shared early-init overlay; this direct-root
    # policy remains for headless and Raspberry Pi images.
    if [ "${MACHINE:-}" = solovox-z8pro ] && [ "${ALBOX_BOOT_PROFILE:-}" = dev ]; then
        return
    fi
    root="${IMAGE_ROOTFS}"
    inittab="$root/etc/inittab"
    fstab="$root/etc/fstab"
    dropbear_default="$root/etc/default/dropbear"
    rcs_default="$root/etc/default/rcS"

    if [ ! -f "$inittab" ] || ! grep -Fqx '::sysinit:/bin/mount -o remount,ro /' "$inittab"; then
        bbfatal "albox_nonmp_read_only_rootfs: expected '::sysinit:/bin/mount -o remount,ro /' in $inittab"
    fi

    if [ ! -f "$fstab" ]; then
        bbfatal "albox_nonmp_read_only_rootfs: missing $fstab"
    fi
    awk '
        /^[[:space:]]*#/ { print; next }
        NF >= 6 && $2 == "/" {
            root_seen++
            if ($4 !~ /(^|,)ro(,|$)/) {
                if ($4 == "defaults") {
                    $4 = "ro"
                } else {
                    $4 = "ro," $4
                }
            }
            $6 = 0
        }
        NF >= 2 && $2 == "/tmp" { tmp_seen = 1 }
        { print }
        END {
            if (root_seen != 1) {
                exit 1
            }
            if (!tmp_seen) {
                print "tmpfs /tmp tmpfs mode=1777,nodev,nosuid 0 0"
            }
        }
    ' "$fstab" > "$fstab.tmp" || bbfatal "albox_nonmp_read_only_rootfs: invalid / entry in $fstab"
    mv "$fstab.tmp" "$fstab"

    install -d "$root/run"
    ln -snf /run/resolv.conf "$root/etc/resolv.conf"

    if [ -f "$dropbear_default" ]; then
        if grep -Eq '^DROPBEAR_RSAKEY_DIR=' "$dropbear_default"; then
            sed -i 's|^DROPBEAR_RSAKEY_DIR=.*|DROPBEAR_RSAKEY_DIR=/run/dropbear|' "$dropbear_default"
        else
            printf '\nDROPBEAR_RSAKEY_DIR=/run/dropbear\n' >> "$dropbear_default"
        fi
    else
        install -d "$root/etc/default"
        printf 'DROPBEAR_RSAKEY_DIR=/run/dropbear\n' > "$dropbear_default"
    fi

    if [ -f "$rcs_default" ]; then
        if grep -Eq '^ROOTFS_READ_ONLY=' "$rcs_default"; then
            sed -i 's|^ROOTFS_READ_ONLY=.*|ROOTFS_READ_ONLY=yes|' "$rcs_default"
        else
            printf '\nROOTFS_READ_ONLY=yes\n' >> "$rcs_default"
        fi
    fi
}

ALBOX_NONMP_READ_ONLY_POSTPROCESS = "${@'albox_nonmp_read_only_rootfs;' if not (d.getVar('MACHINE') == 'solovox-z8pro' and d.getVar('ALBOX_BOOT_PROFILE') == 'dev') else ''}"
ROOTFS_POSTPROCESS_COMMAND:append = " ${ALBOX_NONMP_READ_ONLY_POSTPROCESS}"
