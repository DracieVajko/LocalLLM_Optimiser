"""Queue of model tests that an AI agent asked for.

Every test is one JSON file in ``data/agent-queue``. A separate worker process
runs them one at a time through the ordinary command line, so the tests go on
when the agent's program is closed and the results land in the normal history.
A worker that was stopped (restart, crash) is replaced by the next request, and
the test it was running starts again once.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from lm_optimizer.paths import state_root
from lm_optimizer.services.joblock import JobBusyError, acquire_lock, release_lock

ACTIVE = ("queued", "running")
#: Queue entries that are not a test; ``agent_setup`` runs them.
JOBS = ("install", "update", "download", "best-settings")
MAX_STARTS = 2
LOAD_WAIT_S = 1800.0
RUN_LIMIT_S = 4 * 3600.0
KEEP_DAYS = 30
#: engine -> (setting with its address, environment variable that wins over it)
ENGINES = {
    "lm-studio": ("lm_studio_url", "LM_STUDIO_BASE_URL"),
    "ollama": ("ollama_url", "OLLAMA_BASE_URL"),
    "llama-cpp": ("llamacpp_url", "LLAMACPP_BASE_URL"),
    "unsloth": ("unsloth_url", "UNSLOTH_BASE_URL"),
}
_ID = re.compile(r"[0-9a-f-]{8,64}")


def engine_url(engine: str) -> str:
    """Address of a local engine: environment, then Settings, then ``.env`` or default."""
    from lm_optimizer.config import config
    from lm_optimizer.database.manager import SEEDED_SETTINGS
    from lm_optimizer.database.repositories import settings_repo

    setting, variable = ENGINES[engine]
    configured = {
        "lm-studio": config.lm_studio.base_url, "ollama": config.ollama_base_url,
        "llama-cpp": config.llamacpp_base_url, "unsloth": config.unsloth_base_url,
    }[engine]  # fmt: skip
    saved = (settings_repo.get(setting, "") or "").strip().rstrip("/")
    if os.environ.get(variable) or saved in ("", SEEDED_SETTINGS.get(setting)):
        return configured
    return saved


def folder() -> Path:
    return state_root() / "data" / "agent-queue"


def _write(item: dict[str, Any]) -> None:
    folder().mkdir(parents=True, exist_ok=True)
    path = folder() / f"{item['id']}.json"
    draft = path.with_suffix(f".{os.getpid()}.part")
    draft.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
    for attempt in range(20):
        try:
            draft.replace(path)
            return
        except PermissionError:  # Windows: a reader has the file open right now
            if attempt == 19:
                raise
            time.sleep(0.05)


def items(batch: str = "") -> list[dict[str, Any]]:
    found = []
    for path in folder().glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not batch or item.get("batch") == batch:
            found.append(item)
    return sorted(found, key=lambda item: (item["created"], item["order"]))


def _cancel_flag(batch: str) -> Path:
    if not _ID.fullmatch(batch):
        raise ValueError("Unknown batch id.")
    return folder() / f"{batch}.cancel"


def add(tests: list[dict[str, Any]]) -> str:
    batch, now = str(uuid.uuid4()), time.time()
    taken = {item["created"] for item in items()}
    while now in taken:  # the Windows clock can stand still between two batches
        now += 1e-6
    for order, test in enumerate(tests):
        _write(
            {**test, "id": f"{batch}-{order:04d}", "batch": batch, "order": order,
             "created": now, "state": "queued", "starts": 0}
        )  # fmt: skip
    ensure_worker()
    return batch


def cancel(batch: str) -> int:
    """Drop what has not started. The running test finishes, so its result is whole."""
    flag = _cancel_flag(batch)
    waiting = [item for item in items(batch) if item["state"] == "queued"]
    if waiting:
        flag.touch()
        for item in waiting:
            _write({**item, "state": "cancelled"})
    return len(waiting)


def used_today(engine: str) -> int:
    """Tests of this engine that count against today's limit, waiting ones included."""
    today = datetime.now().date()
    return sum(
        1
        for item in items()
        if item["engine"] == engine
        and item["state"] != "cancelled"
        and datetime.fromtimestamp(item["created"]).date() == today
    )


def program(*arguments: str) -> list[str]:
    """Command line of this program, from source or packaged."""
    return [sys.executable, "-m", "lm_optimizer", *arguments]


def worker_alive() -> bool:
    try:
        acquire_lock("agent queue check", folder())
    except JobBusyError:
        return True
    release_lock(folder())
    return False


def ensure_worker() -> None:
    if not any(item["state"] in ACTIVE for item in items()) or worker_alive():
        return
    options: dict[str, Any] = {
        "cwd": str(state_root()), "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True,
    }  # fmt: skip
    command = program("agent", "worker")
    if sys.platform != "win32":
        subprocess.Popen(command, start_new_session=True, **options)  # noqa: S603
        return
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:  # leave the agent's process group, so closing the agent does not stop the tests
        subprocess.Popen(  # noqa: S603
            command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options
        )
    except OSError:
        subprocess.Popen(command, creationflags=flags, **options)  # noqa: S603


# --- worker process ---------------------------------------------------------


def _load_in_unsloth(model: str) -> None:
    """Ask Unsloth to load the model with the owner's saved settings.

    409 means that another program is generating: wait, never interrupt it.
    """
    import httpx

    from lm_optimizer.services.host.unsloth import _resolve_api_key

    key = _resolve_api_key(None)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    path, _, variant = model.partition(":")
    with httpx.Client(base_url=engine_url("unsloth"), headers=headers, timeout=900) as http:
        served = http.get("/v1/models", timeout=30)
        served.raise_for_status()
        if any(row.get("id") == model and row.get("loaded") for row in served.json()["data"]):
            return
        body: dict[str, Any] = {"model_path": path, "use_saved_settings": True}
        if variant:
            body["gguf_variant"] = variant
        deadline = time.monotonic() + LOAD_WAIT_S
        while True:
            answer = http.post("/v1/load", json=body)
            if answer.status_code != 409 or time.monotonic() > deadline:
                break
            time.sleep(20)
        if answer.is_error:
            raise RuntimeError(f"Unsloth did not load the model (HTTP {answer.status_code}).")


def _newest_result(item: dict[str, Any], since: str) -> dict[str, Any] | None:
    from lm_optimizer.services.sandbox_history import list_runs, run_id

    for row in list_runs(limit=50):
        if (
            row.get("task") == item["task"]
            and row.get("model") == item["model"]
            and str(row.get("ts") or "") >= since
        ):
            return {**row, "run_id": run_id(row)}
    return None


def _run(item: dict[str, Any]) -> dict[str, Any]:
    engine = item["engine"]
    environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    if item["task"] in JOBS:
        if engine in ENGINES:
            environment[ENGINES[engine][1]] = engine_url(engine)
            if engine == "unsloth":
                _load_in_unsloth(item["model"])
        from lm_optimizer.services.agent_setup import run_job

        return run_job(item, environment)
    backend, origin = engine, "local"
    if engine.startswith("api:"):
        from lm_optimizer.services import api_connections

        connection = api_connections.get(engine[4:])
        if not connection.may_test():
            raise RuntimeError("The user has not allowed tests with this API connection.")
        backend, origin = "api", "local" if connection.local else "frontier"
        environment["API_CONNECTION"] = connection.name
    else:
        # The command line reads the address from the environment only.
        environment[ENGINES[engine][1]] = engine_url(engine)
        if engine == "unsloth":
            _load_in_unsloth(item["model"])
    since = datetime.now().isoformat(timespec="seconds")
    arguments = [
        "--backend", backend, "lab", "sandbox", "--task", item["task"], "--model", item["model"],
        "--reasoning", item["reasoning"], "--origin", origin,
    ]  # fmt: skip
    if item.get("max_output_tokens"):
        arguments += ["--max-output-tokens", str(item["max_output_tokens"])]
    done = subprocess.run(  # noqa: S603 - fixed program, validated arguments, no shell
        program(*arguments), cwd=str(state_root()), env=environment, stdin=subprocess.DEVNULL,
        capture_output=True, encoding="utf-8", errors="replace", timeout=RUN_LIMIT_S,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )  # fmt: skip
    row = _newest_result(item, since)
    if row is None:
        text = (done.stdout + "\n" + done.stderr).strip()
        raise RuntimeError(text[-600:] or f"The test ended with code {done.returncode}.")
    return {
        "run_id": row["run_id"], "score": row.get("final_score"),
        "passed": row.get("final_success"), "tokens_per_second": row.get("generation_tok_s"),
        "status": row.get("status"), "error": str(row.get("error") or "")[:600],
    }  # fmt: skip


def _forget_old() -> None:
    limit = time.time() - KEEP_DAYS * 86400
    for path in [*folder().glob("*.json"), *folder().glob("*.cancel"), *folder().glob("*.part")]:
        try:
            if path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            continue


def work() -> None:
    """Run everything that waits, then end. A second worker ends at once."""
    folder().mkdir(parents=True, exist_ok=True)
    for _ in range(10):  # ``worker_alive`` holds the lock for a moment
        try:
            acquire_lock("agent queue", folder())
            break
        except JobBusyError:
            time.sleep(0.3)
    else:
        return
    try:
        _forget_old()
        for item in items():  # left over from a worker that was stopped
            if item["state"] == "running":
                again = item["starts"] < MAX_STARTS
                note = {} if again else {"error": "Stopped twice before it finished."}
                _write({**item, "state": "queued" if again else "failed", **note})
        while item := next((row for row in items() if row["state"] == "queued"), None):
            if _cancel_flag(item["batch"]).exists():
                _write({**item, "state": "cancelled"})
                continue
            item.update(state="running", starts=item["starts"] + 1, started=time.time())
            _write(item)
            try:
                item.update(state="done", result=_run(item))
            except Exception as exc:  # one broken test must not stop the others
                item.update(state="failed", error=f"{type(exc).__name__}: {exc}"[:800])
            item["finished"] = time.time()
            _write(item)
    finally:
        release_lock(folder())
