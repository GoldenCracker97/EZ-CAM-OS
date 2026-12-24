#!/usr/bin/env bash
# Everything that can be checked without the real box, before a pull request. About ten minutes.
#
#   tests/check-all.sh            all of it
#   tests/check-all.sh --quick    without the virtual machine (about four minutes)
#
# 1. Unit tests, as this user and as an ordinary one.
# 2. The status page in Chromium, on a computer and a phone screen, with a usual and a wide font.
# 3. With the box's own versions (Debian 13, in Docker): unit tests, FFmpeg with the real stream
#    server, the preview in Firefox, and the page in Safari's engine.
# 4. A booted box with this source (tests/vm/dev.py): pretend USB devices plugged in and out while it streams.
# Needs Playwright, FFmpeg, Docker and scripts/fetch-mediamtx.sh; step 4 also what tests/vm/dev.py needs.
# Behind a TLS-inspecting proxy, set EZCAM_BUILD_CA=<proxy CA file>, as for scripts/build.sh.
set -uo pipefail
cd "$(dirname "$0")/.."
quick=${1:-}
logs=$(mktemp -d)
began=$SECONDS
part() { # name, command...
  local name=$1 at=$SECONDS; shift
  if "$@" >"$logs/$name" 2>&1; then echo "ok   $name ($((SECONDS - at)) s)"
  else echo "FAIL $name ($((SECONDS - at)) s)"; touch "$logs/failed"; sed 's/^/     /' "$logs/$name" | tail -n 40; fi
}
unit() { python3 -m pytest -q -p no:cacheprovider; }
unit_plain_user() {
  [[ $EUID -eq 0 ]] || return 0                        # already one
  PYTHONDONTWRITEBYTECODE=1 setpriv --reuid=65534 --regid=65534 --clear-groups env HOME=/tmp python3 -m pytest -q -p no:cacheprovider
}
browser() { tests/ui/run-all.sh; }
browser_wide_font() { FONTCONFIG_FILE=$PWD/tests/ui/wide-font.conf tests/ui/run-all.sh layout settings-save warn; }
box() {
  local args=()
  rm -f docker/extra-ca/*.crt
  if [[ -n "${EZCAM_BUILD_CA:-}" ]]; then
    cp "$EZCAM_BUILD_CA" docker/extra-ca/build-proxy.crt
    args=(--network host --build-arg "https_proxy=${HTTPS_PROXY:-${https_proxy:-}}")
  fi
  docker build -q "${args[@]}" -t ezcam-test -f tests/box/Dockerfile docker/ || return 1
  # Its own network: the stream server's ports are free there while the browser checks use them here.
  docker run --rm --init --shm-size 1g -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD":/src:ro -w /src ezcam-test sh -c \
    'ffmpeg -version | head -n 1; python3 -m pytest -q -p no:cacheprovider; a=$?; python3 tests/box/stream.py; b=$?; python3 tests/box/firefox.py; c=$?; python3 tests/box/webkit.py; d=$?; exit $((a + b + c + d))'
}
lives() { # eight pretend boxes, other ones every day; the unit tests always play the same three
  local first=$((10#$(date +%j) * 10))
  seq "$first" $((first + 7)) | xargs -P 4 -I{} python3 tests/life.py {} 80
}
vm() { tests/vm/dev.py; }

part unit-tests unit &
part unit-tests-ordinary-user unit_plain_user &
wait
part lives-in-fast-forward lives
part box-versions box &
{ part browser browser; part browser-wide-font browser_wide_font; } &
wait
if [[ "$quick" != --quick ]]; then
  if [[ -e build/payload/root.raw.zst ]]; then part usb-devices-in-a-vm vm
  else echo "skip usb-devices-in-a-vm: no image yet (scripts/build.sh makes one)"; fi
fi
echo "Took $(((SECONDS - began) / 60)) min $(((SECONDS - began) % 60)) s. Full output: $logs"
[[ ! -e "$logs/failed" ]] || { echo "Something failed."; exit 1; }
echo "Everything passed."
