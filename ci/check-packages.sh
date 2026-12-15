#!/bin/sh
# Checks the files for Home Assistant, Unraid, TrueNAS, Synology, Debian and the Snap and builds a test Synology
# package and, where dpkg-deb exists, a test Debian package.
set -eu
cd "$(dirname "$0")/.."
python3 - <<'PY'
import glob, json, xml.etree.ElementTree as ET
import yaml
files = ["repository.yaml", "docker-compose.yml", "snap/snapcraft.yaml"] + glob.glob("homeassistant/**/*.yaml", recursive=True) \
    + [f for f in glob.glob("packaging/truenas/**/*.yaml", recursive=True) if "/templates/docker-compose" not in f]
for f in files:
    yaml.safe_load(open(f))
ha = yaml.safe_load(open("homeassistant/config.yaml"))
assert all(k in ha for k in ("name", "version", "slug", "description", "arch")), "Home Assistant config incomplete"
for f in glob.glob("packaging/synology/conf/*") + glob.glob("src/i18n/*.json"):
    json.load(open(f))
for f in glob.glob("packaging/unraid/*.xml") + ["ca_profile.xml"]:
    ET.parse(f)
print("checked", len(files), "YAML files")
PY
for f in ci/*.sh packaging/synology/scripts/* packaging/debian/postinst packaging/debian/prerm packaging/debian/postrm packaging/debian/install.sh snap/local/run snap/hooks/configure; do sh -n "$f"; done
sh ci/build-spk.sh 0.0.0
tar -tf dist/soundtouch-presets-synology-0.0.0.spk
if command -v dpkg-deb >/dev/null; then
  sh ci/build-deb.sh 0.0.0
  dpkg-deb -c dist/soundtouch-presets_0.0.0_all.deb
fi
rm -rf dist
