"""Loaded-model detection must prefer live backend state over a stale cache."""

import asyncio

from lm_optimizer.services.backend_factory import loaded_model_ids


class FakeLiveClient:
    _loaded_models = {"stale-model": "old-id"}

    async def get_loaded_instances(self):
        return [{"model": "live-model", "instance_id": "new-id"}]


def test_loaded_model_ids_prefers_live_instances():
    assert asyncio.run(loaded_model_ids(FakeLiveClient())) == {"live-model"}


class FakeCachedClient:
    _loaded_models = {"cached-model": "id"}


def test_loaded_model_ids_falls_back_to_cache():
    assert asyncio.run(loaded_model_ids(FakeCachedClient())) == {"cached-model"}
