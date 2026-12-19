#!/usr/bin/env bash
# Download the pinned MediaMTX release and check its checksum.
set -euo pipefail
cd "$(dirname "$0")/.."
source <(grep -E '^(version|sha256)=' os/mediamtx.version)
dest=os/system/mkosi.extra/usr/local/bin/mediamtx
if [[ -x "$dest" ]] && [[ -f "$dest.version" ]] && [[ "$(cat "$dest.version")" == "$version" ]]; then
  echo "MediaMTX $version already present"; exit 0
fi
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
url="https://github.com/bluenviron/mediamtx/releases/download/${version}/mediamtx_${version}_linux_amd64.tar.gz"
curl -fsSL -o "$tmp/mediamtx.tar.gz" "$url"
echo "${sha256}  $tmp/mediamtx.tar.gz" | sha256sum -c -
tar -xzf "$tmp/mediamtx.tar.gz" -C "$tmp" mediamtx
install -D -m 0755 "$tmp/mediamtx" "$dest"
echo "$version" > "$dest.version"
echo "MediaMTX $version installed to $dest"
