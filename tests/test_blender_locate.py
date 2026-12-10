"""Blender executable discovery for the independent harness checks.

Blender itself runs only through the MCP session; ``find_blender`` is still
needed because the harness opens a saved .blend in a separate Blender process
to inspect and render it (not to run model-written Python).
"""

from __future__ import annotations


from lm_optimizer.services import blender_locate
from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS
from lm_optimizer.services.sandbox_runner import build_command_for


def test_env_var_wins(tmp_path, monkeypatch):
    exe = tmp_path / "blender.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("BLENDER_PATH", str(exe))
    assert blender_locate.find_blender() == str(exe)


def test_blender_tasks_have_no_command():
    """MCP drives the live session; nothing shells out to Blender."""
    for task_id in ("blender_city", "blender_product"):
        assert build_command_for(SANDBOX_TASKS[task_id]) == ""


def test_quoted_executable_passes_the_allowlist(tmp_path):
    from lm_optimizer.services.sandbox_lab import SandboxPolicy

    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("blender",))
    command = (
        '"C:/Program Files/Blender/blender.exe" --background --python-expr 1'
    )
    assert policy.is_command_allowed(command)


def test_web_tasks_stay_command_free():
    assert build_command_for(SANDBOX_TASKS["company_website"]) == ""
