#!/usr/bin/env bash
# Put the built window and engine into one release archive with its checksum.
#
#   packaging/pack.sh <desktop binary> <engine folder> <system name>
#   e.g. packaging/pack.sh desktop/target/release/llm-optimiser-desktop dist/engine linux-x86_64
#
# The names must match asset_name() and PARTS in desktop/src/update.rs.
set -euo pipefail
binary=$1 engine=$2 system=$3
cd "$(dirname "$0")/.."
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' lm_optimizer/__init__.py | tr -d '\r')
out=dist/release
rm -rf "$out"
mkdir -p "$out"
files=packaging/files

# -L: the updater refuses archives with links, so the engine contains none.
case "$system" in
  windows-*)
    top=$out/LLMOptimiser
    mkdir "$top"
    cp "$binary" "$top/LLMOptimiser.exe"
    cp -RL "$engine" "$top/engine"
    cp "$files/README-windows.txt" "$top/README.txt"
    cp "$files/Add to Start menu.cmd" "$top/"
    ;;
  linux-*)
    top=$out/LLMOptimiser
    mkdir "$top"
    cp "$binary" "$top/llmoptimiser"
    cp -RL "$engine" "$top/engine"
    cp "$files/README-linux.txt" "$top/README.txt"
    cp "$files/install.sh" assets/llmoptimiser.png "$top/"
    chmod +x "$top/llmoptimiser" "$top/install.sh"
    ;;
  macos-*)
    app=$out/LLMOptimiser.app
    top=$app/Contents/Resources
    mkdir -p "$app/Contents/MacOS" "$top"
    cp "$binary" "$app/Contents/MacOS/LLMOptimiser"
    chmod +x "$app/Contents/MacOS/LLMOptimiser"
    cp -RL "$engine" "$top/engine"
    sed "s/@VERSION@/$version/" "$files/Info.plist" > "$app/Contents/Info.plist"
    icons=$out/llmoptimiser.iconset
    mkdir "$icons"
    for size in 16 32 128 256; do
      sips -z $size $size assets/llmoptimiser.png --out "$icons/icon_${size}x${size}.png" > /dev/null
    done
    iconutil -c icns "$icons" -o "$top/llmoptimiser.icns"
    rm -rf "$icons"
    ;;
  *) echo "unknown system $system" >&2; exit 1 ;;
esac
cp LICENSE "$top/LICENSE.txt"
printf '%s\n' "$version" > "$top/RELEASE_VERSION"
if [[ $system == macos-* ]]; then
  # Ad-hoc signature (no certificate): Apple Silicon refuses unsigned code,
  # and the bundle must not change after this line.
  codesign --force --deep --sign - "$app"
  codesign --verify --deep --strict "$app"
fi

cd "$out"
name=$(ls)
if [[ $system == windows-* ]]; then
  file=llmoptimiser-$system.zip
  7z a -tzip "$file" "$name" > /dev/null
else
  file=llmoptimiser-$system.tar.gz
  tar -czf "$file" "$name"
fi
checksum() {
  if command -v sha256sum > /dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | tee "$1.sha256"
}
checksum "$file"

# The installer is a second way to get the same files; the updater uses the ZIP.
if [[ $system == windows-* ]]; then
  iscc=$(command -v ISCC || true)
  for folder in "$(cygpath -u "${LOCALAPPDATA:-C:/}")/Programs" "/c/Program Files (x86)" "/c/Program Files"; do
    [ -n "$iscc" ] || { [ -f "$folder/Inno Setup 6/ISCC.exe" ] && iscc="$folder/Inno Setup 6/ISCC.exe"; } || true
  done
  [ -n "$iscc" ] || { echo "Inno Setup 6 is missing: https://jrsoftware.org/isdl.php" >&2; exit 1; }
  MSYS_NO_PATHCONV=1 "$iscc" /Qp "/DVersion=$version" "$(cygpath -w ../../packaging/installer.iss)"
  checksum "llmoptimiser-$system-setup.exe"
fi
