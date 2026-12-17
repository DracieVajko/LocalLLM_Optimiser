"""Live LM Studio endpoint tests - opt in with ``-m live_lmstudio``.

The mocked unit tests prove the client contract; this module talks to the
real server configured in the app (``lm_studio_url`` setting,
``http://127.0.0.1:1234`` by default).

Safety rules while models download or run:

- **Never loads or unloads a model.** Only read-only endpoints are always
  queried; the chat test runs only when the server already reports a loaded
  model and is skipped otherwise. The unload test is skipped whenever a model
  is loaded, because unloading would evict it.
- A server that is not running or no loaded model is a **skip**, not a
  failure. A broken response is a failure.

Run the full live suite explicitly::

    pytest tests/test_lmstudio_live.py -m live_lmstudio -v
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from lm_optimizer.services.host.lm_studio import LMStudioClient


@pytest.fixture
async def client() -> AsyncIterator[LMStudioClient]:
    """An LM Studio client pointed at the app's configured server."""
    instance = LMStudioClient()
    try:
        yield instance
    finally:
        await instance.close()


@pytest.fixture
async def connected(client: LMStudioClient) -> LMStudioClient:
    """A connected client, or a skip when the server is not running."""
    try:
        await client.connect()
    except Exception as exc:  # noqa: BLE001 - environment absence is a skip
        pytest.skip(f"LM Studio is not reachable: {type(exc).__name__}: {str(exc)[:120]}")
    return client


@pytest.mark.live_lmstudio
async def test_server_answers(connected: LMStudioClient) -> None:
    """The configured URL answers and the client reports it healthy."""
    assert await connected.health_check() is True


@pytest.mark.live_lmstudio
async def test_models_endpoint_lists_unique_models(connected: LMStudioClient) -> None:
    """Every listed model has a unique, non-empty id."""
    models = await connected.list_models(force_refresh=True)
    assert models, "the server listed no models"
    ids = [model.id for model in models]
    assert all(ids), "a model id is empty"
    assert len(ids) == len(set(ids)), f"duplicate model ids: {ids}"


@pytest.mark.live_lmstudio
async def test_loaded_instances_are_reported_honestly(connected: LMStudioClient) -> None:
    """Each loaded instance names a model that is actually listed."""
    models = {model.id for model in await connected.list_models(force_refresh=True)}
    for instance in await connected.get_loaded_instances():
        assert instance.get("model") in models


@pytest.mark.live_lmstudio
async def test_unload_is_a_noop_when_nothing_is_loaded(connected: LMStudioClient) -> None:
    """Never evict a loaded model: the check only runs on an empty server."""
    instances = await connected.get_loaded_instances()
    if instances:
        pytest.skip("a model is loaded - refusing to unload it")
    models = await connected.list_models(force_refresh=True)
    target = models[0].id if models else "__live_suite_none__"
    assert await connected.ensure_unloaded(target) is True


@pytest.mark.live_lmstudio
async def test_chat_completion_on_the_loaded_model(connected: LMStudioClient) -> None:
    """A short chat works on the already-loaded model, with real stats.

    Skipped when the server has nothing loaded - the suite must be safe to
    run while models are still downloading.
    """
    instances = await connected.get_loaded_instances()
    if not instances:
        pytest.skip("no model is loaded in LM Studio right now")
    model = instances[0]["model"]
    response = await connected.chat_completion(
        model,
        "Reply with the single word: OK",
        max_output_tokens=64,
    )
    content = response["choices"][0]["message"]["content"]
    assert content.strip(), "the model returned an empty answer"
