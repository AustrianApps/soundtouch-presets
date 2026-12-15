#!/bin/sh
# Installs the Snap on this machine and checks the service and its settings. Needs snapd and sudo (Ubuntu).
# Usage: test-snap.sh <file.snap>             a Snap built from this checkout
#        test-snap.sh --published [version]   the released Snap from the Snap Store; with a version, waits
#                                             until that one is in the stable channel
set -eu
snap=${1:?usage: test-snap.sh <file.snap> | --published [version]}
version=${2-}
expect() {  # what, actual, expected
  if [ "$2" = "$3" ]; then echo "ok: $1"; else echo "FAILED: $1 (is '$2', expected '$3')"; exit 1; fi
}
page() {  # port: HTTP status of the page, waits up to 15 s for the service
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$1/" || true)
    [ "$code" = 000 ] || break
    sleep 1
  done
  echo "$code"
}
if [ "$snap" = --published ]; then
  if [ -n "$version" ]; then
    echo "waiting for $version in the Snap Store"
    for i in $(seq 60); do
      snap info soundtouch-presets 2>/dev/null | grep -qE "latest/stable: +$version " && break
      sleep 10
    done
  fi
  sudo snap install soundtouch-presets
  installed=$(snap list soundtouch-presets | awk 'NR==2 {print $2}')
  expect "the Snap Store installs the published Snap" "$installed" "${version:-$installed}"
else
  sudo snap install --dangerous "$snap"
fi
expect "page answers on port 8423" "$(page 8423)" 200
sudo snap set soundtouch-presets port=9000
expect "snap set port moves the page" "$(page 9000)" 200
expect "a port that is not a number is refused" "$(sudo snap set soundtouch-presets port=abc 2>/dev/null && echo accepted || echo refused)" refused
expect "service still runs after the refused setting" "$(page 9000)" 200
sudo snap logs soundtouch-presets | tail -n 5
sudo snap remove --purge soundtouch-presets
echo "all passed"
