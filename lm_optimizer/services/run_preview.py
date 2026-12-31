"""PNG previews of generated files, drawn once and then kept in ``data/previews``."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

from lm_optimizer.paths import data_default
from lm_optimizer.services.temp_files import temp_folder

#: Bump when the pictures should be drawn again.
_VERSION = 1
_KEEP = 200
#: A browser is heavy: one at a time.
drawing = threading.Lock()


def _source(file_path: str) -> Path:
    for root in (Path("results/sandbox"), Path("results/bakeoff")):
        base = root.resolve()
        path = (base / file_path.replace("\\", "/")).resolve()
        if path.is_relative_to(base) and path.is_file():
            return path
    raise FileNotFoundError(file_path)


def preview_png(file_path: str) -> bytes:
    """Raises FileNotFoundError, ValueError (kind) or ScreenshotError (no browser)."""
    from lm_optimizer.services.html_shot import capture

    source = _source(file_path)
    kind = source.suffix.lower()
    if kind not in (".html", ".htm", ".stl"):
        raise ValueError("only pages and STL parts have a preview")
    stat = source.stat()
    key = f"{_VERSION}|{source}|{stat.st_mtime_ns}|{stat.st_size}"
    folder = data_default("previews")
    target = folder / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.png"
    with drawing:
        if not target.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            with temp_folder("preview") as work:
                page = source
                if kind == ".stl":
                    from lm_optimizer.services.stl_preview import render_stl_html

                    page = Path(work) / "part.html"
                    page.write_text(render_stl_html(source), encoding="utf-8")
                shot = Path(work) / "shot.png"
                capture(page.resolve().as_uri(), shot, width=1280, height=800, wait_s=2.5, full_page=False)
                target.write_bytes(shot.read_bytes())
            kept = sorted(folder.glob("*.png"), key=lambda path: path.stat().st_mtime)
            for old in kept[:-_KEEP]:
                old.unlink(missing_ok=True)
        return target.read_bytes()
