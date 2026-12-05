#!/bin/bash
# Builds Rebasilisk.app (a native macOS window around server.py). Needs python3 and the Xcode command line tools.
#   ./macos/build.sh             builds build/Rebasilisk.app
#   ./macos/build.sh --install   also copies it to ~/Applications
set -euo pipefail
cd "$(dirname "$0")/.."
APP="build/Rebasilisk.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" build/icon.iconset

swiftc -O -swift-version 5 -o "$APP/Contents/MacOS/Rebasilisk" macos/Rebasilisk.swift
cp server.py index.html "$APP/Contents/Resources/"

# icon: macos/AppIcon-1024.png (824px tile with the standard margin) scaled to the sizes iconutil expects
for s in 16 32 64 128 256 512 1024; do
  sips -s format png -z $s $s macos/AppIcon-1024.png --out build/icon.iconset/s$s.png >/dev/null
done
cd build/icon.iconset
mv s16.png icon_16x16.png; cp s32.png icon_16x16@2x.png; mv s32.png icon_32x32.png; cp s64.png icon_32x32@2x.png
mv s128.png icon_128x128.png; cp s256.png icon_128x128@2x.png; mv s256.png icon_256x256.png; cp s512.png icon_256x256@2x.png
mv s512.png icon_512x512.png; mv s1024.png icon_512x512@2x.png; rm -f s64.png
cd ../..
iconutil -c icns build/icon.iconset -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf build/icon.iconset

cat > "$APP/Contents/Info.plist" <<'P'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Rebasilisk</string>
  <key>CFBundleDisplayName</key><string>Rebasilisk</string>
  <key>CFBundleIdentifier</key><string>com.rebasilisk.app</string>
  <key>CFBundleExecutable</key><string>Rebasilisk</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
P
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true

# first build: carry over the workspaces of the browser version
SUPPORT="$HOME/Library/Application Support/Rebasilisk"
if [ -f config.json ] && [ ! -f "$SUPPORT/config.json" ]; then
  mkdir -p "$SUPPORT" && cp config.json "$SUPPORT/config.json"
  echo "Copied your existing workspaces to $SUPPORT"
fi

if [ "${1:-}" = "--install" ]; then
  mkdir -p "$HOME/Applications"
  rm -rf "$HOME/Applications/Rebasilisk.app"
  cp -R "$APP" "$HOME/Applications/Rebasilisk.app"
  echo "Installed: ~/Applications/Rebasilisk.app"
else
  echo "Built: $APP"
fi
