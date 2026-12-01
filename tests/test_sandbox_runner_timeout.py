"""The runner must use the policy timeout (min-speed aware), not the raw task one."""

from __future__ import annotations

from pathlib import Path

from lm_optimizer.services import sandbox_runner
from lm_optimizer.services.sandbox_lab import SandboxPolicy, SandboxTask, SandboxTaskKind


def test_runner_command_uses_policy_timeout(tmp_path: Path, monkeypatch):
    task = SandboxTask(
        id="t",
        kind=SandboxTaskKind.TEXT,
        title="t",
        prompt="p",
        timeout_s=300.0,
        allowed_executables=("python",),
    )
    policy = SandboxPolicy(workdir=tmp_path, timeout_s=9999.0)
    captured = {}

    def fake_run_command(command, workdir, pol, timeout_s=None):
        captured["timeout_s"] = timeout_s

        return sandbox_runner.ExecutionResult(
            ok=True, exit_code=0, stdout="", stderr="", duration_s=0.0
        )

    monkeypatch.setattr(sandbox_runner, "run_command", fake_run_command)
    runner = sandbox_runner.SandboxRunner(
        task=task, policy=policy, workdir=tmp_path, command="python -c \"print(1)\""
    )
    result = runner.run(lambda _feedback: "ok")
    assert result is not None
    assert captured["timeout_s"] == 9999.0, "runner must honour policy.timeout_s"
