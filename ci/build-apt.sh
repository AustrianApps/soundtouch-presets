#!/bin/sh
# Builds the web site with the apt repository from a .deb: dist/site/install.sh and dist/site/apt/.
# The repository holds the newest version only and is signed with the key in APT_SIGNING_KEY
# (an armored private key without passphrase). Needs apt-ftparchive (apt-utils) and gpg.
set -eu
deb=${1:?usage: build-apt.sh <file.deb>}
: "${APT_SIGNING_KEY:?APT_SIGNING_KEY is not set}"
root=$(cd "$(dirname "$0")/.." && pwd)
site=$root/dist/site
rm -rf "$site"
mkdir -p "$site/apt"
cp "$deb" "$site/apt/"
cp "$root/packaging/debian/install.sh" "$site/"
touch "$site/.nojekyll"

GNUPGHOME=$(mktemp -d)
export GNUPGHOME
chmod 700 "$GNUPGHOME"
printf '%s\n' "$APT_SIGNING_KEY" | gpg --batch --quiet --import

cd "$site/apt"
apt-ftparchive packages . > Packages
gzip -9 -k Packages
apt-ftparchive -o APT::FTPArchive::Release::Origin="SoundTouch presets" \
  -o APT::FTPArchive::Release::Label="SoundTouch presets" release . > "$GNUPGHOME/Release"
mv "$GNUPGHOME/Release" Release
gpg --batch --yes --clearsign -o InRelease Release
gpg --batch --yes --armor --detach-sign -o Release.gpg Release
gpg --batch --export > soundtouch-presets.gpg
rm -rf "$GNUPGHOME"
echo "$site"
