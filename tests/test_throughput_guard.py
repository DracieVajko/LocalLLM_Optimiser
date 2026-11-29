"""Interactive/parallel=1 runs must never fan out prompts concurrently."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from lm_optimizer.services.orchestration import optimizer as opt_mod


def _optimizer(workload):
    opt = opt_mod.AdaptiveOptimizer.__new__(opt_mod.AdaptiveOptimizer)
    run = MagicMock()
    run.benchmark_params = {"workload_type": workload}
    run.model.id = "model-x"
    state = MagicMock()
    state.run = run
    state.should_cancel = False
    opt.state = state
    opt.benchmark = MagicMock()
    opt.benchmark.measure_throughput = AsyncMock()
    opt._log_event = MagicMock()
    return opt


def test_interactive_workload_never_measures_parallel_throughput():
    opt = _optimizer("interactive")
    result = SimpleNamespace(config=SimpleNamespace(parallel=4), generation={})
    asyncio.run(opt._maybe_measure_throughput(result))
    opt.benchmark.measure_throughput.assert_not_awaited()
    assert result.generation == {}


def test_parallel_one_never_measures_throughput():
    opt = _optimizer("throughput")
    result = SimpleNamespace(config=SimpleNamespace(parallel=1), generation={})
    asyncio.run(opt._maybe_measure_throughput(result))
    opt.benchmark.measure_throughput.assert_not_awaited()
