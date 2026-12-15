#!/bin/sh
# Builds the Debian package dist/soundtouch-presets_<version>_all.deb (Raspberry Pi OS, Debian, Ubuntu). Needs dpkg-deb.
set -eu
version=${1:?usage: build-deb.sh <version>}
src=$(cd "$(dirname "$0")/../packaging/debian" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
pkg=$work/pkg
mkdir -p "$pkg/DEBIAN" "$pkg/usr/share/soundtouch-presets" "$pkg/usr/share/doc/soundtouch-presets" \
  "$pkg/lib/systemd/system" "$pkg/etc/default" "$root/dist"

cp -R "$root"/src/. "$pkg/usr/share/soundtouch-presets/"
cp "$root/LICENSE" "$pkg/usr/share/doc/soundtouch-presets/copyright"
cp "$src/soundtouch-presets.service" "$pkg/lib/systemd/system/"
cp "$src/default" "$pkg/etc/default/soundtouch-presets"
sed "s/@VERSION@/$version/" "$src/control.in" > "$pkg/DEBIAN/control"
echo /etc/default/soundtouch-presets > "$pkg/DEBIAN/conffiles"
cp "$src/postinst" "$src/prerm" "$src/postrm" "$pkg/DEBIAN/"
chmod 755 "$pkg"/DEBIAN/postinst "$pkg"/DEBIAN/prerm "$pkg"/DEBIAN/postrm
find "$pkg" -type d -exec chmod 755 {} +
find "$pkg/usr" "$pkg/lib" "$pkg/etc" -type f -exec chmod 644 {} +

out="$root/dist/soundtouch-presets_${version}_all.deb"
dpkg-deb --root-owner-group --build "$pkg" "$out" >/dev/null
rm -rf "$work"
echo "$out"
