"""UI-facing provider probes must not wait for an offline backend's retries.

An unreachable backend retries for about 24 s inside its client. The
dashboard and the loaded-models card are best-effort, so they are capped.
"""

import asyncio
import time

from lm_optimizer.api import lab_status_routes, routes


def test_inventory_probe_is_capped(monkeypatch):
    async def slow_client(*args, **kwargs):
        await asyncio.sleep(1.0)
        raise RuntimeError("never reached")

    monkeypatch.setattr(routes, "get_lm_client", slow_client)
    monkeypatch.setattr(routes, "PROVIDER_PROBE_TIMEOUT_S", 0.05)
    started = time.perf_counter()
    models, error = asyncio.run(routes._read_inventory())
    elapsed = time.perf_counter() - started
    assert models == []
    assert "timed out" in str(error)
    assert elapsed < 0.5


def test_loaded_models_probe_is_capped(monkeypatch):
    async def slow_client(*args, **kwargs):
        await asyncio.sleep(1.0)

    monkeypatch.setattr(lab_status_routes, "create_backend_client", slow_client)
    monkeypatch.setattr(lab_status_routes, "PROVIDER_PROBE_TIMEOUT_S", 0.05)
    started = time.perf_counter()
    out = asyncio.run(lab_status_routes.loaded_models())
    elapsed = time.perf_counter() - started
    assert out["models"] == []
    assert "timed out" in str(out["error"])
    assert elapsed < 0.5
