#!/bin/bash
# Headless only. Never launch the panel or request permissions in CI.
set -eu
cd "$(dirname "$0")/../.."
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
swiftc -swift-version 6 -typecheck -target arm64-apple-macos27.0 setup/Live{Speech,Overlay}.swift setup/LiveDirect/*.swift
swiftc setup/LiveDirect/Direct{Command,Session,Approval,Diagnostics,Tree,Recovery}.swift tests/live_direct/*.swift -o "$dir/unit"
"$dir/unit"
node tests/live_direct/fixture.test.js
