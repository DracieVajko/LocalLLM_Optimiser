"""Regression: context-ladder retrieval refinement runs to step granularity."""

from __future__ import annotations

import pytest

pytest.importorskip("pytest_asyncio")

from lm_optimizer.services.context_sweep import refine_retrieval  # noqa: E402


@pytest.mark.asyncio
async def test_refine_finds_exact_boundary():
    """Retrieval passes up to 24576 and fails above; bisection must land there."""
    calls: list[tuple[int, float]] = []

    async def probe(ctx: int, fill: float) -> dict:
        calls.append((ctx, fill))
        return {"ok": True, "retrieval": ctx <= 24576}

    result = await refine_retrieval(
        probe, 65536, step=1024, fill_ratios=(0.1, 0.5, 0.9)
    )
    assert result["max_retrieval_context"] == 24576
    assert result["failed_boundary"] is not None
    assert result["failed_boundary"] >= 24576
    # Each context gets at least one fill probe; failing contexts may stop early.
    assert len(calls) >= 3
    assert all(f in (0.1, 0.5, 0.9) for _, f in calls)
    # Every context that passed retrieval was checked at all three fill depths.
    from collections import Counter
    by_ctx = Counter(ctx for ctx, _ in calls)
    assert by_ctx[2048] == 3  # a passing context must be fully checked (min_ctx default 2048)


@pytest.mark.asyncio
async def test_refine_all_fail_returns_none():
    async def probe(ctx: int, fill: float) -> dict:
        return {"ok": True, "retrieval": False}

    result = await refine_retrieval(probe, 32768, step=1024)
    assert result["max_retrieval_context"] is None


@pytest.mark.asyncio
async def test_refine_propagates_load_failure():
    """A failed load is not a retrieval pass even at low fill."""
    async def probe(ctx: int, fill: float) -> dict:
        if ctx > 16384:
            return {"ok": False, "retrieval": False, "error": "OOM"}
        return {"ok": True, "retrieval": True}

    result = await refine_retrieval(probe, 32768, step=1024)
    assert result["max_retrieval_context"] == 16384
