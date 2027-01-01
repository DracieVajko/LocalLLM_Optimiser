"""Render an HTML artifact and decide whether it actually shows something.

Text checks cannot tell a finished page from a black canvas. This module takes a
screenshot through Chrome (via ``services.html_shot``) and measures the pixels
with ``services.png_stats``. It is used by the ``renders_content`` sandbox check
so a blank render can never score 1.00.

Chrome is a host capability: when no Chromium-based browser is installed the
check reports ``unavailable`` and the sandbox records it as skipped rather than
failing every model on a machine without a browser.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from lm_optimizer.services.png_stats import ImageStats, measure_png

#: The page is given time to run its JS and build a scene before capture.
DEFAULT_WAIT_S = 6.0


@dataclass
class RenderVerdict:
    ok: bool
    skipped: bool
    detail: str
    stats: ImageStats | None = None


def _console_detail(target: Path) -> str:
    """Short browser-console evidence captured next to a screenshot."""
    sidecar = target.with_name(target.name + ".console.txt")
    if not sidecar.is_file():
        return ""
    try:
        lines = [
            line.strip()
            for line in sidecar.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
            if line.strip()
        ]
    except OSError:
        return ""
    if not lines:
        return ""
    # The folder is no business of the model; the line number helps it.
    shown = re.sub(r"file:///[^\s)]*/", "", "; ".join(lines[:4]))
    return " | console: " + shown[:500]


def measure_html(
    html_path: Path,
    *,
    wait_s: float = DEFAULT_WAIT_S,
    width: int = 1280,
    height: int = 900,
    require: str = "content",
    keep: Path | None = None,
    play: bool = False,
) -> RenderVerdict:
    """Screenshot *html_path* and classify what was rendered.

    ``require="content"`` accepts anything that is not blank/flat;
    ``require="ok"`` additionally rejects a "weak" frame (sd < 6);
    ``require="canvas"`` measures the ``<canvas>`` element instead of the whole
    page, which is how a voxel task proves the island is drawn and not just a
    blue background with a title.
    """
    from lm_optimizer.services.html_shot import (
        ScreenshotError,
        SelectorNotFound,
        capture,
        find_browser,
    )

    if not html_path.exists():
        return RenderVerdict(False, False, f"missing {html_path.name}")
    if find_browser() is None:
        # Chrome is a host capability. A run that cannot be rendered is
        # skipped, never a pass and never a measured 0.0.
        return RenderVerdict(False, True, "no browser installed; render not verified")

    selector = "canvas" if require == "canvas" else None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        target = Path(tmp) / "render.png"
        try:
            capture(
                html_path.resolve().as_uri(),
                target,
                width=width,
                height=height,
                wait_s=wait_s,
                full_page=False,
                selector=selector,
                play=play,
            )
        except SelectorNotFound:
            return RenderVerdict(
                False,
                False,
                f"no <{selector}> element rendered" + _console_detail(target),
            )
        except ScreenshotError as exc:
            # Chrome/tool failure is host evidence, not a model quality result.
            return RenderVerdict(
                False,
                True,
                (f"skipped: screenshot failed: {exc}"[:200])
                + _console_detail(target),
            )
        if keep is not None:
            shutil.copyfile(target, keep)
        try:
            stats = measure_png(target)
        except (OSError, ValueError) as exc:
            return RenderVerdict(
                False, True, f"skipped: could not measure pixels: {exc}"[:200]
            )

        console_detail = _console_detail(target)

    if require in ("ok", "canvas"):
        ok = stats.verdict == "ok"
    else:
        ok = stats.has_content
    return RenderVerdict(ok, False, stats.detail() + console_detail, stats)


def renders_content(html_path: Path, **kwargs: object) -> tuple[bool | None, str]:
    """Sandbox custom-check signature: (passed, detail).

    ``None`` means the check could not run on this host (no browser); the
    scorer must drop it from the weight denominator and the runner must mark
    the run ``not_measured`` when a critical render check is unavailable.
    """
    verdict = measure_html(html_path, **kwargs)  # type: ignore[arg-type]
    if verdict.skipped:
        return None, "skipped: " + verdict.detail
    return verdict.ok, verdict.detail


async def renders_content_async(html_path: Path, **kwargs: object) -> tuple[bool, str]:
    """Same as :func:`renders_content` but safe inside the sandbox event loop.

    Chrome capture is blocking and starts its own loop, so it runs in a worker
    thread instead of the caller's loop.
    """
    import asyncio

    return await asyncio.to_thread(renders_content, html_path, **kwargs)


def vision_verify(
    html_path: Path,
    *,
    question: str = "Does this rendered page show a 3D voxel world with water, trees, and a house?",
    vision_model: str = "",
    wait_s: float = DEFAULT_WAIT_S,
    play: bool = False,
) -> tuple[bool | None, str]:
    """Optional vision-model verification of a rendered HTML artifact.

    Takes a screenshot and, when a vision model is configured, asks it to
    verify the scene. Returns ``(None, detail)`` when the check cannot run
    (no vision model or no browser) so the scorer excludes it. When a vision
    model *is* configured, screenshot and model errors fail closed.
    """
    if not vision_model:
        return None, "vision check skipped (no vision model configured)"
    from lm_optimizer.services.html_shot import (
        ScreenshotError,
        SelectorNotFound,
        capture,
        find_browser,
    )

    if find_browser() is None:
        return None, "vision check skipped (no browser)"
    if not html_path.exists():
        return False, "vision check: missing file"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        target = Path(tmp) / "render.png"
        try:
            capture(
                html_path.resolve().as_uri(),
                target,
                width=1280,
                height=900,
                wait_s=wait_s,
                full_page=False,
                selector="canvas",
                play=play,
            )
        except (ScreenshotError, SelectorNotFound) as exc:
            return False, f"vision check: screenshot failed: {exc}"[:200]
        if not target.exists():
            return False, "vision check: no screenshot produced"

        import base64

        img_b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        data_url = f"data:image/png;base64,{img_b64}"

        try:
            # Ask the backend the run is actually using. The old code always
            # constructed an LM Studio client, so a vision check silently failed
            # (fail closed) on Ollama, llama.cpp and Unsloth.
            import asyncio

            from lm_optimizer.config import config
            from lm_optimizer.services.backend_factory import create_backend_client

            async def _ask():
                client = await create_backend_client(
                    provider=getattr(config, "backend", "") or "lm-studio",
                    echo_probe=False,
                )
                try:
                    resp = await client.chat_completion(
                        model=vision_model,
                        input_text=question + " Answer YES or NO only.",
                        images=[data_url],
                        temperature=0.0,
                        max_output_tokens=16,
                    )
                    choices = resp.get("choices") or []
                    if choices:
                        text = (choices[0].get("message") or {}).get("content", "")
                        ok = re.match(r"^\W*yes\b", (text or "").lower()) is not None
                        return ok, f"vision: {text.strip()[:80]}"
                    return False, "vision: no response"
                finally:
                    await client.close()

            return asyncio.run(_ask())
        except Exception as exc:
            return False, f"vision check failed: {exc}"[:200]
