"""Unsloth provider wiring: aliases, settings API, CLI and host-client seam."""

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import lm_optimizer.api.routes as routes
from lm_optimizer.api.main import app
from lm_optimizer.backends.base import assert_conforms
from lm_optimizer.cli import main as cli_main
from lm_optimizer.config import Config, config
from lm_optimizer.database.repositories import settings_repo
from lm_optimizer.services import backend_factory
from lm_optimizer.services.backend_factory import normalize_provider
from lm_optimizer.services.host.unsloth import UnslothClient
from lm_optimizer.services.secret_store import reveal


@pytest.fixture
def stored_settings(monkeypatch):
    """In-memory settings store patched onto the real repository singleton."""
    values = {"unsloth_api_key": "sk-unsloth-kept"}

    monkeypatch.setattr(
        settings_repo, "get", lambda key, default=None: values.get(key, default)
    )
    monkeypatch.setattr(
        settings_repo,
        "set",
        lambda key, value, description="": values.__setitem__(key, value),
    )
    monkeypatch.setattr(
        settings_repo,
        "get_all",
        lambda: {k: {"value": v, "description": ""} for k, v in values.items()},
    )
    return values


@pytest.fixture
def client(stored_settings):
    return TestClient(app)


def _unsloth(handler):
    return UnslothClient(
        base_url="http://unsloth.test",
        api_key="sk-unsloth-test",
        transport=httpx.MockTransport(handler),
    )


# --- provider name and URL resolution -------------------------------------


def test_provider_aliases_accept_unsloth():
    assert normalize_provider("unsloth") == "unsloth"
    assert normalize_provider("Unsloth Desktop") == "unsloth"


def test_backend_url_uses_unsloth_setting(monkeypatch):
    monkeypatch.setattr(
        routes.settings_repo,
        "get",
        lambda key, default=None: (
            "http://127.0.0.1:9999" if key == "unsloth_url" else default
        ),
    )
    assert routes.get_backend_url("unsloth") == "http://127.0.0.1:9999"


# --- settings API ----------------------------------------------------------


def test_settings_get_masks_unsloth_key(client):
    payload = client.get("/api/settings").json()
    assert payload["unsloth_api_key"] == ""


def test_settings_put_keeps_stored_key_on_empty(client):
    client.put("/api/settings", json={"unsloth_api_key": ""})
    assert settings_repo.get("unsloth_api_key", "") == "sk-unsloth-kept"


def test_settings_put_stores_unsloth_key(client, stored_settings):
    client.put("/api/settings", json={"unsloth_api_key": "sk-unsloth-new"})
    stored = stored_settings["unsloth_api_key"]
    assert reveal(stored) == "sk-unsloth-new"
    if sys.platform == "win32":
        assert "sk-unsloth-new" not in stored


def test_settings_expose_unsloth_url_default(client):
    payload = client.get("/api/settings").json()
    assert payload["unsloth_url"] == "http://127.0.0.1:8888"


# --- config and factories --------------------------------------------------


def test_config_accepts_unsloth_backend_and_url():
    cfg = Config(backend="unsloth", unsloth_base_url="http://127.0.0.1:9999/")
    assert cfg.backend == "unsloth"
    assert cfg.unsloth_base_url == "http://127.0.0.1:9999"


def test_backend_factory_creates_connected_unsloth_client(monkeypatch):
    created = []

    class FakeUnsloth:
        def __init__(self, base_url=None):
            self.base_url = base_url
            created.append(self)

        async def connect(self, echo_probe=True):
            self.echo_probe = echo_probe

    monkeypatch.setattr(backend_factory, "UnslothClient", FakeUnsloth)

    created_client = asyncio.run(
        backend_factory.create_backend_client(
            "unsloth", "http://unsloth:8888", echo_probe=False
        )
    )

    assert isinstance(created_client, FakeUnsloth)
    assert created_client.base_url == "http://unsloth:8888"
    assert created_client.echo_probe is False
    assert created == [created_client]


def test_cli_backend_factory_creates_unsloth_client():
    created = cli_main.get_backend_client("unsloth")
    assert isinstance(created, UnslothClient)
    assert created.base_url == config.unsloth_base_url


# --- host-client seam ------------------------------------------------------


def test_unsloth_client_conforms_to_backend_contract():
    assert_conforms(_unsloth(lambda request: httpx.Response(200, json={"data": []})))


def test_get_loaded_model_reads_the_models_snapshot():
    client = _unsloth(
        lambda request: httpx.Response(
            200,
            json={
                "data": [
                    {"id": "qwen4", "loaded": True},
                    {"id": "other", "loaded": False},
                ]
            },
        )
    )

    assert client.get_loaded_model("qwen4") is None  # nothing fetched yet

    asyncio.run(client.list_models())

    assert client.get_loaded_model("qwen4") == "qwen4"
    assert client.get_loaded_model("other") is None


def test_generate_delegates_to_chat_completion():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    client = _unsloth(handler)
    response = asyncio.run(
        client.generate("qwen4", "hello", {"max_tokens": 8, "temperature": 0.1})
    )

    assert response["choices"][0]["message"]["content"] == "hi"
    assert seen["body"]["max_tokens"] == 8
    assert seen["body"]["temperature"] == 0.1


def test_unload_seam_stays_a_refusal():
    client = _unsloth(
        lambda request: httpx.Response(200, json={"data": [{"id": "qwen4", "loaded": True}]})
    )
    assert asyncio.run(client.unload("qwen4")) is False


# --- CLI uniformity --------------------------------------------------------


def test_models_command_with_unsloth_backend_has_no_attribute_error(monkeypatch):
    client = _unsloth(
        lambda request: httpx.Response(
            200, json={"data": [{"id": "qwen4", "loaded": True}]}
        )
    )
    monkeypatch.setattr(
        cli_main, "get_backend_client", lambda backend=None, base_url=None: client
    )

    result = CliRunner().invoke(cli_main.app, ["models", "--backend", "unsloth"])

    assert result.exit_code == 0, result.output
    assert "AttributeError" not in result.output
    assert "qwen4" in result.output


# --- workspace settings UI -------------------------------------------------


def test_workspace_settings_expose_unsloth():
    html = (
        Path(__file__).resolve().parent.parent
        / "lm_optimizer"
        / "ui"
        / "templates"
        / "workspace.html"
    ).read_text(encoding="utf-8")
    assert 'id="st-unsloth"' in html
    assert 'id="st-unsloth-key"' in html
    assert '<option value="unsloth"' in html
    assert "unsloth_url:" in html


# --- lab status endpoints --------------------------------------------------


def test_lab_status_backend_url_uses_unsloth_setting(monkeypatch):
    from lm_optimizer.api import lab_status_routes

    monkeypatch.setattr(
        lab_status_routes.settings_repo,
        "get",
        lambda key, default=None: (
            "http://127.0.0.1:9999" if key == "unsloth_url" else default
        ),
    )

    assert lab_status_routes._backend_url("unsloth") == "http://127.0.0.1:9999"


def test_reprobe_lists_the_unsloth_endpoint(monkeypatch):
    from lm_optimizer.api import lab_status_routes

    values = {
        "provider_override": "unsloth",
        "unsloth_url": "http://127.0.0.1:9999",
    }
    monkeypatch.setattr(
        lab_status_routes.settings_repo,
        "get",
        lambda key, default=None: values.get(key, default),
    )
    monkeypatch.setattr(
        lab_status_routes, "_check", lambda url, path="", headers=None: "online"
    )

    payload = lab_status_routes.reprobe_endpoints()

    card = next(e for e in payload["endpoints"] if e["name"] == "Unsloth")
    assert card["url"] == "http://127.0.0.1:9999"
    assert card["status"] == "online"
    assert card["active"] is True


def test_unsloth_endpoint_probe_sends_the_stored_key(monkeypatch):
    """The Unsloth card must probe authenticated or it always reads offline."""
    from lm_optimizer.api import lab_status_routes

    values = {
        "provider_override": "unsloth",
        "unsloth_url": "http://127.0.0.1:9999",
        "unsloth_api_key": "sk-unsloth-test",
    }
    monkeypatch.setattr(
        lab_status_routes.settings_repo,
        "get",
        lambda key, default=None: values.get(key, default),
    )
    seen = []

    def fake_check(url, path="", headers=None):
        seen.append((url, path, headers))
        return "online"

    monkeypatch.setattr(lab_status_routes, "_check", fake_check)

    lab_status_routes.reprobe_endpoints()

    calls = [c for c in seen if c[0] == "http://127.0.0.1:9999"]
    assert calls == [
        ("http://127.0.0.1:9999", "/v1/models", {"Authorization": "Bearer sk-unsloth-test"})
    ]

