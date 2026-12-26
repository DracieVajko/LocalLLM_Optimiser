"""Register LLMOptimiser in the operating system's app launcher and search.

The installer is intentionally dependency-free and writes only per-user
entries:

* Windows: a Start Menu shortcut (``LLMOptimiser.lnk``) plus a hidden VBScript
  launcher, so Windows Search / the Start menu finds the app by name and
  starts the desktop window with the project's virtualenv Python on PATH.
* macOS: a per-user ``~/Applications/LLMOptimiser.app`` bundle, indexed by
  Spotlight.
* Linux: an XDG ``~/.local/share/applications/llmoptimiser.desktop`` entry
  with an icon and a small launcher script.

The source tree, model files and user data are never modified. Removing the
entry is the job of :func:`uninstall_app`.
"""

from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from lm_optimizer import __version__

APP_NAME = "LLMOptimiser"
APP_BUNDLE_ID = "com.llmoptimiser.app"
DESKTOP_FILE_NAME = "llmoptimiser.desktop"
LAUNCHER_SCRIPT_NAME = "llmoptimiser-launch"

PlatformName = Literal["windows", "macos", "linux"]


class AppIntegrationError(RuntimeError):
    """The OS launcher entry could not be created or removed."""


@dataclass
class AppInstallResult:
    """Outcome of an install/uninstall operation."""

    platform: PlatformName
    app_name: str = APP_NAME
    target: str = ""
    method: str = ""
    installed_paths: list[Path] = field(default_factory=list)
    removed_paths: list[Path] = field(default_factory=list)
    dry_run: bool = False
    messages: list[str] = field(default_factory=list)


def normalize_platform(platform: str | None = None) -> PlatformName:
    """Map ``sys.platform`` values and friendly aliases onto three platforms."""
    raw = (platform or sys.platform).strip().lower()
    if raw in {"win32", "windows", "win"}:
        return "windows"
    if raw in {"darwin", "macos", "mac", "osx"}:
        return "macos"
    if raw in {"linux", "linux2", "gnu/linux"}:
        return "linux"
    raise AppIntegrationError(  # noqa: TRY003
            f"Unsupported platform for app launcher: {platform!r}"
        )


def repo_root_from_module() -> Path | None:
    """Return the checkout root when running from a source checkout."""
    root = Path(__file__).resolve().parents[2]
    if (root / "pyproject.toml").is_file() and (root / "lm_optimizer").is_dir():
        return root
    return None


def find_desktop_binary(platform: PlatformName, repo_root: Path | None) -> Path | None:
    """Locate the native desktop shell if it is built/installed."""
    exe_name = "llm-optimiser-desktop.exe" if platform == "windows" else "llm-optimiser-desktop"
    candidates: list[Path] = []
    if repo_root is not None:
        candidates.extend(
            [
                repo_root / exe_name,
                repo_root / "desktop" / "target" / "release" / exe_name,
                repo_root / "desktop" / "target" / "debug" / exe_name,
            ]
        )
    # On Windows ``shutil.which`` also searches the current directory and then
    # returns a relative path. A shortcut must not depend on (or trust) whatever
    # folder the command was started from, so only absolute PATH hits count.
    found = shutil.which(exe_name)
    if found and Path(found).is_absolute() and Path(found).parent != Path.cwd():
        candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _assets_dir(repo_root: Path | None) -> Path | None:
    if repo_root is not None and (repo_root / "assets").is_dir():
        return repo_root / "assets"
    return None


def _icon_path(repo_root: Path | None, name: str) -> Path | None:
    assets = _assets_dir(repo_root)
    if assets is None:
        return None
    candidate = assets / name
    return candidate if candidate.is_file() else None


def _home(home: Path | None) -> Path:
    return Path(home) if home is not None else Path.home()


def _write_text(
    path: Path,
    content: str,
    *,
    dry_run: bool,
    executable: bool = False,
) -> None:
    if dry_run:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        if executable:
            mode = path.stat().st_mode
            path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError as exc:
        raise AppIntegrationError(f"Cannot write {path}: {exc}") from exc  # noqa: TRY003


def _copy_file(source: Path, destination: Path, *, dry_run: bool, executable: bool = False) -> None:
    if dry_run:
        return
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if executable:
            mode = destination.stat().st_mode
            destination.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError as exc:
        raise AppIntegrationError(  # noqa: TRY003
            f"Cannot copy {source} -> {destination}: {exc}"
        ) from exc


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _run_optional(command: list[str]) -> bool:
    """Run a best-effort system integration helper."""
    executable = shutil.which(command[0])
    if executable is None:
        return False
    try:
        result = subprocess.run(
            [executable, *command[1:]],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _create_windows_shortcut(  # noqa: PLR0913
    shortcut_path: Path,
    target_path: Path | str,
    *,
    arguments: str = "",
    working_directory: Path,
    description: str,
    icon_path: Path | None = None,
) -> None:
    """Create a .lnk using WScript.Shell through Windows PowerShell."""
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell is None:
        raise AppIntegrationError(  # noqa: TRY003
            "Windows PowerShell was not found; cannot create .lnk shortcuts"
        )
    icon_line = ""
    if icon_path is not None:
        icon_line = f"$link.IconLocation = {_ps_quote(str(icon_path))} + ',0'\n"
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$lnk = {_ps_quote(str(shortcut_path))}\n"
        "$dir = Split-Path -Parent $lnk\n"
        "if (-not (Test-Path -LiteralPath $dir)) { "
        "New-Item -ItemType Directory -Force -Path $dir | Out-Null }\n"
        "$shell = New-Object -ComObject WScript.Shell\n"
        "$link = $shell.CreateShortcut($lnk)\n"
        f"$link.TargetPath = {_ps_quote(str(target_path))}\n"
        f"$link.Arguments = {_ps_quote(arguments)}\n"
        f"$link.WorkingDirectory = {_ps_quote(str(working_directory))}\n"
        f"$link.Description = {_ps_quote(description)}\n"
        f"{icon_line}"
        "$link.Save()\n"
    )
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AppIntegrationError(  # noqa: TRY003
            f"Cannot run PowerShell for the shortcut: {exc}"
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise AppIntegrationError(  # noqa: TRY003
            f"PowerShell could not create {shortcut_path}: {detail}"
        )


def _vbs_string(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _windows_launcher_vbs(
    *,
    repo_root: Path | None,
    desktop_binary: Path | None,
) -> str:
    """Hidden VBScript that launches the native desktop window.

    There is no browser/Web UI fallback: when the Rust desktop binary is
    missing the launcher explains how to build it.
    """
    repo = str(repo_root) if repo_root is not None else "."
    lines = [
        "Option Explicit",
        "Dim shell, fso, repo, exe",
        'Set shell = CreateObject("WScript.Shell")',
        'Set fso = CreateObject("Scripting.FileSystemObject")',
        f"repo = {_vbs_string(repo)}",
        "If fso.FolderExists(repo) Then shell.CurrentDirectory = repo",
    ]
    if desktop_binary is not None:
        lines.extend(
            [
                f"exe = {_vbs_string(str(desktop_binary))}",
                "If fso.FileExists(exe) Then",
                '  shell.Run """" & exe & """", 1, False',
                "  WScript.Quit 0",
                "End If",
            ]
        )
    lines.extend(
        [
            'MsgBox "The native LLMOptimiser desktop binary was not found." & vbCrLf & _',
            '  "Build it with desktop\\build.ps1 (or desktop/build.sh), " & _',
            '  "then run install-app again.", vbExclamation, "LLMOptimiser"',
        ]
    )
    return "\r\n".join(lines) + "\r\n"


def _install_windows(
    *,
    home: Path | None,
    repo_root: Path | None,
    desktop_shortcut: bool,
    dry_run: bool,
) -> AppInstallResult:
    base = _home(home)
    if home is None:
        appdata = Path(os.environ.get("APPDATA", str(base / "AppData" / "Roaming")))
        local_appdata = Path(os.environ.get("LOCALAPPDATA", str(base / "AppData" / "Local")))
    else:
        appdata = base / "AppData" / "Roaming"
        local_appdata = base / "AppData" / "Local"
    start_menu = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    shortcut = start_menu / f"{APP_NAME}.lnk"
    desktop_link = base / "Desktop" / f"{APP_NAME}.lnk"
    wrapper_dir = local_appdata / APP_NAME
    launcher = wrapper_dir / f"{APP_NAME}.vbs"
    desktop_binary = find_desktop_binary("windows", repo_root)
    workdir = repo_root if repo_root is not None else wrapper_dir
    result = AppInstallResult(
        platform="windows",
        target=str(desktop_binary) if desktop_binary is not None else "python web UI",
        method="Start Menu shortcut (LLMOptimiser.lnk)",
        dry_run=dry_run,
    )

    _write_text(
        launcher,
        _windows_launcher_vbs(repo_root=repo_root, desktop_binary=desktop_binary),
        dry_run=dry_run,
    )
    result.installed_paths.append(launcher)

    icon = _icon_path(repo_root, "llmoptimiser.ico")
    if icon is None and desktop_binary is not None:
        icon = desktop_binary
    wscript = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "wscript.exe"
    target: Path | str = wscript if wscript.exists() else "wscript.exe"
    arguments = f'"{launcher}"'
    description = "LLMOptimiser - local LLM optimization workbench"

    shortcuts = [shortcut]
    if desktop_shortcut:
        shortcuts.append(desktop_link)
    for link in shortcuts:
        if not dry_run:
            _create_windows_shortcut(
                link,
                target,
                arguments=arguments,
                working_directory=workdir,
                description=description,
                icon_path=icon,
            )
        result.installed_paths.append(link)

    result.messages.append(
        "Windows Search / Start menu: type 'LLMOptimiser' to open the app."
        if not dry_run
        else "Would register the Start Menu shortcut."
    )
    return result


def _posix_str(path: Path) -> str:
    return path.as_posix()


def _sh_quote(value: str) -> str:
    return shlex.quote(value)


def _macos_launcher_script(
    *,
    repo_root: Path | None,
    desktop_binary_name: str,
) -> str:
    repo = _posix_str(repo_root) if repo_root is not None else ""
    message = (
        "The native LLMOptimiser binary is missing from the app bundle. "
        "Build desktop/ with ./build.sh, then run install-app again."
    )
    dialog = (
        f"display dialog {_sh_quote(message)} buttons {{\"OK\"}} "
        'with icon caution with title "LLMOptimiser"'
    )
    return f"""#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
REPO={_sh_quote(repo)}
if [ -x "$DIR/{desktop_binary_name}" ]; then
  if [ -n "$REPO" ] && [ -d "$REPO/.venv/bin" ]; then
    export PATH="$REPO/.venv/bin:$PATH"
  fi
  if [ -n "$REPO" ]; then
    export LM_OPTIMIZER_HOME="${{LM_OPTIMIZER_HOME:-$REPO}}"
  fi
  exec "$DIR/{desktop_binary_name}" "$@"
fi
osascript -e {_sh_quote(dialog)} >/dev/null 2>&1 || true
exit 1
"""


def _install_macos(
    *,
    home: Path | None,
    repo_root: Path | None,
    desktop_shortcut: bool,
    dry_run: bool,
) -> AppInstallResult:
    del desktop_shortcut  # macOS apps live in Applications; no separate shortcut.
    base = _home(home)
    app = base / "Applications" / f"{APP_NAME}.app"
    contents = app / "Contents"
    macos_dir = contents / "MacOS"
    wrapper = macos_dir / APP_NAME
    bundled_binary = macos_dir / "llm-optimiser-desktop"
    info_plist = contents / "Info.plist"
    desktop_binary = find_desktop_binary("macos", repo_root)
    result = AppInstallResult(
        platform="macos",
        target=str(desktop_binary) if desktop_binary is not None else "python web UI",
        method=f"{app} bundle (Spotlight)",
        dry_run=dry_run,
    )

    plist = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIdentifier": APP_BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSMinimumSystemVersion": "11.0",
        "LSApplicationCategoryType": "public.app-category.developer-tools",
        "NSHighResolutionCapable": True,
    }
    plist_bytes = plistlib.dumps(plist, fmt=plistlib.FMT_XML, sort_keys=False)
    if not dry_run:
        try:
            contents.mkdir(parents=True, exist_ok=True)
            info_plist.write_bytes(plist_bytes)
        except OSError as exc:
            raise AppIntegrationError(f"Cannot write {info_plist}: {exc}") from exc  # noqa: TRY003
    if desktop_binary is not None:
        _copy_file(desktop_binary, bundled_binary, dry_run=dry_run, executable=True)
        result.installed_paths.append(bundled_binary)
    _write_text(
        wrapper,
        _macos_launcher_script(
            repo_root=repo_root,
            desktop_binary_name="llm-optimiser-desktop",
        ),
        dry_run=dry_run,
        executable=True,
    )
    result.installed_paths.extend([info_plist, wrapper, app])
    if not dry_run:
        lsregister = Path(
            "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
            "LaunchServices.framework/Support/lsregister"
        )
        if lsregister.is_file():
            _run_optional([str(lsregister), "-f", str(app)])
    result.messages.append(
        f"Spotlight / Launchpad: open '{APP_NAME}' from {app}."
        if not dry_run
        else "Would create the macOS application bundle."
    )
    return result


def _linux_desktop_entry(
    *,
    launcher: Path,
    working_directory: Path,
    icon_name: str,
) -> str:
    def exec_quote(value: str) -> str:
        escaped = (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("`", "\\`")
            .replace("$", "\\$")
        )
        return f'"{escaped}"'

    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Version=1.0",
            f"Name={APP_NAME}",
            "GenericName=Local LLM Optimization Workbench",
            "Comment=Benchmark and optimize local LLMs (LM Studio, Unsloth, Ollama)",
            f"Exec={exec_quote(_posix_str(launcher))}",
            f"Path={_posix_str(working_directory)}",
            f"Icon={icon_name}",
            "Terminal=false",
            "Categories=Development;Science;Utility;",
            "Keywords=LLM;LLMOptimiser;LM Studio;Unsloth;Ollama;benchmark;optimizer;",
            "StartupNotify=true",
        ]
    ) + "\n"


def _linux_launcher_script(
    *,
    repo_root: Path | None,
    desktop_binary: Path | None,
) -> str:
    repo = _posix_str(repo_root) if repo_root is not None else ""
    binary = _posix_str(desktop_binary) if desktop_binary is not None else ""
    message = (
        "The native LLMOptimiser binary was not found. "
        "Build desktop/ with ./build.sh, then run install-app again."
    )
    launch = (
        f"""if [ -x {_sh_quote(binary)} ]; then
  if [ -n "$REPO" ] && [ -d "$REPO/.venv/bin" ]; then
    export PATH="$REPO/.venv/bin:$PATH"
  fi
  if [ -n "$REPO" ]; then
    export LM_OPTIMIZER_HOME="${{LM_OPTIMIZER_HOME:-$REPO}}"
  fi
  exec {_sh_quote(binary)} "$@"
fi
"""
        if binary
        else ""
    )
    return f"""#!/bin/sh
set -e
REPO={_sh_quote(repo)}
{launch}MSG={_sh_quote(message)}
if command -v zenity >/dev/null 2>&1; then
  zenity --error --title=LLMOptimiser --text="$MSG" >/dev/null 2>&1 || true
elif command -v kdialog >/dev/null 2>&1; then
  kdialog --error "$MSG" --title LLMOptimiser >/dev/null 2>&1 || true
else
  echo "$MSG" >&2
fi
exit 1
"""


def _install_linux(
    *,
    home: Path | None,
    repo_root: Path | None,
    desktop_shortcut: bool,
    dry_run: bool,
) -> AppInstallResult:
    del desktop_shortcut  # the application menu entry is the launcher.
    base = _home(home)
    if home is None:
        data_home = Path(os.environ.get("XDG_DATA_HOME", str(base / ".local" / "share")))
    else:
        data_home = base / ".local" / "share"
    applications = data_home / "applications"
    desktop_file = applications / DESKTOP_FILE_NAME
    launcher_dir = data_home / "llmoptimiser"
    launcher = launcher_dir / LAUNCHER_SCRIPT_NAME
    icon_dest = data_home / "icons" / "hicolor" / "scalable" / "apps" / "llmoptimiser.svg"
    icon_source = _icon_path(repo_root, "llmoptimiser.svg")
    desktop_binary = find_desktop_binary("linux", repo_root)
    working_directory = repo_root if repo_root is not None else launcher_dir
    result = AppInstallResult(
        platform="linux",
        target=str(desktop_binary) if desktop_binary is not None else "python web UI",
        method="XDG application menu entry (llmoptimiser.desktop)",
        dry_run=dry_run,
    )
    if icon_source is not None:
        _copy_file(icon_source, icon_dest, dry_run=dry_run)
        result.installed_paths.append(icon_dest)
    icon_name = "llmoptimiser" if icon_source is not None else "utilities-terminal"
    _write_text(
        launcher,
        _linux_launcher_script(
            repo_root=repo_root,
            desktop_binary=desktop_binary,
        ),
        dry_run=dry_run,
        executable=True,
    )
    _write_text(
        desktop_file,
        _linux_desktop_entry(
            launcher=launcher,
            working_directory=working_directory,
            icon_name=icon_name,
        ),
        dry_run=dry_run,
    )
    result.installed_paths.extend([launcher, desktop_file])
    if not dry_run:
        _run_optional(["update-desktop-database", str(applications)])
        _run_optional(["gtk-update-icon-cache", "-q", "-t", str(data_home / "icons" / "hicolor")])
    result.messages.append(
        f"App launcher / search: type '{APP_NAME}' in the applications menu."
        if not dry_run
        else "Would create the XDG desktop entry."
    )
    return result


def install_app(
    platform: str | None = None,
    *,
    home: Path | None = None,
    repo_root: Path | None = None,
    desktop_shortcut: bool = False,
    dry_run: bool = False,
) -> AppInstallResult:
    """Register LLMOptimiser in the current user's app launcher/search."""
    resolved = normalize_platform(platform)
    root = repo_root if repo_root is not None else repo_root_from_module()
    if resolved == "windows":
        return _install_windows(
            home=home,
            repo_root=root,
            desktop_shortcut=desktop_shortcut,
            dry_run=dry_run,
        )
    if resolved == "macos":
        return _install_macos(
            home=home,
            repo_root=root,
            desktop_shortcut=desktop_shortcut,
            dry_run=dry_run,
        )
    return _install_linux(
        home=home,
        repo_root=root,
        desktop_shortcut=desktop_shortcut,
        dry_run=dry_run,
    )


def _remove_path(path: Path, *, dry_run: bool) -> bool:
    """Delete a file, shortcut or directory tree; return True if it existed."""
    if not path.exists() and not path.is_symlink():
        return False
    if dry_run:
        return True
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as exc:
        raise AppIntegrationError(f"Cannot remove {path}: {exc}") from exc  # noqa: TRY003
    return True


def _uninstall_targets(
    resolved: PlatformName,
    base: Path,
    home: Path | None,
    desktop_shortcut: bool,
) -> tuple[list[Path], list[Path], Path | None]:
    """Return (files, directories, applications_dir) to remove for a platform."""
    applications: Path | None = None
    if resolved == "windows":
        if home is None:
            appdata = Path(os.environ.get("APPDATA", str(base / "AppData" / "Roaming")))
            local_appdata = Path(os.environ.get("LOCALAPPDATA", str(base / "AppData" / "Local")))
        else:
            appdata = base / "AppData" / "Roaming"
            local_appdata = base / "AppData" / "Local"
        start_menu = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        candidates = [
            start_menu / f"{APP_NAME}.lnk",
            local_appdata / APP_NAME / f"{APP_NAME}.vbs",
        ]
        if desktop_shortcut:
            candidates.append(base / "Desktop" / f"{APP_NAME}.lnk")
        return candidates, [local_appdata / APP_NAME], None
    if resolved == "macos":
        return [base / "Applications" / f"{APP_NAME}.app"], [], None
    if home is None:
        data_home = Path(os.environ.get("XDG_DATA_HOME", str(base / ".local" / "share")))
    else:
        data_home = base / ".local" / "share"
    applications = data_home / "applications"
    candidates = [
        applications / DESKTOP_FILE_NAME,
        data_home / "icons" / "hicolor" / "scalable" / "apps" / "llmoptimiser.svg",
    ]
    return candidates, [data_home / "llmoptimiser"], applications


def uninstall_app(
    platform: str | None = None,
    *,
    home: Path | None = None,
    repo_root: Path | None = None,
    desktop_shortcut: bool = False,
    dry_run: bool = False,
) -> AppInstallResult:
    """Remove the per-user launcher entries created by :func:`install_app`."""
    del repo_root
    resolved = normalize_platform(platform)
    base = _home(home)
    result = AppInstallResult(
        platform=resolved,
        method="remove launcher entries",
        dry_run=dry_run,
    )
    candidates, directories, applications = _uninstall_targets(
        resolved, base, home, desktop_shortcut
    )
    paths = [*candidates, *directories]
    removed = [path for path in paths if _remove_path(path, dry_run=dry_run)]
    result.removed_paths = removed
    if resolved == "linux" and applications is not None and not dry_run:
        _run_optional(["update-desktop-database", str(applications)])
    if dry_run:
        result.messages.append(f"Would remove {len(removed)} launcher path(s).")
    elif removed:
        result.messages.append(f"Removed {len(removed)} launcher path(s).")
    else:
        result.messages.append("No LLMOptimiser launcher entries were found.")
    return result
