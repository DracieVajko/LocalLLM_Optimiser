"""Live Unsloth Desktop endpoint tests - opt in with ``-m live_unsloth``.

The unit suite (``tests/test_unsloth_client.py``) proves the client contract
over a mocked transport. This module talks to the real server configured in
the app (``unsloth_url`` setting, ``http://127.0.0.1:8888`` by default) and
checks what only a live endpoint can prove.

Safety rules while models download or run:

- **Never loads or unloads a model.** Only read-only endpoints
  (``/v1/models``, ``/v1/props``) are always queried; the chat test runs only
  when the server already reports a loaded model and is skipped otherwise.
- A server that is not running, a missing API key, or no loaded model is a
  **skip**, not a failure. A rejected key or a broken response is a failure.

Run the full live suite explicitly::

    pytest tests/test_unsloth_live.py -m live_unsloth -v
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from lm_optimizer.database.repositories import settings_repo
from lm_optimizer.domain.models import LoadConfiguration
from lm_optimizer.services.host.unsloth import UnslothClient

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def _configured_key() -> str:
    """Resolve the key the same way the client does (setting, then env)."""
    return settings_repo.get("unsloth_api_key", "") or os.environ.get(
        "UNSLOTH_API_KEY", ""
    )


@pytest.fixture
async def client() -> AsyncIterator[UnslothClient]:
    """An Unsloth client pointed at the app's configured server."""
    instance = UnslothClient(timeout=30.0)
    try:
        yield instance
    finally:
        await instance.close()


@pytest.fixture
async def connected(client: UnslothClient) -> UnslothClient:
    """A connected client, or a skip when the environment is absent."""
    has_key = bool(_configured_key())
    try:
        await client.connect()
    except ConnectionError as exc:
        message = str(exc)
        if "unreachable" in message:
            pytest.skip(f"Unsloth server is not reachable: {message}")
        if "rejected the API key" in message and not has_key:
            pytest.skip("no Unsloth API key configured (unsloth_api_key or UNSLOTH_API_KEY)")
        raise
    return client


@pytest.mark.live_unsloth
async def test_server_accepts_the_configured_key(connected: UnslothClient) -> None:
    """The configured URL answers and the key is accepted."""
    assert connected.base_url.startswith("http")


@pytest.mark.live_unsloth
async def test_models_endpoint_lists_unique_models(
    connected: UnslothClient, client: UnslothClient
) -> None:
    """Every listed model has a unique, non-empty id and is reachable by id."""
    models = await client.list_models(force_refresh=True)
    assert models, "the server listed no models"
    ids = [model.id for model in models]
    assert all(ids), "a model id is empty"
    assert len(ids) == len(set(ids)), f"duplicate model ids: {ids}"
    for model in models:
        assert await client.get_model(model.id) is not None


@pytest.mark.live_unsloth
async def test_props_reports_a_sane_served_context(
    connected: UnslothClient, client: UnslothClient
) -> None:
    """``/v1/props`` answers and the served context is positive when reported."""
    response = await client.client.get("/v1/props")
    response.raise_for_status()
    assert isinstance(response.json(), dict)
    context = await client.get_context_length()
    # None means the server reported no context - never invent one.
    assert context is None or context > 0


@pytest.mark.live_unsloth
async def test_load_model_never_loads(
    connected: UnslothClient, client: UnslothClient
) -> None:
    """A load request for an unloaded model fails instead of loading it."""
    result = await client.load_model(
        "__live_suite_never_loaded__", LoadConfiguration(context_length=4096)
    )
    assert result.success is False
    assert result.loaded_config is None
    assert result.error


@pytest.mark.live_unsloth
async def test_unload_is_refused(connected: UnslothClient, client: UnslothClient) -> None:
    """Unloading is refused; nothing is ever evicted from the app."""
    models = await client.list_models(force_refresh=True)
    target = models[0].id if models else "__live_suite_none__"
    assert await client.unload_model(target) is False
    loaded = await client.get_loaded_instances()
    assert await client.ensure_unloaded(target) is (not loaded)


@pytest.mark.live_unsloth
async def test_chat_completion_on_the_loaded_model(
    connected: UnslothClient, client: UnslothClient
) -> None:
    """A short chat works on the already-loaded model, with real stats.

    Skipped when the server has nothing loaded - the suite must be safe to
    run while models are still downloading.
    """
    instances = await client.get_loaded_instances()
    if not instances:
        pytest.skip("no model is loaded in Unsloth right now")
    model = instances[0]["model"]
    response = await client.chat_completion(
        model,
        "Reply with the single word: OK",
        max_output_tokens=64,
        reasoning="off",
    )
    content = response["choices"][0]["message"]["content"]
    assert content.strip(), "the model returned an empty answer"
    stats = response.get("_stats") or {}
    assert stats.get("total_output_tokens", 0) >= 1
    context = await client.get_context_length()
    if context is not None:
        assert stats.get("input_tokens", 0) < context
