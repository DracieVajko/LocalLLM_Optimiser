"""Workspace bootstrap must not depend on the async data load.

The theme toggle and the other document-level handlers were bound inside
``init()``, which runs only after ``window.__REF_LOAD()`` resolves. Clicks
before that were silently swallowed (measured: 7 of 10 clicks lost 1.2 s
after load), and the DOMContentLoaded handlers could bind too late to fire.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from lm_optimizer.api.main import app

TEMPLATE = Path("lm_optimizer/ui/templates/workspace.html")


def test_handlers_and_theme_are_ready_before_the_async_data_load() -> None:
    source = TEMPLATE.read_text(encoding="utf-8")
    load_at = source.index("window.__REF_LOAD().finally")
    assert source.index("bindEvents();") < load_at
    assert source.index("initTheme();") < load_at


def test_handlers_are_bound_exactly_once() -> None:
    """A second bind would toggle the theme twice per click."""
    source = TEMPLATE.read_text(encoding="utf-8")
    assert source.count("bindEvents();") == 1


def test_favicon_is_served() -> None:
    with TestClient(app) as client:
        response = client.get("/favicon.ico")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
