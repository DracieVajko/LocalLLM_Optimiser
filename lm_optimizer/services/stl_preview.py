"""Turn an STL file into a self-contained HTML preview.

An STL artifact is unreadable as text and cannot be shown by the browser as
a model, so the artifact viewer gets an inline SVG: the triangles are
projected isometrically, painter-sorted by depth and shaded by their normal.
Everything is generated locally - no three.js, no CDN, works offline.

``render_stl_html(path)`` returns one HTML document; ``stl_stats`` reuses the
topology measurements from :mod:`lm_optimizer.services.stl_check`.
"""

from __future__ import annotations

import html
import math
from pathlib import Path

from lm_optimizer.services.stl_check import StlStats, measure_stl

#: Cap on drawn triangles; beyond this the picture is sampled evenly.
MAX_TRIANGLES = 20_000
VIEW_W = 900
VIEW_H = 640
PAD = 40

_LIGHT = (0.45, -0.6, 0.65)


def _normalize(v: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / length, v[1] / length, v[2] / length)


def _project(p: tuple[float, float, float]) -> tuple[float, float, float]:
    """Isometric projection; the third value is depth for the painter sort."""
    x, y, z = p
    screen_x = (x - y) * math.cos(math.radians(30))
    screen_y = (x + y) * math.sin(math.radians(30)) - z
    return screen_x, screen_y, x + y + z


def _shade(normal: tuple[float, float, float]) -> str:
    light = tuple(a * b for a, b in zip(_normalize(normal), _LIGHT))
    intensity = max(0.0, sum(light))
    # Warm material ramp: dark bronze -> light gold.
    r = int(50 + 190 * intensity)
    g = int(40 + 165 * intensity)
    b = int(30 + 110 * intensity)
    return f"rgb({r},{g},{b})"


def _faces(path: Path):
    from lm_optimizer.services.stl_check import read_stl

    tris = read_stl(path)
    if len(tris) > MAX_TRIANGLES:
        step = len(tris) / MAX_TRIANGLES
        tris = [tris[int(i * step)] for i in range(MAX_TRIANGLES)]
    return tris


def render_stl_html(path: Path, stats: StlStats | None = None) -> str:
    """Render one STL file as an inline-SVG HTML document."""
    stats = stats or measure_stl(path)
    tris = _faces(path)

    projected = []
    for a, b, c in tris:
        pa, pb, pc = _project(a), _project(b), _project(c)
        normal = _normalize(
            (
                (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]),
                (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
                (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]),
            )
        )
        depth = (pa[2] + pb[2] + pc[2]) / 3.0
        projected.append((depth, pa, pb, pc, normal))

    xs = [p[0] for _d, *pts, _n in projected for p in pts]
    ys = [p[1] for _d, *pts, _n in projected for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 1e-9)
    span_y = max(max_y - min_y, 1e-9)
    scale = min((VIEW_W - 2 * PAD) / span_x, (VIEW_H - 2 * PAD) / span_y)
    offset_x = (VIEW_W - span_x * scale) / 2 - min_x * scale
    offset_y = (VIEW_H - span_y * scale) / 2 - min_y * scale

    def point(p) -> tuple[float, float]:
        # SVG y grows downwards; the projection grows upwards.
        return p[0] * scale + offset_x, VIEW_H - (p[1] * scale + offset_y)

    polygons = []
    for _depth, pa, pb, pc, normal in sorted(projected, key=lambda item: item[0]):
        (x1, y1), (x2, y2), (x3, y3) = point(pa), point(pb), point(pc)
        polygons.append(
            f'<polygon points="{x1:.1f},{y1:.1f} {x2:.1f},{y2:.1f} {x3:.1f},{y3:.1f}" '
            f'fill="{_shade(normal)}" stroke="rgba(0,0,0,.25)" stroke-width=".3"/>'
        )

    name = html.escape(path.name)
    size = " x ".join(f"{v:.1f}" for v in stats.size)
    verdict = "watertight" if stats.watertight else "NOT watertight"
    body = "\n".join(polygons)
    return (
        "<!doctype html><meta charset=\"utf-8\">"
        f"<title>{name}</title>"
        "<style>"
        ":root{color-scheme:dark}"
        "body{margin:0;font:13px/1.5 system-ui,sans-serif;background:#0f1115;color:#e6e6e6}"
        ".bar{display:flex;gap:18px;flex-wrap:wrap;padding:10px 14px;"
        "font:600 12px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;"
        "background:#1b1f27;color:#9aa4b2;border-bottom:1px solid #2a3040}"
        ".bar b{color:#e6e6e6}"
        ".ok{color:#7ee2a8}.bad{color:#ff9b9b}"
        "svg{display:block;width:100%;height:auto;max-height:calc(100vh - 44px)}"
        "</style>"
        f'<div class="bar"><span>{name}</span>'
        f"<span>triangles <b>{stats.triangles}</b></span>"
        f"<span>components <b>{stats.components}</b></span>"
        f'<span class="{"ok" if stats.watertight else "bad"}">{verdict}</span>'
        f"<span>volume <b>{stats.volume:,.1f}</b> mm3</span>"
        f"<span>bbox <b>{size}</b> mm</span></div>"
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {VIEW_W} {VIEW_H}" '
        f'role="img" aria-label="{name} isometric preview">{body}</svg>'
    )
