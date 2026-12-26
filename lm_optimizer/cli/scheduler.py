"""CLI sub-app for the app-owned scheduler."""
from __future__ import annotations

import json
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table

from lm_optimizer.paths import state_root, which
from lm_optimizer.services.scheduler import job_command, post_action
from lm_optimizer.storage.schedule_store import (
    load_jobs,
    load_state,
    save_jobs,
    save_state,
)

ROOT = state_root()
JOBS_PATH = ROOT / "data" / "schedule.json"
STATE_PATH = ROOT / "data" / "schedule_state.json"

scheduler_app = typer.Typer(name="schedule", help="Schedule model tests", add_completion=False)
console = Console()


def _new_job(kind, models, delay, at, daily, weekly, days, force, action, params):
    chosen = [x for x in (delay, at, daily, weekly) if x]
    if len(chosen) != 1 or not models:
        console.print("[red]Provide exactly one trigger and at least one --model.[/red]")
        raise typer.Exit(2)
    trigger = {}
    if delay:
        trigger = {"type": "delay", "value": delay}
    elif at:
        trigger = {"type": "at", "value": at}
    elif daily:
        trigger = {"type": "daily", "value": daily}
    else:
        trigger = {"type": "weekly", "value": weekly, "days": [d.strip() for d in days.split(",") if d.strip()]}
    parsed = {}
    for item in params or []:
        if "=" in item:
            k, v = item.split("=", 1)
            parsed[k] = v
    return {
        "id": f"job-{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "models": list(models),
        "params": parsed,
        "trigger": trigger,
        "force_during_quiet": bool(force),
        "post_action": post_action(action),
        "enabled": True,
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "last_run_at": None,
    }


@scheduler_app.command("add")
def add(
    kind: str = typer.Option(..., "--kind"),
    models: list[str] = typer.Option(..., "--models"),
    delay: Optional[str] = typer.Option(None, "--delay"),
    at: Optional[str] = typer.Option(None, "--at"),
    daily: Optional[str] = typer.Option(None, "--daily"),
    weekly: Optional[str] = typer.Option(None, "--weekly"),
    days: str = typer.Option("", "--days", help="mon,tue,... for weekly"),
    force_during_quiet: bool = typer.Option(False, "--force-during-quiet"),
    action: str = typer.Option("continue", "--post-action"),
    param: Optional[list[str]] = typer.Option(None, "--param", help="key=value"),
):
    """Add a scheduled job."""
    jobs = load_jobs(JOBS_PATH)
    job = _new_job(kind, models, delay, at, daily, weekly, days,
                   force_during_quiet, action, param)
    jobs.append(job)
    save_jobs(JOBS_PATH, jobs)
    console.print(f"Added {job['id']} ({kind}, {', '.join(models)})")


@scheduler_app.command("list")
def list_jobs(all_jobs: bool = typer.Option(False, "--all")):
    jobs = load_jobs(JOBS_PATH)
    visible = jobs if all_jobs else [j for j in jobs if j.get("enabled", True)]
    if not visible:
        console.print("[yellow]No scheduled jobs.[/yellow]")
        return
    table = Table(title="Scheduled jobs")
    for col in ("ID", "Kind", "Models", "Trigger", "Status", "Next"):
        table.add_column(col)
    for job in visible:
        table.add_row(
            str(job.get("id")), str(job.get("kind")),
            ", ".join(job.get("models") or []),
            json.dumps(job.get("trigger") or {}),
            str(job.get("status")), str(job.get("next_run_at") or "-"),
        )
    console.print(table)


@scheduler_app.command("cancel")
def cancel(job_id: str = typer.Argument(...)):
    jobs = load_jobs(JOBS_PATH)
    keep = [j for j in jobs if str(j.get("id")) != job_id]
    if len(keep) == len(jobs):
        console.print(f"[red]Unknown job {job_id}[/red]")
        raise typer.Exit(1)
    save_jobs(JOBS_PATH, keep)
    console.print(f"Cancelled {job_id}")


@scheduler_app.command("enable")
def enable(job_id: str = typer.Argument(...)):
    jobs = load_jobs(JOBS_PATH)
    for job in jobs:
        if str(job.get("id")) == job_id:
            job["enabled"] = True
    save_jobs(JOBS_PATH, jobs)


@scheduler_app.command("disable")
def disable(job_id: str = typer.Argument(...)):
    jobs = load_jobs(JOBS_PATH)
    for job in jobs:
        if str(job.get("id")) == job_id:
            job["enabled"] = False
    save_jobs(JOBS_PATH, jobs)


@scheduler_app.command("quiet")
def quiet(
    enable_quiet: bool = typer.Option(False, "--enable"),
    disable_quiet: bool = typer.Option(False, "--disable"),
    start: str = typer.Option("23:00", "--start"),
    end: str = typer.Option("06:00", "--end"),
):
    state = load_state(STATE_PATH)
    if enable_quiet or disable_quiet:
        state["quiet"] = {"enabled": enable_quiet and not disable_quiet,
                          "start": start, "end": end}
    save_state(STATE_PATH, state)
    console.print(f"Quiet hours: {state['quiet']}")


STARTUP_FILE_NAME = "lm-optimizer-scheduler.cmd"


def _startup_dir() -> Path:
    """The per-user Startup folder (Windows)."""
    import os

    return (
        Path(os.environ.get("APPDATA", str(Path.home())))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


@scheduler_app.command("startup")
def startup(
    install: bool = typer.Option(
        False, "--install", help="Start the scheduler daemon when the user logs in"
    ),
    uninstall: bool = typer.Option(
        False, "--uninstall", help="Remove the startup entry"
    ),
):
    """Show or change whether the scheduler daemon starts with the PC.

    Windows writes a small .cmd into the user's Startup folder, so the daemon
    is running after login and scheduled jobs (including outside working
    hours) fire. Quiet hours are separate: `schedule quiet --enable`.
    """
    import os
    import sys

    if os.name != "nt":
        console.print("[yellow]Autostart is automated on Windows only.[/yellow]")
        console.print(
            "Add this to cron or a systemd user unit: "
            f"{sys.executable} -m lm_optimizer.cli.main schedule daemon"
        )
        raise typer.Exit(1)

    path = _startup_dir() / STARTUP_FILE_NAME
    if install:
        _startup_dir().mkdir(parents=True, exist_ok=True)
        path.write_text(
            "@echo off\r\n"
            "rem Start the LLMOptimiser scheduler with the user session.\r\n"
            f'"{sys.executable}" -m lm_optimizer.cli.main schedule daemon\r\n',
            encoding="utf-8",
        )
        console.print(f"[green]Installed[/green] {path}")
    elif uninstall:
        if path.exists():
            path.unlink()
            console.print(f"[green]Removed[/green] {path}")
        else:
            console.print("[yellow]No startup entry to remove[/yellow]")
    else:
        state = "installed" if path.exists() else "not installed"
        console.print(f"Scheduler autostart: {state} ({path})")


@scheduler_app.command("status")
def status():
    state = load_state(STATE_PATH)
    console.print(json.dumps(state, indent=2, ensure_ascii=False))


@scheduler_app.command("run-now")
def run_now(job_id: str = typer.Argument(...)):
    jobs = load_jobs(JOBS_PATH)
    job = next((j for j in jobs if str(j.get("id")) == job_id), None)
    if job is None:
        console.print(f"[red]Unknown job {job_id}[/red]")
        raise typer.Exit(1)
    ok, message = subprocess.run(job_command(job)).returncode, "finished"
    console.print(f"{job_id}: rc={ok} {message}")


@scheduler_app.command("daemon")
def daemon(interval: int = typer.Option(30, "--interval")):
    """Run the scheduler loop in the foreground."""
    from lm_optimizer.services.scheduler import quiet_active
    from lm_optimizer.services.scheduler_daemon import (
        apply_post_action,
        apply_quiet_transition,
        poll_running,
        run_once,
    )

    console.print("Scheduler daemon started (Ctrl+C to stop)")
    while True:
        now = datetime.now()
        state = load_state(STATE_PATH)
        jobs = load_jobs(JOBS_PATH)
        quiet_now = quiet_active(now, state.get("quiet") or {})
        apply_quiet_transition(
            state, jobs, now=now,
            terminator=lambda pid: subprocess.run([which("taskkill") or "taskkill.exe", "/PID", str(pid), "/F"]).returncode == 0,
            pauser=lambda rid: _set_pause_flag(True),
        )
        _set_pause_flag(quiet_now)
        touched = [j["id"] for j in jobs if j.get("status") == "running"]
        run_once(state, jobs, now=now, starter=subprocess.Popen, clean=_host_clean)
        poll_running(jobs)
        for job in jobs:
            if job.get("status") in ("running", "pending", "paused", "resumed", "interrupted"):
                continue
            action = apply_post_action(job.get("post_action"))
            if action == "stop_scheduler":
                console.print("post-action stop_scheduler")
                _save_merged(jobs)
                save_state(STATE_PATH, state)
                return
            if action == "stop_lms":
                subprocess.run([_lms_path(), "server", "stop"])
                job["post_action"] = "continue"
                console.print("post-action stop_lms")
            elif action == "exit_app":
                _save_merged(jobs)
                save_state(STATE_PATH, state)
                raise SystemExit(0)
        for job_id in state.get("forced_job_ids", []):
            if job_id not in touched:
                state["forced_job_ids"].remove(job_id)
        _save_merged(jobs)
        save_state(STATE_PATH, state)
        time.sleep(interval)


def _lms_path() -> str:
    """Locate LM Studio's ``lms`` CLI without hardcoding one machine's path."""
    import os
    from pathlib import Path

    found = which("lms")
    if found:
        return found
    candidates = [
        Path.home() / ".lmstudio" / "bin" / "lms.exe",
        Path(os.environ.get("LMSTUDIO_HOME", "")) / "bin" / "lms.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return str(candidates[0])


def _host_clean() -> bool:
    try:
        from lm_optimizer.services.joblock import _holder_alive, _lock_path, _read_holder

        holder = _read_holder(_lock_path())
        if holder and _holder_alive(holder):
            return False
        out = subprocess.check_output([_lms_path(), "ps"], text=True, timeout=20)
        return "No models are currently loaded" in out
    except Exception:
        return False


def _set_pause_flag(active: bool) -> None:
    from lm_optimizer.storage.run_checkpoint import checkpoint_dir

    path = Path(str(checkpoint_dir())) / "scheduler_pause.flag"
    try:
        if active:
            path.write_text("scheduler quiet hours", encoding="utf-8")
        elif path.exists():
            path.unlink()
    except Exception:
        pass


def _save_merged(local_jobs: list[dict[str, Any]]) -> None:
    """Keep edits made while a job was running (CLI/API writes to disk)."""
    disk_jobs = load_jobs(JOBS_PATH)
    updated = {str(j.get("id")): j for j in local_jobs}
    keys = ("status", "last_run_at", "last_error", "pid", "started_at")
    for job in disk_jobs:
        src = updated.get(str(job.get("id")))
        if src:
            for key in keys:
                if key in src:
                    job[key] = src[key]
    save_jobs(JOBS_PATH, disk_jobs)
