"""Pure scheduling logic for the app-owned job scheduler."""
from __future__ import annotations

import re
import sys
from datetime import datetime, time, timedelta
from typing import Any

POST_ACTIONS = ("continue", "stop_scheduler", "stop_lms", "exit_app")
KINDS = ("optimize", "ladder", "sandbox", "mtp")
_DELAY = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def parse_trigger(spec: dict[str, Any]) -> dict[str, Any]:
    """Normalise a trigger spec into a dict used by due/advance logic."""
    spec = spec or {}
    kind = str(spec.get("type") or "at")
    if kind == "delay":
        if spec.get("seconds") is not None:
            return {
                "type": kind, "kind": kind, "seconds": int(spec["seconds"])
            }
        match = _DELAY.match(str(spec.get("value") or ""))
        if not match or not any(match.groups()):
            raise ValueError("delay must look like 2h30m")
        hours, minutes, seconds = (int(x or 0) for x in match.groups())
        return {"type": kind, "kind": kind, "seconds": hours * 3600 + minutes * 60 + seconds}
    if kind == "at":
        value = str(spec.get("value") or "")
        if not value:
            raise ValueError("at trigger needs an ISO date/time")
        target = datetime.fromisoformat(value)
        return {"type": kind, "kind": kind, "at": target, "value": value}
    if kind in ("daily", "weekly"):
        value = str(spec.get("value") or "")
        try:
            parsed = time.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{kind} trigger needs HH:MM") from exc
        result: dict[str, Any] = {
            "type": kind, "kind": kind,
            "time": value, "parsed_time": parsed, "value": value,
        }
        if kind == "weekly":
            result["days"] = [str(d).lower() for d in (spec.get("days") or [])]
        return result
    raise ValueError(f"unknown trigger type {kind!r}")


def _time_of(now: datetime) -> time:
    return now.time().replace(tzinfo=None)


def quiet_active(now: datetime, quiet: dict[str, Any]) -> bool:
    """True when local time falls inside the configured quiet window."""
    if not (quiet or {}).get("enabled"):
        return False
    start = time.fromisoformat(str(quiet["start"]))
    end = time.fromisoformat(str(quiet["end"]))
    current = _time_of(now)
    if start <= end:
        return start <= current <= end
    return current >= start or current <= end  # window crosses midnight


def next_run_at(trigger: dict[str, Any], now: datetime, last_run_at=None) -> datetime | None:
    """Return the next due datetime, or None for a spent one-shot trigger."""
    parsed = parse_trigger(trigger)
    if parsed["kind"] == "delay":
        base = last_run_at if isinstance(last_run_at, datetime) else now
        return base + timedelta(seconds=parsed["seconds"])
    if parsed["kind"] == "at":
        return parsed["at"] if not last_run_at else None
    candidate = datetime.combine(now.date(), parsed["parsed_time"])
    if candidate < now:
        candidate += timedelta(days=1)
    if parsed["kind"] == "weekly":
        days = parsed.get("days") or []
        for _ in range(8):
            if candidate.strftime("%a").lower() in days:
                return candidate
            candidate += timedelta(days=1)
        return None
    return candidate


def is_due(job: dict[str, Any], now: datetime) -> bool:
    """True when a job should be launched now.

    One-shot jobs that are up to 30 minutes late still run (daemon was down);
    later ones are considered missed and are not launched.
    """
    if not job.get("enabled", True):
        return False
    parsed = job.get("trigger") or {}
    if parse_trigger(parsed)["kind"] == "at":
        target = parse_trigger(parsed)["at"]
        return target <= now <= target + timedelta(minutes=30)
    target = next_run_at(parsed, now, job.get("last_run_at"))
    return target is not None and now >= target


def job_command(job: dict[str, Any]) -> list[str]:
    """Map a job definition to the exact CLI command for its kind."""
    kind = str(job.get("kind"))
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    models = list(job.get("models") or [])
    params = job.get("params") or {}
    # The interpreter that runs this program, never whatever "python" the
    # current folder or PATH offers. The packaged engine accepts ``-m`` too.
    base = [sys.executable, "-m", "lm_optimizer"]
    if kind == "optimize":
        cmd = base + ["optimize", models[0], "--profile", str(params.get("profile", "balanced"))]
        if params.get("max_context"):
            cmd += ["--max-context", str(params["max_context"])]
        return cmd + ["--yes", "--no-ask-tests", "--preset", str(params.get("preset", "quick"))]
    if kind == "ladder":
        cmd = base + ["lab", "context-explorer", models[0],
                      "--min-context", str(params.get("min_context", 2048)),
                      "--max-context", str(params.get("max_context", 131072)),
                      "--repetitions", "1", "--detailed"]
        return cmd
    if kind == "sandbox":
        return base + ["lab", "sandbox-all", "--model", models[0],
                       "--context", str(params.get("context", 8192)),
                       "--tasks", ",".join(params.get("tasks") or [])]
    return base + ["lab", "mtp", "--model", models[0],
                   "--config", str(params.get("config") or "CONFIG_REQUIRED")]


def post_action(action: str | None) -> str:
    """Validate and normalise the post-job action."""
    value = str(action or "continue")
    if value not in POST_ACTIONS:
        raise ValueError(f"unknown post action {value!r}")
    return value
