#!/bin/sh
# Build GigLedger.app with Apple's command line tools; nothing to install.
#   sh desktop/build.sh [folder]     default: ~/Applications
# Rebuild if you move the project folder: the app remembers where it is.
set -eu
project=$(cd "$(dirname "$0")/.." && pwd)
dest=${1:-"$HOME/Applications"}
app="$dest/GigLedger.app"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

new="$work/GigLedger.app"
mkdir -p "$new/Contents/MacOS" "$new/Contents/Resources" "$dest"
icons="$work/GigLedger.iconset"
mkdir "$icons"
for size in 16 32 128 256 512; do
  cp "$project/desktop/icon/png/mac-$size.png" "$icons/icon_${size}x$size.png"
  cp "$project/desktop/icon/png/mac-$((size * 2)).png" "$icons/icon_${size}x$size@2x.png"
done
iconutil -c icns "$icons" -o "$new/Contents/Resources/GigLedger.icns"
plist="$new/Contents/Info.plist"
cat > "$plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.gigledger</string>
  <key>CFBundleName</key><string>GigLedger</string>
  <key>CFBundleIconFile</key><string>GigLedger</string>
  <key>CFBundleExecutable</key><string>GigLedger</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSDesktopFolderUsageDescription</key><string>GigLedger's program files are in a folder on your Desktop.</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST
plutil -insert GigLedgerProject -string "$project" "$plist"
xcrun swiftc -O -swift-version 5 -target "$(uname -m)-apple-macosx13.0" "$project/desktop/main.swift" -o "$new/Contents/MacOS/GigLedger"
codesign --force --sign - "$new"
rm -rf "$app"
mv "$new" "$app"
echo "Built $app"
