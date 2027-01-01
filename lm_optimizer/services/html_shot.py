"""Deterministic HTML screenshots through the Chrome DevTools Protocol.

The plain ``chrome --headless --screenshot`` flag captures the page the moment
the load event fires, so Three.js scenes that build terrain asynchronously and
pages with entry animations are photographed half-rendered. This helper drives
Chrome over CDP instead: it waits for the load event, waits an extra settle
delay, then captures the full page. WebGL runs on SwiftShader, so it works on a
machine without a usable GPU.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import subprocess
import time
from pathlib import Path

import httpx
import psutil
from websockets.exceptions import WebSocketException

from lm_optimizer.paths import which
from lm_optimizer.services.temp_files import temp_folder

logger = logging.getLogger(__name__)

CHROME_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path("/usr/bin/google-chrome"),
    Path("/usr/bin/google-chrome-stable"),
    Path("/usr/bin/chromium"),
    Path("/usr/bin/chromium-browser"),
    Path("/usr/bin/microsoft-edge"),
    Path("/usr/bin/microsoft-edge-stable"),
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
)

BROWSER_BINARY_NAMES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
    "microsoft-edge", "microsoft-edge-stable", "chrome", "msedge",
)

MAX_HEIGHT = 8000


class ScreenshotError(RuntimeError):
    """Chrome could not be launched or did not answer on the DevTools port."""


class SelectorNotFound(ScreenshotError):
    """The requested element (e.g. ``canvas``) is not in the document."""


#: Model HTML must never reach the host's loopback services (the app API or
#: LM Studio). Only the pinned CDN hosts used by the Three.js task are allowed.
HOST_RESOLVER_RULES = (
    "--host-resolver-rules=MAP * ~NOTFOUND, "
    "EXCLUDE cdn.jsdelivr.net, EXCLUDE unpkg.com, EXCLUDE cdnjs.cloudflare.com"
)


def find_browser() -> Path | None:
    import os

    from lm_optimizer.services.component_paths import configured_path

    saved = configured_path("browser")
    if saved:
        return Path(saved)

    env_path = os.environ.get("CHROME_PATH") or os.environ.get("BROWSER_PATH")
    if env_path:
        p = Path(env_path)
        if p.exists():
            return p
        logger.warning("CHROME_PATH/BROWSER_PATH does not exist: %s", env_path)

    for name in BROWSER_BINARY_NAMES:
        resolved = which(name)
        if resolved:
            return Path(resolved)

    for candidate in CHROME_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def capture(
    url: str,
    out: Path,
    *,
    width: int = 1280,
    height: int = 900,
    wait_s: float = 4.0,
    full_page: bool = True,
    debug: bool = False,
    selector: str | None = None,
    browser: Path | None = None,
    launch_timeout_s: float = 20.0,
) -> Path:
    """Screenshot ``url`` into ``out`` and return the path.

    ``selector`` clips the screenshot to one element (e.g. ``"canvas"``), which
    is how the voxel tasks check that the rendered scene exists instead of
    measuring the page chrome around it.
    """
    browser = browser or find_browser()
    if browser is None:
        raise ScreenshotError("no Chromium-based browser found")
    out.parent.mkdir(parents=True, exist_ok=True)

    with temp_folder("browser") as profile:
        proc = subprocess.Popen(
            [
                str(browser),
                "--headless=new",
                "--hide-scrollbars",
                "--enable-unsafe-swiftshader",
                "--use-angle=swiftshader",
                "--ignore-gpu-blocklist",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-background-networking",
                "--disable-sync",
                "--no-first-run",
                "--disable-default-apps",
                # Model-written HTML is untrusted. Keep it away from local
                # files and from arbitrary network hosts; only the CDN hosts
                # used by the Three.js task remain reachable.
                HOST_RESOLVER_RULES,
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                f"--window-size={width},{height}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Its own temporary files belong into the folder that is removed.
            env={**os.environ, "TEMP": profile, "TMP": profile, "TMPDIR": profile},
        )
        try:
            port = _wait_for_port(
                Path(profile) / "DevToolsActivePort", launch_timeout_s, proc
            )
            asyncio.run(
                _shoot(
                    port,
                    url,
                    out,
                    width=width,
                    height=height,
                    wait_s=wait_s,
                    full_page=full_page,
                    debug=debug,
                    selector=selector,
                )
            )
        except (TimeoutError, OSError, httpx.HTTPError, WebSocketException) as exc:
            # A slow or vanished browser is a failed screenshot. Letting the raw
            # error out would end the whole sandbox run without a result.
            reason = str(exc) or "the browser did not answer in time"
            raise ScreenshotError(f"{type(exc).__name__}: {reason}") from exc
        finally:
            _close(proc)

    if not out.exists() or out.stat().st_size == 0:
        raise ScreenshotError(f"chrome produced no image for {url}")
    return out


def _close(proc: subprocess.Popen) -> None:
    """End the browser with its helper processes.

    A helper that still runs holds the profile open, and it could not be removed.
    """
    family: list[psutil.Process] = []
    try:
        browser = psutil.Process(proc.pid)
        family = [*browser.children(recursive=True), browser]
    except psutil.Error:
        pass
    for process in family:
        try:
            process.terminate()
        except psutil.Error:
            continue
    _, alive = psutil.wait_procs(family, timeout=5)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            continue
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def _note_event(reply: dict, notes: list[str]) -> None:
    method = reply.get("method", "")
    params = reply.get("params") or {}
    if method == "Runtime.exceptionThrown":
        details = params.get("exceptionDetails") or {}
        text = details.get("text") or ""
        exception = (details.get("exception") or {}).get("description") or ""
        notes.append(f"EXCEPTION {text} {exception}".strip())
    elif method == "Runtime.consoleAPICalled":
        kind = params.get("type", "log")
        args = " ".join(
            str(arg.get("value") if "value" in arg else arg.get("description", ""))
            for arg in params.get("args") or []
        )
        notes.append(f"{kind}: {args}")
    elif method == "Log.entryAdded":
        entry = params.get("entry") or {}
        notes.append(f"{entry.get('level')}: {entry.get('text')} {entry.get('url', '')}".strip())


def _read_port(port_file: Path) -> str | None:
    """Read Chrome's DevTools port file.

    Chrome keeps the file open while it starts, so a concurrent read can fail
    with a sharing violation on Windows (``PermissionError``). That is a
    transient condition: return ``None`` and let the caller retry.
    """
    try:
        return port_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _wait_for_port(port_file: Path, timeout_s: float, proc=None) -> int:
    """Wait for Chrome to publish its DevTools port.

    ``proc`` (optional) is the browser process: if it dies while we wait, the
    wait ends immediately with a clear error instead of burning the timeout.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        content = _read_port(port_file)
        if content:
            lines = content.splitlines()
            if lines and lines[0].strip().isdigit():
                return int(lines[0].strip())
        if proc is not None and proc.poll() is not None:
            raise ScreenshotError("chrome exited before opening a DevTools port")
        time.sleep(0.1)
    raise ScreenshotError("chrome did not open a DevTools port")


async def _shoot(
    port: int,
    url: str,
    out: Path,
    *,
    width: int,
    height: int,
    wait_s: float,
    full_page: bool,
    debug: bool = False,
    selector: str | None = None,
) -> None:
    from websockets.asyncio.client import connect

    targets = httpx.get(f"http://127.0.0.1:{port}/json/list", timeout=10).json()
    page = next((t for t in targets if t.get("type") == "page"), None)
    if page is None:
        raise ScreenshotError("chrome exposed no page target")

    async with connect(page["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024) as ws:
        counter = 0
        notes: list[str] = []

        async def call(method: str, **params: object) -> dict:
            nonlocal counter
            counter += 1
            message_id = counter
            await ws.send(
                json.dumps({"id": message_id, "method": method, "params": params})
            )
            deadline = time.monotonic() + 60
            while True:
                # Events of a noisy page must not extend the wait for the answer.
                left = max(0.0, deadline - time.monotonic())
                reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=left))
                if reply.get("id") == message_id:
                    if "error" in reply:
                        raise ScreenshotError(f"{method}: {reply['error']}")
                    return reply.get("result", {})
                if debug:
                    _note_event(reply, notes)

        await call("Page.enable")
        await call("Runtime.enable")
        await call("Log.enable")
        await call(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=1,
            mobile=False,
        )
        await call("Page.navigate", url=url)
        await asyncio.sleep(wait_s)

        # Drain Runtime/Log events; they carry the real exception text for a
        # blank canvas. This is evidence for the repair loop, not a solution.
        # By the clock, not until silence: a game that throws in every frame
        # never goes silent, and one such page used to stop all tests after it.
        deadline = time.monotonic() + 1.0
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
            except TimeoutError:
                break
            _note_event(reply, notes)
        evidence = [
            note
            for note in notes
            if note.startswith("EXCEPTION") or note.lower().startswith("error:")
        ]
        if evidence:
            sidecar = out.with_name(out.name + ".console.txt")
            sidecar.write_text("\n".join(evidence[:10])[:5000], encoding="utf-8")
        if debug:
            for line in notes:
                print(f"[console] {line}")

        element_rect = None
        if selector:
            await call("Runtime.enable")
            # A CSS border around <canvas> can make an otherwise blank frame
            # look like "ok" content. Remove decoration before measuring so
            # only the drawn pixels are classified.
            await call(
                "Runtime.evaluate",
                expression=(
                    "(function(){var el=document.querySelector(" + json.dumps(selector) + ");"
                    "if(el){el.style.setProperty('border','none','important');"
                    "el.style.setProperty('outline','none','important');"
                    "el.style.setProperty('box-shadow','none','important');}})()"
                ),
            )
            result = await call(
                "Runtime.evaluate",
                expression=(
                    "(function(){var el=document.querySelector("
                    + json.dumps(selector)
                    + ");if(!el)return null;var r=el.getBoundingClientRect();"
                    "return JSON.stringify({x:r.x,y:r.y,w:r.width,h:r.height});})()"
                ),
                returnByValue=True,
            )
            value = (result.get("result") or {}).get("value")
            if value:
                element_rect = json.loads(value)
            else:
                raise SelectorNotFound(f"selector {selector!r} not found")

        metrics = await call("Page.getLayoutMetrics")
        css = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
        content_height = min(int(css.get("height") or height), MAX_HEIGHT)
        content_width = int(css.get("width") or width)

        capture_beyond = full_page
        clip = None
        if element_rect and element_rect["w"] > 4 and element_rect["h"] > 4:
            clip = {
                "x": max(0.0, float(element_rect["x"])),
                "y": max(0.0, float(element_rect["y"])),
                "width": float(element_rect["w"]),
                "height": float(element_rect["h"]),
                "scale": 1,
            }
            capture_beyond = False
        elif full_page:
            clip = {
                "x": 0,
                "y": 0,
                "width": max(width, content_width),
                "height": max(height, content_height),
                "scale": 1,
            }
        shot = await call(
            "Page.captureScreenshot",
            format="png",
            captureBeyondViewport=capture_beyond,
            **({"clip": clip} if clip else {}),
        )
        out.write_bytes(base64.b64decode(shot["data"]))


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Screenshot an HTML file via Chrome CDP.")
    parser.add_argument("url", help="file path or http(s) URL")
    parser.add_argument("--out", required=True, help="output PNG path")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--wait", type=float, default=4.0)
    parser.add_argument("--no-full-page", action="store_true")
    parser.add_argument("--debug", action="store_true", help="print console output")
    args = parser.parse_args()

    url = args.url
    if not url.startswith(("http://", "https://", "file://")):
        url = Path(url).resolve().as_uri()
    path = capture(
        url,
        Path(args.out),
        width=args.width,
        height=args.height,
        wait_s=args.wait,
        full_page=not args.no_full_page,
        debug=args.debug,
    )
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
