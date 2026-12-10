#!/bin/bash
set -euo pipefail

usage() {
    echo 'Usage: bash packaging/macos/distribute.sh <Developer ID Application name or SHA-1> <notarytool Keychain profile> [input.zip] [output-directory]'
}

if [[ "${1:-}" == '--help' ]]; then
    usage
    exit 0
fi
if (( $# < 2 || $# > 4 )) || [[ -z "$1" || -z "$2" ]]; then
    usage >&2
    exit 2
fi
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
    echo 'Sign this Apple Silicon release on an Apple Silicon Mac with Xcode.' >&2
    exit 1
fi

requested_identity="$1"
notary_profile="$2"
root="$(cd "$(dirname "$0")/../.." && pwd -P)"
output="${4:-$root/dist}"

# Reject development identities before signing, changing any artifact, or contacting Apple.
identities="$(/usr/bin/security find-identity -v -p codesigning)"
identity="$(/usr/bin/awk -v requested="$requested_identity" '
    $1 ~ /^[0-9]+\)$/ && length($2) == 40 && $2 ~ /^[[:xdigit:]]+$/ {
        subject = $0
        sub(/^[^"]*"/, "", subject)
        sub(/"$/, "", subject)
        if (index(subject, "Developer ID Application: ") == 1 &&
            (subject == requested || toupper($2) == toupper(requested)) && !seen[$2]++) print $2
    }
' <<< "$identities")"
if [[ ! "$identity" =~ ^[[:xdigit:]]{40}$ ]]; then
    echo 'The requested valid Developer ID Application identity was not found in this Mac’s Keychain. Use a certificate with its private key and specify its SHA-1 if the name is ambiguous.' >&2
    exit 1
fi

if (( $# >= 3 )); then
    input="$3"
else
    version="$(cd "$root" && /usr/bin/python3 -B -c 'from guardian import __version__; print(__version__)')"
    input="$root/dist/printowl-$version-macos-arm64.zip"
fi
if [[ ! -f "$input" ]]; then
    echo 'The input Mac app ZIP could not be opened.' >&2
    exit 1
fi

mkdir -p "$output"
output="$(cd "$output" && pwd -P)"
scratch="$(mktemp -d "$output/.printowl-distribute.XXXXXX")"
mount_point="$scratch/mount"
mounted=false
cleanup() {
    if [[ "$mounted" == true ]] && ! /usr/bin/hdiutil detach -quiet "$mount_point"; then
        echo "Detach the printowl verification image before removing $scratch" >&2
        return
    fi
    /bin/rm -rf "$scratch"
}
trap cleanup EXIT

image_root="$scratch/image"
unpacked="$scratch/input"
mkdir "$image_root" "$unpacked" "$mount_point"
/usr/bin/ditto -x -k "$input" "$unpacked"
if [[ ! -d "$unpacked/printowl.app" || -L "$unpacked/printowl.app" ]]; then
    echo 'The input ZIP must contain a printowl.app bundle.' >&2
    exit 1
fi
app="$image_root/printowl.app"
mv "$unpacked/printowl.app" "$app"
backend="$app/Contents/Resources/backend/printowl"
launcher="$app/Contents/MacOS/printowl"
version="$(/usr/bin/plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist")"
identifier="$(/usr/bin/plutil -extract CFBundleIdentifier raw -o - "$app/Contents/Info.plist")"
if [[ "$identifier" != local.printowl.app || ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo 'The input ZIP does not contain a printowl app with a valid version.' >&2
    exit 1
fi
/usr/bin/codesign --verify --deep --strict "$app"
/usr/bin/lipo "$launcher" -verify_arch arm64
/usr/bin/lipo "$backend" -verify_arch arm64

# Check the saved profile before codesign makes timestamp requests or uploads any archive.
/usr/bin/xcrun notarytool history --keychain-profile "$notary_profile" --output-format json >/dev/null

sign_code() {
    /usr/bin/codesign --force --sign "$identity" --options runtime --timestamp "$@"
}

# Sign Mach-O libraries and extensions, then framework bundles, then the executable and app.
/usr/bin/find "$app" -depth -type f -print0 > "$scratch/files"
while IFS= read -r -d '' item; do
    if [[ "$item" == "$launcher" || "$item" == "$backend" ]]; then
        continue
    fi
    format="$(/usr/bin/file -b "$item")"
    if [[ "$format" == Mach-O* ]]; then
        sign_code "$item"
        /usr/bin/codesign --verify --strict "$item"
    fi
done < "$scratch/files"

/usr/bin/find "$app" -depth -type d -name '*.framework' -print0 > "$scratch/frameworks"
while IFS= read -r -d '' framework; do
    if [[ -d "$framework/Versions" ]]; then
        /usr/bin/find "$framework/Versions" -mindepth 1 -maxdepth 1 -type d -print0 > "$scratch/framework-versions"
        while IFS= read -r -d '' framework_version; do
            sign_code --bundle-version "${framework_version##*/}" "$framework"
        done < "$scratch/framework-versions"
    else
        sign_code "$framework"
    fi
    /usr/bin/codesign --verify --deep --strict "$framework"
done < "$scratch/frameworks"

sign_code "$backend"
/usr/bin/codesign --verify --strict "$backend"
sign_code "$app"
/usr/bin/codesign --verify --deep --strict "$app"

name="printowl-$version-macos-arm64-release.dmg"
dmg="$scratch/$name"
ln -s /Applications "$image_root/Applications"
/usr/bin/hdiutil create -quiet -fs HFS+ -volname printowl -srcfolder "$image_root" -format UDZO "$dmg"
/usr/bin/codesign --sign "$identity" --timestamp "$dmg"
/usr/bin/codesign --verify --strict "$dmg"
/usr/bin/hdiutil verify -quiet "$dmg"

result="$scratch/notarization.plist"
submitted=true
/usr/bin/xcrun notarytool submit "$dmg" --keychain-profile "$notary_profile" --wait --output-format plist > "$result" || submitted=false
status="$(/usr/bin/plutil -extract status raw -o - "$result" 2>/dev/null || true)"
submission_id="$(/usr/bin/plutil -extract id raw -o - "$result" 2>/dev/null || true)"
if [[ "$submitted" != true || "$status" != Accepted ]]; then
    echo "Apple notarization did not complete with Accepted status (${status:-no status})." >&2
    if [[ -n "$submission_id" ]]; then
        echo "Review the notarization log for submission $submission_id using xcrun notarytool log." >&2
    fi
    exit 1
fi

/usr/bin/xcrun stapler staple "$dmg"
/usr/bin/xcrun stapler validate "$dmg"
/usr/bin/codesign --verify --strict "$dmg"
/usr/bin/hdiutil verify -quiet "$dmg"
/usr/sbin/spctl --assess --type open --context context:primary-signature --verbose=2 "$dmg"

/usr/bin/hdiutil attach -readonly -nobrowse -noautoopen -quiet -mountpoint "$mount_point" "$dmg"
mounted=true
test "$(/usr/bin/readlink "$mount_point/Applications")" = /Applications
/usr/bin/codesign --verify --deep --strict "$mount_point/printowl.app"
/usr/sbin/spctl --assess --type execute --verbose=2 "$mount_point/printowl.app"
/usr/bin/hdiutil detach -quiet "$mount_point"
mounted=false

mv "$dmg" "$output/$name"
printf 'Apple notarization Accepted (%s)\n%s\n' "$submission_id" "$output/$name"
