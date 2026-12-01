"""Shared sandbox timeout helper: min-speed based with a 15-minute reserve."""

from __future__ import annotations

from lm_optimizer.services.sandbox_lab import (
    SandboxTask,
    SandboxTaskKind,
    compute_sandbox_timeout,
)


def _task(timeout_s=300.0, max_output_tokens=2048):
    return SandboxTask(
        id="t",
        kind=SandboxTaskKind.TEXT,
        title="t",
        prompt="p",
        timeout_s=timeout_s,
        max_output_tokens=max_output_tokens,
    )


def test_default_min_speed_cannot_shorten_task_timeout():
    task = _task(timeout_s=300.0, max_output_tokens=2048)
    # 2048 / 1.0 + 900 = 2948 -> helper must extend, never shorten.
    assert compute_sandbox_timeout(task, 1.0) == 2948.0


def test_positive_custom_speed():
    task = _task(timeout_s=60.0, max_output_tokens=4096)
    # 4096 / 4 + 900 = 1924
    assert compute_sandbox_timeout(task, 4.0) == 1924.0


def test_zero_uses_task_default():
    task = _task(timeout_s=450.0, max_output_tokens=4096)
    assert compute_sandbox_timeout(task, 0) == 450.0


def test_negative_speed_falls_back_to_task_default():
    task = _task(timeout_s=450.0, max_output_tokens=4096)
    assert compute_sandbox_timeout(task, -2.0) == 450.0


def test_malformed_speed_falls_back_to_task_default():
    task = _task(timeout_s=450.0, max_output_tokens=4096)
    assert compute_sandbox_timeout(task, "not-a-number") == 450.0  # type: ignore[arg-type]
    assert compute_sandbox_timeout(task, None) == 450.0  # type: ignore[arg-type]


def test_result_never_below_task_default():
    task = _task(timeout_s=10000.0, max_output_tokens=512)
    assert compute_sandbox_timeout(task, 1.0) == 10000.0
