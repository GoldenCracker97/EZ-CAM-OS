#!/usr/bin/env bash
# Build the EZ-RTSP-OS installer ISO: out/ezcam-installer-<version>.iso
#
# Needs Docker; runs the build in a privileged Debian container.
# Behind a TLS-inspecting proxy, set HTTPS_PROXY and EZCAM_BUILD_CA=<proxy CA file>.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${EZCAM_IN_CONTAINER:-}" != 1 ]]; then
  version=$(git describe --tags --always --dirty 2>/dev/null || echo dev)
  version=${version/-dirty/-d}
  # The version becomes part of a partition label and of test versions ("-t1"), so keep it short.
  if [[ ! "$version" =~ ^[A-Za-z0-9._-]{1,22}$ ]]; then version=$(git rev-parse --short HEAD 2>/dev/null || echo dev); fi
  repo=${GITHUB_REPOSITORY:-$(git remote get-url origin 2>/dev/null | sed -E 's#^.*github\.com[:/]##; s#\.git$##')}
  scripts/fetch-mediamtx.sh
  install -D -m 0644 LICENSE os/system/mkosi.extra/usr/share/doc/ezcam/LICENSE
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
    -e EZCAM_IN_CONTAINER=1 -e EZCAM_VERSION="$version" -e EZCAM_REPO="${repo:-}" -e EZCAM_PROXY="$proxy" \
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
# What the box reports as its version, and where it looks for updates.
mkdir -p os/system/mkosi.extra/usr/lib/ezcam
printf '{"version": "%s", "repo": "%s"}\n' "$version" "${EZCAM_REPO:-GoldenCracker97/EZ-RTSP-OS}" \
  > os/system/mkosi.extra/usr/lib/ezcam/build.json
if [[ "${EZCAM_REUSE_SYSTEM:-0}" == 1 ]] && ls os/system/mkosi.output/*.raw >/dev/null 2>&1; then
  echo "    reusing existing system image (EZCAM_REUSE_SYSTEM=1)"
else
  rm -rf os/system/mkosi.output
  # Each version's boot file starts the system slot labelled with that version.
  (cd os/system && mkosi "${mkosi_args[@]}" --image-version "$version" \
     --kernel-command-line "root=PARTLABEL=ezcam-root-$version" -f build)
fi
image=$(ls os/system/mkosi.output/*.raw | head -1)
rm -rf build/payload
python3 scripts/split_image.py "$image" build/payload

echo "==> Update files"
# Name the boot file after the version, and publish it with the system image so
# a box can update itself: it downloads these two files and checks SHA256SUMS.
esp=build/payload/esp.raw
uki=$(mdir -b -i "$esp" ::/EFI/Linux | tr -d '\r' | grep -i '\.efi$' | head -1)
mren -i "$esp" "$uki" "ezcam_${version}.efi"
mkdir -p out
rm -f out/ezcam-root-*.raw.zst out/ezcam-uki-*.efi out/SHA256SUMS
mcopy -i "$esp" "::/EFI/Linux/ezcam_${version}.efi" "out/ezcam-uki-${version}.efi"
zstd -q -T0 -10 --rm build/payload/esp.raw
zstd -q -T0 -10 --rm build/payload/root.raw
cp build/payload/root.raw.zst "out/ezcam-root-${version}.raw.zst"
(cd out && sha256sum "ezcam-root-${version}.raw.zst" "ezcam-uki-${version}.efi" > SHA256SUMS)

# Two pretend newer versions for the VM test: the same system with its own boot file.
# "good" must be accepted; "bad" has its status page switched off, so the box must fall back.
base_cmdline=$(sed -n 's/^KernelCommandLine=//p' os/system/mkosi.conf)
rm -rf build/test-updates
for kind in good bad; do
  if [[ $kind == good ]]; then tv="${version}-t1"; extra=""; else tv="${version}-t2"; extra="systemd.mask=ezcam-web.service"; fi
  dir=build/test-updates/$kind
  mkdir -p "$dir"
  ln build/payload/root.raw.zst "$dir/ezcam-root-${tv}.raw.zst"
  printf 'ID=debian\nIMAGE_ID=ezcam-system\nIMAGE_VERSION=%s\nPRETTY_NAME="EZ-RTSP-OS %s"\n' "$tv" "$tv" > "$dir/os-release"
  ukify build --linux "$(ls os/system/mkosi.output/*.vmlinuz | head -1)" \
    --initrd "$(ls os/system/mkosi.output/*.initrd | head -1)" \
    --cmdline "root=PARTLABEL=ezcam-root-${tv} ${base_cmdline} ${extra}" \
    --os-release "@$dir/os-release" --output "$dir/ezcam-uki-${tv}.efi" >/dev/null
  rm "$dir/os-release"
  (cd "$dir" && sha256sum "ezcam-root-${tv}.raw.zst" "ezcam-uki-${tv}.efi" > SHA256SUMS && echo "$tv" > VERSION)
done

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

rm -f out/ezcam-installer-*.iso
out="out/ezcam-installer-${version}.iso"
cp build/installer/live-image-amd64.hybrid.iso "$out"
echo "==> Done: $out ($(du -h "$out" | cut -f1))"
