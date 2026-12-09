# Build the desktop shell and place its runtime pieces next to the exe.
#
# The MSVC toolchain needs Visual Studio Build Tools; the GNU toolchain needs
# MinGW-w64 on PATH (WinLibs: winget install BrechtSanders.WinLibs.POSIX.MSVCRT).
param(
    [string]$Toolchain = "stable-x86_64-pc-windows-gnu"
)

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    cargo "+$Toolchain" build --release
    if ($LASTEXITCODE -ne 0) { throw "cargo build failed" }

    $loader = Get-ChildItem "$env:USERPROFILE\.cargo\registry\src" -Recurse `
        -Filter "WebView2Loader.dll" -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match "x64" } | Select-Object -First 1
    if ($loader) {
        Copy-Item $loader.FullName "target\release\" -Force
        Write-Host "copied $($loader.Name) next to the exe"
    } else {
        Write-Warning "WebView2Loader.dll not found in the cargo registry"
    }
    Write-Host "built: $PSScriptRoot\target\release\llm-optimiser-desktop.exe"
}
finally {
    Pop-Location
}
