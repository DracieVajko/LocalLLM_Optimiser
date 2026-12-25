# Build the native desktop front-end (pure Rust / egui; no WebView, no WebUI shell).
#
# The MSVC toolchain needs Visual Studio Build Tools; the GNU toolchain needs
# MinGW-w64 on PATH (WinLibs: winget install BrechtSanders.WinLibs.POSIX.MSVCRT).
param(
    [string]$Toolchain = ""
)

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
$previousFlags = $env:CARGO_ENCODED_RUSTFLAGS
try {
    # Keep the builder's home folder and checkout path out of the binary.
    $cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $HOME ".cargo" }
    $flags = @($previousFlags, "--remap-path-prefix=$cargoHome=cargo", "--remap-path-prefix=$PSScriptRoot=desktop") | Where-Object { $_ }
    $env:CARGO_ENCODED_RUSTFLAGS = $flags -join [char]0x1f
    if ($Toolchain) {
        cargo "+$Toolchain" build --release
    } else {
        cargo build --release
    }
    if ($LASTEXITCODE -ne 0) { throw "cargo build failed" }
    Write-Host "built: $PSScriptRoot\target\release\llm-optimiser-desktop.exe"
}
finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $previousFlags
    Pop-Location
}
