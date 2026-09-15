#!/bin/zsh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
APP="$ROOT/dist/VDNC Preview.app"
CONTENTS="$APP/Contents"
rm -rf "$APP"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources/runtime"
clang -fobjc-arc -arch arm64 -arch x86_64 -mmacosx-version-min=14.0 \
  "$ROOT/macos/VDNCPreview/main.m" -framework Cocoa -o "$CONTENTS/MacOS/VDNCPreview"
PYBASE="/Library/Frameworks/Python.framework/Versions/3.14"
mkdir -p "$CONTENTS/Frameworks" "$CONTENTS/Resources/python/lib/python3.14/site-packages"
cp "$PYBASE/Resources/Python.app/Contents/MacOS/Python" "$CONTENTS/MacOS/python3"
cp "$PYBASE/Python" "$CONTENTS/Frameworks/libpython3.14.dylib"
install_name_tool -id '@rpath/libpython3.14.dylib' "$CONTENTS/Frameworks/libpython3.14.dylib"
install_name_tool -change "$PYBASE/Python" '@executable_path/../Frameworks/libpython3.14.dylib' "$CONTENTS/MacOS/python3"
install_name_tool -add_rpath '@executable_path/../Frameworks' "$CONTENTS/MacOS/python3"
for library in libcrypto.3.dylib libssl.3.dylib libzstd.1.5.7.dylib; do
  cp "$PYBASE/lib/$library" "$CONTENTS/Frameworks/$library"
  install_name_tool -id "@rpath/$library" "$CONTENTS/Frameworks/$library"
done
ln -s libzstd.1.5.7.dylib "$CONTENTS/Frameworks/libzstd.1.dylib"
rsync -a --exclude site-packages --exclude __pycache__ --exclude test --exclude tests --exclude idlelib --exclude tkinter --exclude ensurepip --exclude venv --exclude config-3.14-darwin "$PYBASE/lib/python3.14/" "$CONTENTS/Resources/python/lib/python3.14/"
WHEELS="$ROOT/vendor/macos-universal2/wheels"
(cd "$WHEELS" && shasum -a 256 -c SHA256SUMS >/dev/null)
DEPS="$(mktemp -d /tmp/vdnc-deps.XXXXXX)"
trap 'rm -rf "$DEPS"' EXIT
mkdir -p "$DEPS/shared" "$DEPS/arm64" "$DEPS/x86_64"
unzip -q "$WHEELS/cryptography-48.0.1-cp311-abi3-macosx_10_9_universal2.whl" -d "$DEPS/shared"
unzip -q "$WHEELS/pycparser-3.0-py3-none-any.whl" -d "$DEPS/shared"
unzip -q "$WHEELS/cffi-2.1.1-cp314-cp314-macosx_11_0_arm64.whl" -d "$DEPS/arm64"
unzip -q "$WHEELS/psutil-7.2.2-cp36-abi3-macosx_11_0_arm64.whl" -d "$DEPS/arm64"
unzip -q "$WHEELS/cffi-2.1.1-cp314-cp314-macosx_10_15_x86_64.whl" -d "$DEPS/x86_64"
unzip -q "$WHEELS/psutil-7.2.2-cp36-abi3-macosx_10_9_x86_64.whl" -d "$DEPS/x86_64"
SITE="$CONTENTS/Resources/python/lib/python3.14/site-packages"
cp -R "$DEPS/shared/cryptography" "$DEPS/shared/cryptography-48.0.1.dist-info" "$SITE/"
cp -R "$DEPS/shared/pycparser" "$DEPS/shared/pycparser-3.0.dist-info" "$SITE/"
cp -R "$DEPS/arm64/cffi" "$DEPS/arm64/cffi-2.1.1.dist-info" "$SITE/"
cp -R "$DEPS/arm64/psutil" "$DEPS/arm64/psutil-7.2.2.dist-info" "$SITE/"
lipo -create "$DEPS/arm64/_cffi_backend.cpython-314-darwin.so" "$DEPS/x86_64/_cffi_backend.cpython-314-darwin.so" -output "$SITE/_cffi_backend.cpython-314-darwin.so"
lipo -create "$DEPS/arm64/psutil/_psutil_osx.abi3.so" "$DEPS/x86_64/psutil/_psutil_osx.abi3.so" -output "$SITE/psutil/_psutil_osx.abi3.so"
cp "$WHEELS/SHA256SUMS" "$CONTENTS/Resources/python/VENDOR-SHA256SUMS"
find "$CONTENTS/Resources/python" "$CONTENTS/Frameworks" -type f \( -name '*.so' -o -name '*.dylib' \) -print0 | while IFS= read -r -d '' binary; do
  for dependency in libcrypto.3.dylib libssl.3.dylib libzstd.1.dylib; do
    if otool -L "$binary" | grep -q "$PYBASE/lib/$dependency"; then
      install_name_tool -change "$PYBASE/lib/$dependency" "@rpath/$dependency" "$binary"
    fi
  done
done
cp -R "$ROOT/vdnc_vm" "$CONTENTS/Resources/runtime/"
cp -R "$ROOT/experiments" "$CONTENTS/Resources/runtime/"
mkdir -p "$CONTENTS/Resources/runtime/models"
cp -R "$ROOT/models/experiment-035" "$CONTENTS/Resources/runtime/models/"
find "$CONTENTS/Resources" -type d -name __pycache__ -prune -exec rm -rf {} +
cat > "$CONTENTS/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>VDNCPreview</string>
<key>CFBundleIdentifier</key><string>dev.vdnc.preview</string>
<key>CFBundleName</key><string>VDNC Preview</string>
<key>CFBundleDisplayName</key><string>VDNC Preview</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.2</string>
<key>CFBundleVersion</key><string>65</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
chmod +x "$CONTENTS/MacOS/VDNCPreview" "$CONTENTS/MacOS/python3" "$CONTENTS/Frameworks/"*.dylib
find "$CONTENTS/Resources/python" -type f -name '*.so' -print0 | while IFS= read -r -d '' extension; do
  codesign --force --sign - "$extension"
done
codesign --force --deep --sign - "$APP"
echo "$APP"
