#!/bin/zsh
# Build bin/PhotoCleanerHelper.app (ad-hoc signed) from photokit_helper.swift.
# Optional: BUNDLE_ID=com.example.photocleaner.helper ./build_helper.sh
set -euo pipefail
cd "$(dirname "$0")"

APP="bin/PhotoCleanerHelper.app"
BUNDLE_ID="${BUNDLE_ID:-local.photocleaner.helper}"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>${BUNDLE_ID}</string>
  <key>CFBundleName</key><string>PhotoCleaner Helper</string>
  <key>CFBundleDisplayName</key><string>PhotoCleaner Helper</string>
  <key>CFBundleExecutable</key><string>PhotoCleanerHelper</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>NSPhotoLibraryUsageDescription</key><string>Manage selected screenshots and create curated albums in Apple Photos.</string>
</dict></plist>
EOF

swiftc -O photokit_helper.swift -o "$APP/Contents/MacOS/PhotoCleanerHelper"
codesign --force --deep -s - "$APP"
echo "built $APP (bundle id: $BUNDLE_ID)"
