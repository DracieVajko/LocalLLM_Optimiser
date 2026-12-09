"""Whether a non-terminal run is actually alive.

A ``running``/``resumed`` row in the database does not prove a process is
still working on it: a killed process leaves the row behind. The checkpoint
file is rewritten while a run makes progress, so its age is the evidence.
The API and the CLI must agree on this rule, so it lives here once.
"""

from __future__ import annotations

import time
from pathlib import Path

#: Statuses that can belong to a live process.
STALE_NONTERMINAL = frozenset({"running", "resumed"})
#: No checkpoint update for this long means the process is gone.
STALE_AFTER_SECONDS = 2 * 3600


def checkpoint_path(run_id: str) -> Path:
    from lm_optimizer.storage.run_checkpoint import checkpoint_path as _path

    return _path(str(run_id))


def is_stale_run(run_id: str, status_value: str) -> bool:
    """A running/resumed run with no fresh checkpoint is dead (killed process)."""
    if str(status_value or "").lower() not in STALE_NONTERMINAL:
        return False
    try:
        path = checkpoint_path(run_id)
        if not path.exists():
            return True
        return (time.time() - path.stat().st_mtime) > STALE_AFTER_SECONDS
    except Exception:  # noqa: BLE001 - unknown liveness is not "stale"
        return False
