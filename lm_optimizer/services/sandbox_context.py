"""Resolve the load configuration a sandbox run should use.

The CLI and the API must load the same model with the same context. This
module owns the "validated winner, else safe minimum" rule so the two entry
points cannot drift again.
"""

from __future__ import annotations

from dataclasses import replace

from lm_optimizer.database.repositories import config_repo, run_repo
from lm_optimizer.domain.models import (
    ConfigurationStatus,
    LoadConfiguration,
    RunStatus,
)
from lm_optimizer.services.sandbox_lab import resolve_sandbox_context


def load_best_config(model_id: str) -> tuple[LoadConfiguration, int]:
    """Return the latest validated winner config for a model.

    LM Studio exposes one base key while historical runs may be stored under a
    variant id (``key@quant``). When the exact id has no runs, fall back to the
    variants of that key.
    """
    runs = run_repo.get_by_model(model_id, limit=20)
    if not runs:
        all_runs = run_repo.list_all(limit=2000)
        prefix = f"{model_id}@"
        runs = [run for run in all_runs if run.model.id.startswith(prefix)]
    if not runs:
        raise ValueError(f"No runs for model {model_id!r}; run auto/optimize first.")
    for run in runs:
        if run.status not in (
            RunStatus.SUCCESS,
            RunStatus.COMPLETED,
            RunStatus.PARTIAL_SUCCESS,
        ):
            continue
        full = run_repo.get(str(run.id))
        if full is None or not full.best_config_id:
            continue
        best = config_repo.get(str(full.best_config_id))
        if best is None or best.status != ConfigurationStatus.PASSED:
            continue
        return best.config, best.context_length
    raise ValueError(
        f"No validated winner for {model_id!r}: every run failed or has no "
        f"passing winner. Run auto-run/optimize first."
    )


def resolve_sandbox_load(
    model_id: str, requested: int | None = None
) -> tuple[LoadConfiguration, int]:
    """Load the winner (or safe minimum) and apply the requested context."""
    try:
        config, winner_context = load_best_config(model_id)
        effective = resolve_sandbox_context(winner_context, requested)
        if effective != winner_context:
            config = replace(config, context_length=effective)
        return config, effective
    except ValueError:
        effective = resolve_sandbox_context(None, requested)
        return LoadConfiguration(context_length=effective), effective
