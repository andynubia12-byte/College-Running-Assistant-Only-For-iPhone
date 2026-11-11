#!/bin/bash
set -euo pipefail

if [[ $# -ne 1 || "$1" != *.app ]]; then
    echo "用法: $0 /path/to/GeoPilot.app" >&2
    exit 2
fi

project="$(cd "$(dirname "$0")/.." && pwd -P)"
bundle="$1/Contents"
mkdir -p "$bundle/MacOS" "$bundle/Resources"
swiftc "$project/macos/GeoPilot.swift" -o "$bundle/MacOS/GeoPilot"
cp "$project/macos/resources/Assets.car" "$project/macos/resources/GeoPilot.icns" "$bundle/Resources/"

cat > "$bundle/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>GeoPilot</string>
    <key>CFBundleIdentifier</key><string>local.geopilot.launcher</string>
    <key>CFBundleExecutable</key><string>GeoPilot</string>
    <key>CFBundleIconFile</key><string>GeoPilot</string>
    <key>CFBundleIconName</key><string>GeoPilot</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleVersion</key><string>2</string>
</dict>
</plist>
PLIST
/usr/bin/plutil -insert GeoPilotProject -string "$project" "$bundle/Info.plist"
/usr/bin/codesign --force --sign - "$1"
