#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
out="${DIRECT_OUT:-reviews/direct}"
mkdir -p "$out"
swiftc setup/LiveDirect/Direct{Command,Session,Approval,Diagnostics,Tree,Recovery}.swift tests/live_direct/*.swift -o "$out/unit"
"$out/unit"
app="$out/HaejoDirect.app"
mkdir -p "$app/Contents/MacOS"
swiftc -swift-version 6 -target arm64-apple-macos27.0 setup/Live{Speech,Overlay}.swift setup/LiveDirect/*.swift -o "$app/Contents/MacOS/HaejoDirect"
cp setup/LiveDirect/Info.plist "$app/Contents/"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
