#!/usr/bin/env bash
# Build the EZ-RTSP-OS installer ISO: out/ezcam-installer-<version>.iso
#
# Needs Docker; runs the build in a privileged Debian container.
# Behind a TLS-inspecting proxy, set HTTPS_PROXY and EZCAM_BUILD_CA=<proxy CA file>.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${EZCAM_IN_CONTAINER:-}" != 1 ]]; then
  version=$(git describe --tags --always --dirty 2>/dev/null || echo dev)
  scripts/fetch-mediamtx.sh
  run_args=(); build_args=(); proxy=0
  rm -f docker/extra-ca/*.crt
  if [[ -n "${EZCAM_BUILD_CA:-}" ]]; then
    proxy=1
    proxy_url="${HTTPS_PROXY:-${https_proxy:-}}"
    cp "$EZCAM_BUILD_CA" docker/extra-ca/build-proxy.crt
    run_args=(--network host -e "https_proxy=$proxy_url")
    build_args=(--network host --build-arg "https_proxy=$proxy_url")
  fi
  docker build "${build_args[@]}" -t ezcam-build docker/
  exec docker run --rm --privileged "${run_args[@]}" \
    -e EZCAM_IN_CONTAINER=1 -e EZCAM_VERSION="$version" -e EZCAM_PROXY="$proxy" \
    -e EZCAM_REUSE_SYSTEM="${EZCAM_REUSE_SYSTEM:-0}" \
    -v "$PWD":/src -w /src ezcam-build scripts/build.sh
fi

version=${EZCAM_VERSION:-dev}
proxy_ca=/usr/local/share/ca-certificates/build-proxy.crt
echo "==> Building EZ-RTSP-OS $version"

echo "==> System image (mkosi)"
mkosi_args=()
if [[ "${EZCAM_PROXY:-0}" == 1 ]]; then
  mkosi_args=(--sandbox-tree=/src/docker/proxy-sandbox --proxy-url="$https_proxy" --proxy-peer-certificate="$proxy_ca")
fi
if [[ "${EZCAM_REUSE_SYSTEM:-0}" == 1 && -f os/system/mkosi.output/ezcam-system.raw ]]; then
  echo "    reusing existing system image (EZCAM_REUSE_SYSTEM=1)"
else
  (cd os/system && mkosi "${mkosi_args[@]}" -f build)
fi
rm -rf build/payload
python3 scripts/split_image.py os/system/mkosi.output/ezcam-system.raw build/payload
zstd -q -T0 -10 --rm build/payload/esp.raw
zstd -q -T0 -10 --rm build/payload/root.raw

echo "==> Installer ISO (live-build)"
rm -rf build/installer
cp -a os/installer build/installer
pkg=build/installer/config/includes.chroot/usr/lib/python3/dist-packages
mkdir -p "$pkg" build/installer/config/includes.binary/ezcam
cp -a src/ezcam "$pkg/"
find "$pkg" -name __pycache__ -prune -exec rm -rf {} +
cp build/payload/esp.raw.zst build/payload/root.raw.zst build/installer/config/includes.binary/ezcam/
echo "$version" > build/installer/config/includes.binary/ezcam/VERSION
if [[ "${EZCAM_PROXY:-0}" == 1 ]]; then
  # Fetch over HTTPS through the proxy and trust its CA while building; the CA is removed again at the end.
  sed -i 's|http://deb.debian.org|https://deb.debian.org|g' build/installer/auto/config
  before=build/installer/config/includes.chroot_before_packages
  mkdir -p "$before/usr/local/share/ca-certificates" "$before/etc/apt/apt.conf.d"
  cp "$proxy_ca" "$before/usr/local/share/ca-certificates/"
  printf 'Acquire::https::Proxy "%s";\nAcquire::https::CaInfo "%s";\n' "$https_proxy" "$proxy_ca" \
    > "$before/etc/apt/apt.conf.d/99build-proxy"
  printf '#!/bin/sh\nrm -f %s /etc/apt/apt.conf.d/99build-proxy\nupdate-ca-certificates --fresh >/dev/null 2>&1 || true\n' "$proxy_ca" \
    > build/installer/config/hooks/normal/9999-remove-build-proxy-ca.hook.chroot
  chmod +x build/installer/config/hooks/normal/9999-remove-build-proxy-ca.hook.chroot
fi
(cd build/installer && lb config && lb build)
if [[ "${EZCAM_PROXY:-0}" == 1 ]] && [[ -d build/installer/chroot ]] && \
   ls build/installer/chroot/usr/local/share/ca-certificates/build-proxy.crt >/dev/null 2>&1; then
  echo "build proxy CA leaked into the installer image" >&2; exit 1
fi

mkdir -p out
out="out/ezcam-installer-${version}.iso"
cp build/installer/live-image-amd64.hybrid.iso "$out"
echo "==> Done: $out ($(du -h "$out" | cut -f1))"
