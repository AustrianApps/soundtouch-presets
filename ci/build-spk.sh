#!/bin/sh
# Builds the Synology package dist/soundtouch-presets-synology-<version>.spk (DSM 7.2.1+, needs Container Manager).
set -eu
version=${1:?usage: build-spk.sh <version>}
src=$(cd "$(dirname "$0")/../packaging/synology" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
mkdir -p "$work/spk/scripts" "$work/spk/conf" "$work/payload/compose" "$root/dist"

sed "s/@VERSION@/$version/" "$src/compose/compose.yaml.in" > "$work/payload/compose/compose.yaml"
tar -czf "$work/spk/package.tgz" -C "$work/payload" compose

sed "s/@VERSION@/$version/" "$src/INFO.in" > "$work/spk/INFO"
cp "$src"/scripts/* "$work/spk/scripts/"
cp "$src"/conf/* "$work/spk/conf/"
cp "$src"/PACKAGE_ICON.PNG "$src"/PACKAGE_ICON_256.PNG "$root/LICENSE" "$work/spk/"
chmod 755 "$work"/spk/scripts/*

out="$root/dist/soundtouch-presets-synology-$version.spk"
tar -cf "$out" -C "$work/spk" INFO package.tgz scripts conf PACKAGE_ICON.PNG PACKAGE_ICON_256.PNG LICENSE
rm -rf "$work"
echo "$out"
