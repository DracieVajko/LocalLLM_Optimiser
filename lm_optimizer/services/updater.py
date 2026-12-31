"""GitHub update check for LLMOptimiser.

Only checks whether a newer release exists. The desktop window installs it.
Offline-safe: when GitHub cannot be reached, the result says so.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from lm_optimizer import __version__
from lm_optimizer.paths import is_frozen, resource_root

GITHUB_REPO = "DracieVajko/LocalLLM_Optimiser"
GITHUB_API = "https://api.github.com"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"


@dataclass
class UpdateInfo:
    current: str
    latest: str | None = None
    update_available: bool = False
    source: str = ""  # "release" | "tag" | "commit"
    url: str = ""
    download_url: str = ""
    notes: str = ""
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_version(v: str) -> tuple[int, ...]:
    """Parse a version string into a comparable tuple of ints."""
    v = (v or "").strip().lstrip("v").lstrip("V")
    parts = []
    for chunk in v.split("."):
        num = ""
        for ch in chunk:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def _http_get_json(url: str, timeout: float = 10.0) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "llmoptimiser-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def check_update(timeout: float = 10.0) -> UpdateInfo:
    """Check GitHub for a newer version. Never raises."""
    info = UpdateInfo(current=__version__)
    try:
        # Prefer the latest release.
        try:
            rel = _http_get_json(f"{GITHUB_API}/repos/{GITHUB_REPO}/releases/latest", timeout)
            tag = rel.get("tag_name") or rel.get("name") or ""
            if tag:
                info.latest = tag.lstrip("v").lstrip("V")
                info.source = "release"
                info.url = rel.get("html_url", "")
                info.download_url = rel.get("zipball_url", "")
                info.notes = (rel.get("body") or "")[:500]
        except Exception:
            # Fall back to the latest tag.
            tags = _http_get_json(f"{GITHUB_API}/repos/{GITHUB_REPO}/tags", timeout)
            if isinstance(tags, list) and tags:
                t = tags[0]
                tag = t.get("name", "")
                info.latest = tag.lstrip("v").lstrip("V")
                info.source = "tag"
                info.url = t.get("commit", {}).get("url", "")
                info.download_url = t.get("zipball_url", "")
    except Exception as e:
        info.error = f"GitHub unreachable: {e}"
        return info

    if info.latest and _parse_version(info.latest) > _parse_version(info.current):
        info.update_available = True
    return info


def apply_update(target_dir: str | None = None) -> dict[str, Any]:
    """Explain how this copy is updated. Never changes any file.

    The desktop window installs updates itself: it checks the SHA-256 checksum
    and stops the engine first. An engine that overwrites its own running files
    from an unchecked archive cannot do either.
    """
    info = check_update()
    result = {"success": False, "current": info.current, "latest": info.latest, "url": RELEASES_URL}
    if info.error:
        return {**result, "reason": info.error}
    if not info.update_available:
        return {**result, "reason": "You already have the newest version."}
    target = Path(target_dir).resolve() if target_dir else resource_root()
    if is_frozen():
        reason = "Open the LLMOptimiser window, then Settings > Shortcuts & about."
    elif (target / ".git").exists():
        reason = "This is a git checkout. Update it with: git pull --ff-only"
    else:
        reason = f"Download the new version from {RELEASES_URL}"
    return {**result, "reason": reason}


def main_check() -> None:
    info = check_update()
    print(f"Current version: {info.current}")
    if info.error:
        print(f"Error: {info.error}")
        return
    print(f"Latest version:  {info.latest or 'unknown'} ({info.source})")
    if info.update_available:
        print(f"UPDATE AVAILABLE: {info.current} -> {info.latest}")
        print(f"URL: {info.url}")
        if info.notes:
            print(f"Notes: {info.notes[:300]}")
    else:
        print("You are up to date.")
