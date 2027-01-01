"""FastAPI application for LLMOptimiser."""

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lm_optimizer import __version__
from lm_optimizer.api.routes import router as api_router
from lm_optimizer.api.state import registry
from lm_optimizer.api.websocket import ws_router
from lm_optimizer.config import config
from lm_optimizer.logging_config import get_logger, setup_logging
from lm_optimizer.paths import package_dir
from lm_optimizer.services import temp_files
from lm_optimizer.services.best_effort import log_best_effort
from lm_optimizer.services.saved_settings import apply_saved_settings, lm_studio_url
from lm_optimizer.services.secret_store import protect_stored_secrets

logger = get_logger(__name__)
# Setup logging
setup_logging()
templates = Jinja2Templates(directory=str(package_dir() / "ui" / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> dict[str, Any]:
    """Application lifespan handler (shutdown writes checkpoint first)."""
    logger.info("Starting LLMOptimiser")
    registry.clear()
    protect_stored_secrets()
    apply_saved_settings()
    from lm_optimizer.api import routes as _routes

    # In the background: a model program that is closed must not hold back the
    # start. The function never raises.
    warmup = asyncio.create_task(_routes.warm_capability_cache())
    cleaning = asyncio.create_task(asyncio.to_thread(temp_files.remove_old))
    yield
    warmup.cancel()
    cleaning.cancel()
    try:
        opt = registry.optimizer
        if opt is not None and opt.state is not None:
            opt.checkpoint_now(reason="shutdown")
            logger.info("Shutdown checkpoint saved", run_id=str(opt.state.run.id))
    except Exception as e:
        logger.info("Shutdown checkpoint failed", error=str(e))
    registry.clear()
    logger.info("Shutting down LLMOptimiser")


app = FastAPI(
    title="LLMOptimiser",
    description="Finds empirically validated configurations optimized for your hardware, model and selected goal",
    version=__version__,
    lifespan=lifespan,
)
# There is deliberately no CORS middleware: the page is served by this same
# server, so no other origin needs access. Allowing a fixed port would trust
# whichever program happens to use it (llama.cpp also defaults to 8080).
_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_LOOPBACK_CLIENTS = {"127.0.0.1", "::1", "localhost"}


def _host_header_name(value: str) -> str:
    """Extract the hostname from an HTTP Host header (IPv6 brackets safe)."""
    host = (value or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else host
    return host.split(":", 1)[0]


def _host_header_allowed(host_header: str, bound_host: str) -> bool:
    """Reject foreign Host headers when the server is bound to loopback.

    A DNS-rebinding page resolves an attacker domain to 127.0.0.1 and sends
    requests with that domain in the Host header; rejecting non-loopback Host
    names when the server is configured for loopback closes that path.
    Starlette's synthetic ``testserver`` host is allowed for the test client.
    """
    bound = (bound_host or "").strip().lower()
    if bound not in _LOOPBACK_CLIENTS:
        return True
    name = _host_header_name(host_header)
    if not name or name in _LOOPBACK_CLIENTS or name == "testserver":
        return True
    return False


def _same_origin(origin: str, host_header: str) -> bool:
    """True when the page that sent the request was served by this server.

    Comparing host *and* port matters: another program on this computer has a
    loopback origin too, and its pages may show untrusted content.
    """
    return urlsplit(origin).netloc.lower() == (host_header or "").strip().lower()


#: The page uses inline scripts and styles, so those stay allowed; everything
#: else comes from this server only.
_PAGE_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' blob:; "
    "connect-src 'self' ws: wss: https://api.github.com; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)


@app.middleware("http")
async def _guard_requests(request: Request, call_next):
    """Refuse requests that did not come from this computer's own user.

    1. A foreign ``Host`` header means DNS rebinding.
    2. A foreign ``Origin`` means a web page is trying to change something: a
       simple POST reaches 127.0.0.1 without any CORS preflight.
    3. ``Sec-Fetch-Site: cross-site`` catches cross-site reads of the API, which
       send no ``Origin`` (images, scripts, links).
    4. A client from the network needs ``X-API-Token`` for every API call.
       Remote mode is refused at start-up without ``LM_OPTIMIZER_API_TOKEN``.
    """
    host_header = request.headers.get("host", "")
    if not _host_header_allowed(host_header, config.web_ui.host):
        return JSONResponse({"detail": "invalid Host header"}, status_code=400)
    mutating = request.method.upper() in _MUTATING_METHODS
    is_api = request.url.path.startswith("/api/")
    origin = request.headers.get("origin")
    if origin and mutating and not _same_origin(origin, host_header):
        return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
    if is_api and request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
    token = os.environ.get("LM_OPTIMIZER_API_TOKEN")
    client_host = request.client.host if request.client else ""
    if token and client_host not in _LOOPBACK_CLIENTS and (is_api or mutating):
        given = request.headers.get("x-api-token", "")
        if not hmac.compare_digest(given.encode(), token.encode()):
            return JSONResponse({"detail": "invalid API token"}, status_code=401)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # The workspace HTML is generated from live hardware/API state; a cached
    # copy can show stale values after an update. Static JS keeps its own
    # versioned URLs, so only HTML needs to be revalidated every load.
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Cache-Control"] = "no-store"
        # Generated artifacts already carry a stricter sandbox policy.
        response.headers.setdefault("Content-Security-Policy", _PAGE_CSP)
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return response


@app.exception_handler(httpx.ConnectError)
@app.exception_handler(httpx.ConnectTimeout)
async def _backend_is_off(request: Request, exc: Exception):
    """The program with the models is not running; that is not our failure."""
    logger.warning("Model server unreachable", path=request.url.path, error=str(exc)[:160])
    return JSONResponse(
        {"detail": "The program with the models does not answer. Start it and try again."},
        status_code=503,
    )


@app.exception_handler(Exception)
async def _unhandled_exception(request: Request, exc: Exception):
    """One generic 500 boundary; details stay in the log, not the response."""
    logger.exception("Unhandled API error", path=request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


app.include_router(api_router, prefix="/api")
from lm_optimizer.api.schedule_routes import router as schedule_router

app.include_router(schedule_router, prefix="/api")
from lm_optimizer.api.mtp_routes import router as mtp_router

app.include_router(mtp_router, prefix="/api")
from lm_optimizer.api.lab_status_routes import router as lab_status_router

app.include_router(lab_status_router, prefix="/api")
from lm_optimizer.api.prism_routes import router as prism_router

app.include_router(prism_router, prefix="/api")
from lm_optimizer.api.security_routes import router as security_router

app.include_router(security_router, prefix="/api")
from lm_optimizer.api.blender_routes import router as blender_router

app.include_router(blender_router, prefix="/api")
from lm_optimizer.api.component_routes import router as component_router

app.include_router(component_router, prefix="/api")
from lm_optimizer.api.temp_routes import router as temp_router

app.include_router(temp_router, prefix="/api")
from lm_optimizer.api.rating_routes import router as rating_router

app.include_router(rating_router, prefix="/api")
app.include_router(ws_router)
# Static files
app.mount("/static", StaticFiles(directory=str(package_dir() / "ui" / "static")), name="static")
_FAVICON_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
    "<rect width='16' height='16' rx='3' fill='#111827'/>"
    "<path d='M4 11V5h2.2l1.8 3 1.8-3H12v6H10.2V7.6L8.4 10H7.6L5.8 7.6V11z' fill='#e5e7eb'/>"
    "</svg>"
)


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    """Serve the app icon inline: browsers request it on every page load."""
    return Response(
        content=_FAVICON_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> dict[str, Any]:
    """Main dashboard."""
    from lm_optimizer.services.host.hardware import hardware_detector

    hardware = await asyncio.to_thread(hardware_detector.detect)
    return templates.TemplateResponse(
        request,
        "workspace.html",
        {
            "hardware": hardware,
            "lm_studio_url": lm_studio_url(),
        },
    )


@app.get("/history", response_class=HTMLResponse)
async def history_page(request: Request) -> dict[str, Any]:
    """History page."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/results/{run_id}", response_class=HTMLResponse)
async def results_page(request: Request, run_id: str) -> dict[str, Any]:
    """Results page for a specific run."""
    return templates.TemplateResponse(
        request,
        "workspace.html",
        {
            "run_id": run_id,
        },
    )


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request) -> dict[str, Any]:
    """Settings page."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/lab", response_class=HTMLResponse)
async def lab_page(request: Request) -> dict[str, Any]:
    """Lab page: Context Explorer, Quality Lab, Recommender, Duel."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/models/{model_id:path}", response_class=HTMLResponse)
async def model_detail_page(request: Request, model_id: str) -> dict[str, Any]:
    """Model detail page: identity, capabilities, presets, history."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/brewery", response_class=HTMLResponse)
async def brewery_page(request: Request) -> dict[str, Any]:
    """Brewery: Lab + experiment builder under one nav entry."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/experiments", response_class=HTMLResponse)
async def experiments_page(request: Request) -> dict[str, Any]:
    """Experiment Builder: mode -> model -> budget -> review -> run."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/results/{run_id}/configs/{config_id}", response_class=HTMLResponse)
async def config_json_page(request: Request, run_id: str, config_id: str) -> dict[str, Any]:
    """Clean pretty-printed JSON of one tested configuration."""
    import json as _json

    from fastapi import HTTPException as _HE

    from lm_optimizer.api.routes import (
        _present_config_detail,
        config_repo,
        run_repo,
    )

    config = config_repo.get(config_id)
    if not config or str(config.run_id) != str(run_id):
        raise _HE(status_code=404, detail="Configuration not found")
    model_id = ""
    try:
        run = run_repo.get(str(run_id))
        if run is not None and getattr(run, "model", None) is not None:
            model_id = run.model.id or ""
    except Exception as exc:
        log_best_effort("best-effort operation failed", exc)
    enriched = _present_config_detail(config, model_id)
    payload = _json.dumps(enriched, indent=1, ensure_ascii=False, default=str)
    return templates.TemplateResponse(
        request,
        "json.html",
        {"payload": payload, "run_id": str(run_id), "config_id": str(config_id)},
    )


@app.get("/sandbox", response_class=HTMLResponse)
async def sandbox_page(request: Request) -> dict[str, Any]:
    """Model-vs-model sandbox page (text / html / scene)."""
    return templates.TemplateResponse(request, "workspace.html")


@app.get("/sandbox/files/{job_id}/{side}/index.html")
async def sandbox_file(job_id: str, side: str) -> dict[str, Any]:
    """Serve a duel-generated index.html. Fixed name + A/B only: no traversal."""
    import re

    from fastapi.responses import Response

    if side not in ("A", "B"):
        from fastapi import HTTPException as _HE

        raise _HE(status_code=400, detail="side must be A or B")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", job_id):
        from fastapi import HTTPException as _HE

        raise _HE(status_code=400, detail="invalid job id")
    from lm_optimizer.services import sandbox as _sb

    root = _sb.DEFAULT_SANDBOX_ROOT
    target = root / job_id / side / "index.html"
    try:
        resolved = target.resolve()
        if resolved.parent != (root / job_id / side).resolve():
            raise ValueError("traversal")
        html = resolved.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError, ValueError):
        from fastapi import HTTPException as _HE

        raise _HE(status_code=404, detail="file not found")
    # The HTML is model output: serve it in an opaque origin like every other
    # generated artifact, so it cannot call the workspace API same-origin.
    from lm_optimizer.api.routes import _artifact_headers

    return Response(content=html, media_type="text/html", headers=_artifact_headers())


