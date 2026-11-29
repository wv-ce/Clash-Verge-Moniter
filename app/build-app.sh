#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="Clash Verge Monitor"
TARGET_DIR="$HOME/Applications"
APP_VERSION="1.0.0"
UNIVERSAL=0
REBUILD_ICON=0

while [ $# -gt 0 ]; do
  case "$1" in
    --universal)
      UNIVERSAL=1
      shift
      ;;
    --rebuild-icon)
      REBUILD_ICON=1
      shift
      ;;
    --out)
      TARGET_DIR="$2"
      shift 2
      ;;
    --version)
      APP_VERSION="$2"
      shift 2
      ;;
    -h|--help)
      cat <<EOF
Usage: ./app/build-app.sh [options]
  --universal       Build universal binary (arm64 + x86_64)
  --rebuild-icon    Regenerate AppIcon.icns from app/icon.svg (requires Google Chrome)
  --out <dir>       Output directory for the .app bundle (default: ~/Applications)
  --version <ver>   Bundle short version string (default: 1.0.0)
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

APP="$TARGET_DIR/$APP_NAME.app"
CONTENTS="$APP/Contents"
MACOS="$CONTENTS/MacOS"
RESOURCES="$CONTENTS/Resources"
BACKEND="$RESOURCES/backend"

mkdir -p "$TARGET_DIR"
rm -rf "$APP"
mkdir -p "$MACOS" "$RESOURCES" "$BACKEND"

cp "$ROOT/monitor.py" "$ROOT/checkin.py" "$BACKEND/"
mkdir -p "$BACKEND/web"
cp "$ROOT/web/index.html" "$ROOT/web/app.js" "$ROOT/web/style.css" "$ROOT/web/icon.svg" "$BACKEND/web/"

if [ "$REBUILD_ICON" -eq 1 ] || [ ! -f "$ROOT/app/AppIcon.icns" ]; then
  "$ROOT/app/make-icon.sh"
fi
cp "$ROOT/app/AppIcon.icns" "$RESOURCES/AppIcon.icns"

cat > "$CONTENTS/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>Clash Verge Monitor</string>
  <key>CFBundleExecutable</key>
  <string>ClashVergeMonitor</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>io.github.wv-ce.clash-verge-monitor</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Clash Verge Monitor</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSApplicationCategoryType</key>
  <string>public.app-category.utilities</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>LSMultipleInstancesProhibited</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSPrincipalClass</key>
  <string>NSApplication</string>
  <key>NSHumanReadableCopyright</key>
  <string>Copyright (c) 2026 wv-ce. MIT License.</string>
</dict>
</plist>
PLIST
printf 'APPL????' > "$CONTENTS/PkgInfo"

echo "Compiling app..."
BUILD="$ROOT/app/.build"
mkdir -p "$BUILD/tmp" "$BUILD/module-cache" "$BUILD/clang-cache"
export TMPDIR="$BUILD/tmp"
export SWIFT_MODULE_CACHE_PATH="$BUILD/module-cache"
export CLANG_MODULE_CACHE_PATH="$BUILD/clang-cache"

compile_arch() {
  local target="$1"
  local out="$2"
  swiftc -O \
    -target "$target" \
    -module-cache-path "$SWIFT_MODULE_CACHE_PATH" \
    -Xcc -fmodules-cache-path="$CLANG_MODULE_CACHE_PATH" \
    -framework Cocoa \
    -framework WebKit \
    -o "$out" \
    "$ROOT/app/AppMain.swift"
}

if [ "$UNIVERSAL" -eq 1 ]; then
  compile_arch "arm64-apple-macos13.0" "$BUILD/ClashVergeMonitor-arm64"
  compile_arch "x86_64-apple-macos13.0" "$BUILD/ClashVergeMonitor-x86_64"
  lipo -create \
    "$BUILD/ClashVergeMonitor-arm64" \
    "$BUILD/ClashVergeMonitor-x86_64" \
    -output "$MACOS/ClashVergeMonitor"
else
  swiftc -O \
    -module-cache-path "$SWIFT_MODULE_CACHE_PATH" \
    -Xcc -fmodules-cache-path="$CLANG_MODULE_CACHE_PATH" \
    -framework Cocoa \
    -framework WebKit \
    -o "$MACOS/ClashVergeMonitor" \
    "$ROOT/app/AppMain.swift"
fi

xattr -cr "$APP" 2>/dev/null || true
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true

echo "Built: $APP"
echo "Open:  open \"$APP\""
