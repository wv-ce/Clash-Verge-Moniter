#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SVG="$ROOT/app/icon.svg"
ICONSET="$ROOT/app/AppIcon.iconset"
ICNS="$ROOT/app/AppIcon.icns"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ ! -x "$CHROME" ]; then
  echo "Google Chrome is required to rasterize the SVG icon." >&2
  exit 1
fi

"$CHROME" \
  --headless=new --disable-gpu --no-sandbox --hide-scrollbars \
  --force-device-scale-factor=1 --default-background-color=00000000 \
  --window-size=1024,1024 \
  --screenshot="$TMP/icon-1024.png" \
  "file://$SVG" >/dev/null 2>&1

rm -rf "$ICONSET"
mkdir -p "$ICONSET"

make_size() {
  local px="$1"
  local name="$2"
  /usr/bin/sips -z "$px" "$px" "$TMP/icon-1024.png" --out "$ICONSET/$name" >/dev/null
}

make_size 16 icon_16x16.png
make_size 32 icon_16x16@2x.png
make_size 32 icon_32x32.png
make_size 64 icon_32x32@2x.png
make_size 128 icon_128x128.png
make_size 256 icon_128x128@2x.png
make_size 256 icon_256x256.png
make_size 512 icon_256x256@2x.png
make_size 512 icon_512x512.png
make_size 1024 icon_512x512@2x.png

/usr/bin/iconutil -c icns "$ICONSET" -o "$ICNS"
rm -rf "$ICONSET"
echo "Icon generated: $ICNS"
