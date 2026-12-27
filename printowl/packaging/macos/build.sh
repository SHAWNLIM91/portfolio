#!/bin/bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd -P)"
cd "$root"

if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
    echo "Build this package on an Apple Silicon Mac." >&2
    exit 1
fi
if ! command -v uv >/dev/null || ! xcrun --find swiftc >/dev/null; then
    echo "Building requires uv and the Xcode Command Line Tools." >&2
    exit 1
fi

scratch="$(mktemp -d "${TMPDIR:-/tmp}/printowl-macos.XXXXXX")"
trap 'rm -rf "$scratch"' EXIT
output="${1:-$root/dist}"
mkdir -p "$output"
output="$(cd "$output" && pwd -P)"

runtime_url='https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%2B20261201-aarch64-apple-darwin-pgo%2Blto-full.tar.zst'
runtime_digest='9ad8dd66508489722a79842cebe9b0997aaee812d4cad57775f7b8f7b9d461a6'
/usr/bin/curl -fsSL --retry 2 "$runtime_url" -o "$scratch/cpython.tar.zst"
printf '%s  %s\n' "$runtime_digest" "$scratch/cpython.tar.zst" | /usr/bin/shasum -a 256 -c -
uv run --no-project --python 3.12 --with 'zstandard==0.25.0' -- python - "$scratch" <<'PY'
from pathlib import Path, PurePosixPath
import sys
import tarfile
import zstandard

scratch = Path(sys.argv[1])
with (scratch / "cpython.tar.zst").open("rb") as compressed:
    with zstandard.ZstdDecompressor().stream_reader(compressed) as stream:
        with tarfile.open(fileobj=stream, mode="r|") as archive:
            included = {("python", "install"), ("python", "licenses")}
            members = (member for member in archive if PurePosixPath(member.name).parts[:2] in included)
            archive.extractall(scratch, members=members, filter="data")
PY
runtime_python="$scratch/python/install/bin/python3.12"
pyinstaller_version=6.22.3
push_requirements="$("$runtime_python" -c 'import tomllib; print("\n".join(tomllib.load(open("pyproject.toml", "rb"))["project"]["optional-dependencies"]["push"]))')"
build_python=(uv run --no-project --python "$runtime_python" --with "pyinstaller==$pyinstaller_version")
while IFS= read -r requirement; do
    build_python+=(--with "$requirement")
done <<< "$push_requirements"
build_python+=(-- python)
"${build_python[@]}" -m PyInstaller \
    --onedir --name printowl --target-architecture arm64 \
    --paths "$root" --add-data "$root/guardian/fixtures:guardian/fixtures" --add-data "$root/guardian/pwa:guardian/pwa" \
    --distpath "$scratch/frozen" --workpath "$scratch/build" --specpath "$scratch/spec" \
    "$root/packaging/macos/entrypoint.py"

runtime="$scratch/frozen/printowl"
version="$("$runtime/printowl" --version)"
version="${version#printowl }"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Unexpected printowl version: $version" >&2
    exit 1
fi

app="$scratch/printowl.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
mv "$runtime" "$app/Contents/Resources/backend"
notices="$app/Contents/Resources/Licenses"
mkdir -p "$notices"
cp "$scratch/python/licenses/"LICENSE.* "$notices/"
"${build_python[@]}" - "$notices" <<'PY'
from importlib.metadata import distribution
from pathlib import Path
from shutil import copyfile
import sys

notices = Path(sys.argv[1])
package = distribution("pyinstaller")
notice = next(file for file in package.files if file.name == "COPYING.txt")
copyfile(package.locate_file(notice), notices / "PyInstaller-COPYING.txt")
for name in (
    "anyio", "certifi", "cffi", "cryptography", "h11", "h2", "hpack", "httpcore",
    "httpx", "hyperframe", "idna", "pycparser", "typing_extensions",
):
    package = distribution(name)
    for notice in package.files:
        if notice.name.startswith("LICENSE"):
            copyfile(package.locate_file(notice), notices / f"{name}-{notice.name}")
PY
cat > "$notices/NOTICE.txt" <<EOF
This app bundles CPython 3.12.16 from Astral's Python Build Standalone release 20261201.
The provider's CPython and third-party notices are included as LICENSE.* files.
Source release: https://github.com/astral-sh/python-build-standalone/releases/tag/20261201

The bundled interpreter is started with the PyInstaller $pyinstaller_version bootloader.
Its license and bootloader exception are in PyInstaller-COPYING.txt.
Source release: https://github.com/pyinstaller/pyinstaller/releases/tag/v$pyinstaller_version

Native APNs uses HTTPX (BSD-3-Clause) with HTTP/2 support and cryptography (Apache-2.0 OR BSD-3-Clause).
Their license files and those of their bundled dependencies are included in this directory.
Upstream projects: https://www.python-httpx.org/ and https://cryptography.io/
EOF
xcrun swiftc -parse-as-library -O -target arm64-apple-macos11.0 -framework AppKit -framework WebKit \
    "$root/packaging/macos/launcher.swift" -o "$app/Contents/MacOS/printowl"

mkdir "$scratch/AppIcon.iconset"
/usr/bin/sips -s format png "$root/guardian/fixtures/ui/pictogram.svg" --out "$scratch/icon.png" >/dev/null
for size in 16 32 128 256 512; do
    /usr/bin/sips -z "$size" "$size" "$scratch/icon.png" \
        --out "$scratch/AppIcon.iconset/icon_${size}x${size}.png" >/dev/null
    retina="$((size * 2))"
    /usr/bin/sips -z "$retina" "$retina" "$scratch/icon.png" \
        --out "$scratch/AppIcon.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
/usr/bin/iconutil -c icns "$scratch/AppIcon.iconset" -o "$app/Contents/Resources/AppIcon.icns"

cat > "$app/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key><string>ko</string>
    <key>CFBundleExecutable</key><string>printowl</string>
    <key>CFBundleIdentifier</key><string>local.printowl.app</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundleName</key><string>printowl</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$version</string>
    <key>CFBundleVersion</key><string>$version</string>
    <key>LSMinimumSystemVersion</key><string>11.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSExceptionDomains</key>
        <dict>
            <key>127.0.0.1</key>
            <dict>
                <key>NSExceptionAllowsInsecureHTTPLoads</key><true/>
            </dict>
        </dict>
    </dict>
</dict>
</plist>
EOF

/usr/bin/plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict "$app"

artifact="printowl-$version-macos-arm64"
zip="$artifact.zip"
dmg="$artifact.dmg"
/usr/bin/ditto -c -k --norsrc --keepParent "$app" "$scratch/$zip"

image_root="$scratch/image"
mkdir "$image_root"
mv "$app" "$image_root/printowl.app"
ln -s /Applications "$image_root/Applications"
/usr/bin/hdiutil create -quiet -fs HFS+ -volname printowl -srcfolder "$image_root" -format UDZO "$scratch/$dmg"

mv "$scratch/$zip" "$output/$zip"
mv "$scratch/$dmg" "$output/$dmg"
printf '%s\n' "$output/$zip" "$output/$dmg"
