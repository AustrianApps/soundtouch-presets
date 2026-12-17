#!/bin/sh
# Adds the apt source of SoundTouch presets and installs it. Updates then come with the system's updates.
# Usage: curl -fsSL https://austrianapps.github.io/soundtouch-presets/install.sh | sudo sh
set -eu
base=https://austrianapps.github.io/soundtouch-presets/apt
key=/usr/share/keyrings/soundtouch-presets.gpg

[ "$(id -u)" = 0 ] || { echo "Please run this with sudo." >&2; exit 1; }
command -v apt-get >/dev/null || { echo "This installer is for Debian, Raspberry Pi OS, Ubuntu and other systems with apt." >&2; exit 1; }

if command -v curl >/dev/null; then
  curl -fsSL "$base/soundtouch-presets.gpg" -o "$key"
else
  wget -qO "$key" "$base/soundtouch-presets.gpg"
fi
echo "deb [signed-by=$key] $base ./" > /etc/apt/sources.list.d/soundtouch-presets.list
apt-get update
apt-get install -y soundtouch-presets

ip=$(hostname -I 2>/dev/null | cut -d' ' -f1)
echo
echo "SoundTouch presets is running. Open http://${ip:-<IP address of this machine>}:8423"
