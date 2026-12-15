#!/bin/sh
# Installs the Debian package the way the README describes, in containers that run systemd like a real machine,
# and checks the service: install from a signed apt repository, settings, remove, purge. Needs Docker.
# Usage: test-deb.sh [image...]                        the package built from this checkout, also upgrading it
#        test-deb.sh --published [version] [image...]  the released package from the public apt repository;
#                                                      with a version, waits until that one is published
# Default images: the newest Debian and Ubuntu.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
published= version=
if [ "${1-}" = --published ]; then
  published=1
  shift
  case "${1-}" in ""|[0-9]*) version=${1-}; [ $# -eq 0 ] || shift ;; esac
fi
[ $# -gt 0 ] || set -- debian:latest ubuntu:latest

for image in "$@"; do
  echo "== $image"
  name=soundtouch-presets-test-$$
  printf 'FROM %s\nRUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq systemd systemd-sysv curl ca-certificates apt-utils gnupg python3 >/dev/null\nCMD ["/sbin/init"]\n' "$image" \
    | docker build -q -t "$name" - >/dev/null
  docker run -d --name "$name" --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw -v "$root":/src:ro "$name" >/dev/null
  trap 'docker rm -f "$name" >/dev/null 2>&1; docker rmi -f "$name" >/dev/null 2>&1' EXIT
  docker exec -i -e PUBLISHED="$published" -e VERSION="$version" "$name" sh -s <<'INSIDE'
set -eu
export DEBIAN_FRONTEND=noninteractive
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
publish() {  # version: builds the package and puts it into the apt repository served on port 8000
  deb=$(sh ci/build-deb.sh "$1")
  sh ci/build-apt.sh "$deb" >/dev/null
  systemctl stop repo 2>/dev/null || true
  systemd-run -q --unit=repo python3 -m http.server 8000 --directory /work/dist/site
  page 8000 >/dev/null
}
until systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded'; do sleep 1; done
if [ -n "$PUBLISHED" ]; then
  url=https://austrianapps.github.io/soundtouch-presets
  if [ -n "$VERSION" ]; then
    echo "waiting for $VERSION in the apt repository"
    for i in $(seq 60); do
      curl -fsS "$url/apt/Packages?$i" 2>/dev/null | grep -qx "Version: $VERSION" && break
      sleep 10
    done
  fi
  curl -fsSL "$url/install.sh" | sh >/tmp/install.log 2>&1 || { cat /tmp/install.log; exit 1; }
  installed=$(dpkg-query -W -f='${Version}' soundtouch-presets)
  expect "installer installs the published package" "$installed" "${VERSION:-$installed}"
else
  cp -a /src /work && cd /work && rm -rf dist
  GNUPGHOME=$(mktemp -d) && export GNUPGHOME
  gpg --batch --quiet --passphrase '' --quick-generate-key "test repository" ed25519 sign never
  APT_SIGNING_KEY=$(gpg --armor --export-secret-keys) && export APT_SIGNING_KEY
  publish 0.0.1
  sed 's|^base=.*|base=http://127.0.0.1:8000/apt|' dist/site/install.sh | sh >/tmp/install.log 2>&1 || { cat /tmp/install.log; exit 1; }
  expect "installer installs from the signed repository" "$(dpkg-query -W -f='${Version}' soundtouch-presets)" 0.0.1
fi
expect "service starts at boot" "$(systemctl is-enabled soundtouch-presets)" enabled
expect "service is running" "$(systemctl is-active soundtouch-presets)" active
expect "page answers on port 8423" "$(page 8423)" 200
pid=$(systemctl show -p MainPID --value soundtouch-presets)
expect "service does not run as root" "$([ "$(stat -c %u "/proc/$pid")" != 0 ] && echo yes)" yes

sed -i 's/^#PORT=8423/PORT=9000/' /etc/default/soundtouch-presets
systemctl restart soundtouch-presets
expect "PORT in /etc/default/soundtouch-presets moves the page" "$(page 9000)" 200

if [ -z "$PUBLISHED" ]; then
  publish 0.0.2
  apt-get update -qq
  apt-get install -y -qq --only-upgrade soundtouch-presets >/dev/null
  expect "apt upgrades to the new version" "$(dpkg-query -W -f='${Version}' soundtouch-presets)" 0.0.2
  expect "upgrade restarts the service" "$([ "$(systemctl show -p MainPID --value soundtouch-presets)" != "$pid" ] && echo yes)" yes
  expect "upgrade keeps the settings" "$(page 9000)" 200
fi

apt-get remove -y -qq soundtouch-presets >/dev/null
expect "remove stops the service" "$(systemctl is-active soundtouch-presets || true)" inactive
expect "remove keeps the settings file" "$([ -f /etc/default/soundtouch-presets ] && echo yes)" yes
apt-get purge -y -qq soundtouch-presets >/dev/null
expect "purge deletes the settings file" "$([ -f /etc/default/soundtouch-presets ] || echo yes)" yes
INSIDE
  docker rm -f "$name" >/dev/null
  docker rmi -f "$name" >/dev/null
done
echo "all passed"
