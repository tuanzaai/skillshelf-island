#!/bin/bash
# Local build. Requires the macOS command line developer tools, no package downloads.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
out="$root/dist"
target_app="$out/SkillShelf Island.app"
build="$(mktemp -d -t SkillShelfBuild)"
bundle="$build/SkillShelf.app"
resources="$bundle/Contents/Resources"
mkdir -p "$resources/skilldesk" "$resources/web" "$bundle/Contents/MacOS" "$build/SkillShelf.iconset" "$out"
export CLANG_MODULE_CACHE_PATH="$out/ModuleCache"
export SWIFT_MODULE_CACHE_PATH="$out/ModuleCache"
target="$(uname -m)-apple-macosx13.0"
swiftc -swift-version 5 -target "$target" -O -module-cache-path "$out/ModuleCache" \
    macos/SkillShelf.swift macos/Island.swift -o "$bundle/Contents/MacOS/SkillShelf"
swiftc -swift-version 5 -target "$target" -module-cache-path "$out/ModuleCache" \
    macos/Icon.swift -o "$build/make-icon"
"$build/make-icon" "$root/web/mark.svg" "$build/SkillShelf.iconset"
iconutil -c icns "$build/SkillShelf.iconset" -o "$resources/SkillShelf.icns"
cp macos/Info.plist "$bundle/Contents/Info.plist"
cp server.py "$resources/"
cp LICENSE NOTICE.md "$resources/"
mkdir -p "$resources/LICENSES"
cp LICENSES/CC-BY-4.0.txt "$resources/LICENSES/"
cp skilldesk/*.py "$resources/skilldesk/"
cp web/*.html web/*.css web/*.svg web/*.js web/LICENSE-lucide.txt "$resources/web/"
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
if [ -e "$target_app" ]; then
    mv "$target_app" "$build/previous.app"
fi
mv "$bundle" "$target_app"
echo "$target_app"
