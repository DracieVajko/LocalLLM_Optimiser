"""Root pytest configuration: mark unit vs integration tests by path."""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Both test trees import ``lm_optimizer.config``, which picks its folders at
# import time. Point them at a throwaway folder first, so no test can write to
# the owner's real database, reports or logs. Assigned, not defaulted: parallel
# workers inherit the environment and would otherwise share one database.
_STATE = Path(tempfile.mkdtemp(prefix=f"llmoptimiser-tests-{os.getpid()}-"))
atexit.register(shutil.rmtree, _STATE, ignore_errors=True)
os.environ["STORAGE_DATABASE_PATH"] = str(_STATE / "optimizer.db")
os.environ["STORAGE_CONFIG_DIR"] = str(_STATE)
os.environ["STORAGE_RESULTS_DIR"] = str(_STATE / "reports")
os.environ["STORAGE_LOGS_DIR"] = str(_STATE / "logs")
# The tests must not talk to the owner's running LM Studio. Nothing listens here.
os.environ["LM_STUDIO_BASE_URL"] = "http://127.0.0.1:9"


@pytest.fixture(autouse=True)
def _keep_the_real_temporary_files(monkeypatch):
    """Starting the server in a test must not clean the owner's computer."""
    from lm_optimizer.services import temp_files

    monkeypatch.setattr(temp_files, "remove_old", lambda: 0)


def pytest_collection_modifyitems(config, items):
    """Apply the unit/integration marker from the test root.

    ``lm_optimizer/tests/`` is the unit suite and ``tests/`` is the
    integration/tooling suite. Marking here keeps the 130+ files unchanged
    while making ``pytest -m unit`` / ``-m integration`` reliable.
    """
    for item in items:
        path = str(item.fspath).replace("\\", "/")
        if "/lm_optimizer/tests/" in path:
            item.add_marker(pytest.mark.unit)
        elif "/tests/" in path:
            item.add_marker(pytest.mark.integration)
