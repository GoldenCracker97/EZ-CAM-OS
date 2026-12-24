#!/usr/bin/env bash
# Every browser check, a few at a time, or only those named: run-all.sh layout warn. Needs Playwright, FFmpeg and scripts/fetch-mediamtx.sh.
# Each check has its own port, except those with a real stream server: they take turns.
set -uo pipefail
cd "$(dirname "$0")/../.."
logs=$(mktemp -d)
only=" $* "
check() { # name, arguments...
  [[ "$only" == "  " || "$only" == *" $1 "* ]] || return 0
  local name=$1 log="$logs/$1${2:+-$2}"; shift
  if timeout 180 node "tests/ui/$name.js" "$@" >"$log" 2>&1; then echo "ok   $name $*"
  else echo "FAIL $name $*"; touch "$logs/failed"; sed 's/^/     /' "$log" | tail -n 25; fi
}
(check preview; check killswitch) &
(check layout; check password; check backup) &
(check settings-save; check warn; check view) &
wait
(check live; check clips; check workspace) &
check connection &
check sync &
check recordings &
check themes &
check monkey desktop $RANDOM &
check monkey phone $RANDOM &
check soak desktop 300 &
check soak phone 300 &
wait
[[ ! -e "$logs/failed" ]] || { echo "Some browser checks failed."; exit 1; }
echo "Browser checks passed."
