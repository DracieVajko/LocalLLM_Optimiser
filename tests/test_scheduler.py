"""Pure scheduler logic (Task 1)."""
import sys
from datetime import datetime

from lm_optimizer.services import scheduler


def test_parse_delay():
    assert scheduler.parse_trigger({"type": "delay", "value": "2h30m"})["seconds"] == 9000


def test_parse_at_daily_weekly():
    assert scheduler.parse_trigger({"type": "at", "value": "2026-11-28T08:30"})["kind"] == "at"
    assert scheduler.parse_trigger({"type": "daily", "value": "08:30"})["time"] == "08:30"
    assert scheduler.parse_trigger(
        {"type": "weekly", "days": ["mon", "wed"], "value": "08:30"}
    )["days"] == ["mon", "wed"]


def test_quiet_blocks_automatic_start():
    quiet = {"enabled": True, "start": "23:00", "end": "06:00"}
    assert scheduler.quiet_active(datetime(2026, 11, 28, 1, 0), quiet) is True
    assert scheduler.quiet_active(datetime(2026, 11, 28, 8, 30), quiet) is False


def test_missed_one_shot_policy():
    job = {"trigger": {"type": "at", "value": "2026-11-28T08:30"}}
    assert scheduler.is_due(job, datetime(2026, 11, 28, 8, 45)) is True
    assert scheduler.is_due(job, datetime(2026, 11, 28, 10, 0)) is False


def test_job_command_mapping():
    job = {"kind": "mtp", "models": ["m"], "params": {"config": "c.json"}}
    assert scheduler.job_command(job) == [
        sys.executable, "-m", "lm_optimizer", "lab", "mtp",
        "--model", "m", "--config", "c.json",
    ]


def test_post_action_default():
    assert scheduler.post_action(None) == "continue"
    assert scheduler.post_action("stop_lms") == "stop_lms"
