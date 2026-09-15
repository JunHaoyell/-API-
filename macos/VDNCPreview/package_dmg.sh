#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
APP="$ROOT/dist/VDNC Preview.app"
DMG="$ROOT/dist/VDNC-Preview-0.2.dmg"
STAGING="$(mktemp -d /tmp/vdnc-dmg.XXXXXX)"
trap 'rm -rf "$STAGING"' EXIT

if [[ ! -d "$APP" ]]; then
  echo "Build the App before packaging the disk image." >&2
  exit 1
fi

cp -R "$APP" "$STAGING/"
ln -s /Applications "$STAGING/Applications"
rm -f "$DMG"
hdiutil create -quiet -ov -format UDZO -fs HFS+ \
  -volname "VDNC Preview" -srcfolder "$STAGING" "$DMG"
hdiutil verify "$DMG" >/dev/null
echo "$DMG"
