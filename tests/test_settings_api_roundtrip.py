"""Regression tests for the settings API's text-backed storage."""

from fastapi.testclient import TestClient

import lm_optimizer.api.routes as routes
from lm_optimizer.api.main import app


def test_get_settings_treats_empty_optional_numbers_as_null(monkeypatch):
    stored = {"gpu_vram_gb": "", "system_ram_gb": ""}
    monkeypatch.setattr(
        routes.settings_repo,
        "get_all",
        lambda: {k: {"value": v, "description": ""} for k, v in stored.items()},
    )

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/settings")

    assert response.status_code == 200
    body = response.json()
    assert body["gpu_vram_gb"] is None
    assert body["system_ram_gb"] is None
    assert body["api_token"] == ""


def test_legacy_api_token_is_ignored_on_save(monkeypatch):
    """The UI cannot persist a dead API token: env token is the only auth."""
    saved: dict[str, str] = {}
    monkeypatch.setattr(
        routes.settings_repo,
        "set",
        lambda key, value, description="": saved.__setitem__(key, value),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.put("/api/settings", json={"api_token": "legacy-secret"})
    assert response.status_code == 200
    assert "api_token" not in saved
