#!/usr/bin/env bash
# Build the macOS disk image or the Linux package from what pack.sh left in
# dist/release, next to the archive (which the in-app updater uses). The
# Windows installer is made by pack.sh itself (installer.iss).
#
#   packaging/installers.sh macos-aarch64   -> llmoptimiser-macos-arm64.dmg
#   packaging/installers.sh macos-x86_64    -> llmoptimiser-macos-x86_64.dmg
#   packaging/installers.sh linux-x86_64    -> llmoptimiser-linux-amd64.deb
#   packaging/installers.sh linux-aarch64   -> llmoptimiser-linux-arm64.deb
#
# Each file gets a .sha256 file like the archives. The names differ from
# asset_name() in desktop/src/update.rs, so the updater never picks them.
set -euo pipefail
system=$1
cd "$(dirname "$0")/.."
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' lm_optimizer/__init__.py | tr -d '\r')
out=dist/release
name=LLMOptimiser

checksum() {
  (cd "$out" && if command -v sha256sum > /dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | tee "$1.sha256")
}

case "$system" in
  macos-*)
    arch=${system#macos-}; [ "$arch" = aarch64 ] && arch=arm64
    file=llmoptimiser-macos-$arch.dmg
    stage=$(mktemp -d)
    # ditto keeps the signature that pack.sh made.
    ditto "$out/$name.app" "$stage/$name.app"
    ln -s /Applications "$stage/Applications"
    hdiutil create -volname "$name $version" -srcfolder "$stage" -fs HFS+ -format UDZO -ov "$out/$file" > /dev/null
    rm -rf "$stage"
    checksum "$file"
    ;;
  linux-*)
    arch=${system#linux-}; case "$arch" in x86_64) arch=amd64 ;; aarch64) arch=arm64 ;; esac
    file=llmoptimiser-linux-$arch.deb
    root=$(mktemp -d)/pkg
    mkdir -p "$root/DEBIAN" "$root/opt" "$root/usr/bin" "$root/usr/share/applications" \
      "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/icons/hicolor/512x512/apps" \
      "$root/usr/share/doc/llmoptimiser"
    cp -R "$out/$name" "$root/opt/llmoptimiser"
    # The package manager owns /opt/llmoptimiser, so the in-app updater must
    # not replace it: without the marker it points to the releases page.
    rm -f "$root/opt/llmoptimiser/RELEASE_VERSION" "$root/opt/llmoptimiser/install.sh"
    cp LICENSE "$root/usr/share/doc/llmoptimiser/copyright"
    printf '#!/bin/sh\nexec /opt/llmoptimiser/llmoptimiser "$@"\n' > "$root/usr/bin/llmoptimiser"
    chmod 755 "$root/usr/bin/llmoptimiser"
    cp assets/llmoptimiser.svg "$root/usr/share/icons/hicolor/scalable/apps/llmoptimiser.svg"
    cp assets/llmoptimiser.png "$root/usr/share/icons/hicolor/512x512/apps/llmoptimiser.png"
    cat > "$root/usr/share/applications/llmoptimiser.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=$name
Comment=Find the best settings for local AI models
Exec=/opt/llmoptimiser/llmoptimiser
Icon=llmoptimiser
Terminal=false
Categories=Development;Utility;
StartupWMClass=llmoptimiser
DESKTOP
    size=$(du -sk "$root" | cut -f1)
    cat > "$root/DEBIAN/control" <<CONTROL
Package: llmoptimiser
Version: $version
Architecture: $arch
Maintainer: DracieVajko <noreply@github.com>
Installed-Size: $size
Depends: libc6, libgl1, libxkbcommon0
Section: utils
Priority: optional
Homepage: https://github.com/DracieVajko/LocalLLM_Optimiser
Description: $name - best settings for local AI models
 Finds the settings with which an AI model runs best on your own computer
 and lets you compare models on real tasks.
CONTROL
    find "$root" -type d -exec chmod 755 {} +
    dpkg-deb --root-owner-group -Zxz --build "$root" "$out/$file" > /dev/null
    rm -rf "$(dirname "$root")"
    checksum "$file"
    ;;
  *) echo "installers.sh: no installer for $system (Windows: pack.sh)" >&2; exit 1 ;;
esac
