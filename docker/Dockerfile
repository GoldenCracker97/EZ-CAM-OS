# Build environment for EZ-RTSP-OS images.
FROM debian:trixie
# Optional: extra CA certificates for building behind a TLS-inspecting proxy
# (scripts/build.sh puts them here when EZCAM_BUILD_CA is set; normally empty).
COPY extra-ca/ /tmp/extra-ca/
RUN set -e; \
    if ls /tmp/extra-ca/*.crt >/dev/null 2>&1; then \
      cat /tmp/extra-ca/*.crt > /tmp/extra-ca.pem; \
      echo 'Acquire::https::CaInfo "/tmp/extra-ca.pem";' > /etc/apt/apt.conf.d/99extra-ca; \
      sed -i 's|http://|https://|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      mkosi systemd systemd-container systemd-repart systemd-ukify systemd-boot-efi \
      erofs-utils dosfstools mtools fdisk util-linux e2fsprogs \
      live-build debootstrap xorriso squashfs-tools isolinux syslinux-common grub-efi-amd64-bin grub-efi-ia32-bin grub-pc-bin \
      dctrl-tools grub-common fonts-dejavu-core librsvg2-bin bzip2 apt-utils \
      python3 git ca-certificates curl cpio zstd kmod rsync; \
    if ls /tmp/extra-ca/*.crt >/dev/null 2>&1; then \
      cp /tmp/extra-ca/*.crt /usr/local/share/ca-certificates/ && update-ca-certificates; \
      rm /etc/apt/apt.conf.d/99extra-ca; \
    fi; \
    rm -rf /var/lib/apt/lists/* /tmp/extra-ca /tmp/extra-ca.pem
