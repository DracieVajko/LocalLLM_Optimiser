"""Sandbox runner unit tests (P4 execution half)."""
import gzip
import sys


from lm_optimizer.services.sandbox_lab import (
    SandboxCheck,
    SandboxPolicy,
    SandboxTask,
    SandboxTaskKind,
)
from lm_optimizer.services.sandbox_runner import (
    RAW_OUTPUT_SIDECAR,
    THINKING_SIDECAR,
    GeneratedText,
    SandboxRunner,
    looks_like_blend,
    read_workdir_files,
    run_command,
)


def _task(**kw):
    base = dict(
        id="t",
        kind=SandboxTaskKind.WEB,
        title="t",
        prompt="p",
        checks=[],
        max_repair_attempts=2,
        timeout_s=10,
        artifacts=("index.html",),
    )
    base.update(kw)
    return SandboxTask(**base)


def test_run_command_blocks_non_allowlisted(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("python",))
    result = run_command("cmd /c echo hi", tmp_path, policy)
    assert not result.ok
    assert "not allowed" in result.error
    # The error must not leak the full host path.
    assert str(tmp_path) not in result.error


def test_large_stl_artifact_is_read(tmp_path):
    """A real CAD export is easily above the text cap - it must not vanish."""
    stl = tmp_path / "part.stl"
    stl.write_bytes(b"solid big\n" + b"facet normal 0 0 0\n" * 40_000 + b"endsolid\n")
    assert stl.stat().st_size > 512_000

    files = read_workdir_files(tmp_path)

    assert "part.stl" in files
    assert len(files["part.stl"]) == stl.stat().st_size


def test_large_text_artifact_is_still_skipped(tmp_path):
    (tmp_path / "notes.md").write_text("x" * 600_000, encoding="utf-8")

    assert "notes.md" not in read_workdir_files(tmp_path)


def test_continuation_stats_are_merged_not_overwritten():
    """A continued reply must report all its tokens, not only the last part."""
    from lm_optimizer.services.sandbox_runner import merge_generation_stats

    first = {
        "time_to_first_token_seconds": 0.4,
        "tokens_per_second": 10.0,
        "total_output_tokens": 100,
        "input_tokens": 300,
    }
    continuation = {
        "time_to_first_token_seconds": 9.0,
        "tokens_per_second": 5.0,
        "total_output_tokens": 50,
        "input_tokens": 800,
    }

    merged = merge_generation_stats([first, continuation])

    assert merged["total_output_tokens"] == 150
    # 100 tokens at 10 t/s + 50 at 5 t/s = 20 s -> 7.5 t/s overall.
    assert merged["tokens_per_second"] == 7.5
    # The first token belongs to the task's first request.
    assert merged["time_to_first_token_seconds"] == 0.4
    assert merged["input_tokens"] == 300
    assert merge_generation_stats([]) == {}


def test_run_command_runs_allowlisted(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("python",))
    result = run_command(
        f'{sys.executable} -c "print(123)"', tmp_path, policy, timeout_s=30
    )
    assert result.ok
    assert "123" in result.stdout


def test_run_command_respects_timeout(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("python",))
    result = run_command(
        f'{sys.executable} -c "import time; time.sleep(5)"',
        tmp_path,
        policy,
        timeout_s=1,
    )
    assert not result.ok
    assert "timeout" in result.error


def test_run_command_captures_nonzero_exit(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("python",))
    result = run_command(
        f'{sys.executable} -c "import sys; sys.exit(3)"', tmp_path, policy, timeout_s=30
    )
    assert not result.ok
    assert result.exit_code == 3


def test_read_workdir_files(tmp_path):
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.txt").write_text("x", encoding="utf-8")
    files = read_workdir_files(tmp_path)
    assert "index.html" in files
    assert "sub/a.txt" in files


def test_runner_scores_and_repairs(tmp_path):
    from lm_optimizer.services.sandbox_lab import SandboxCheck

    task = _task(
        checks=[
            SandboxCheck("has_html", "regex", r"<html", weight=1.0),
            SandboxCheck("has_title", "regex", r"<title", weight=1.0),
        ]
    )
    policy = SandboxPolicy(workdir=tmp_path / "wd", allowed_executables=())
    runner = SandboxRunner(task=task, policy=policy, workdir=tmp_path / "wd")

    calls = []

    def generate(feedback: str) -> str:
        calls.append(feedback)
        if len(calls) == 1:
            return "<html>no title</html>"
        return "<html><title>ok</title></html>"

    result = runner.run(generate)
    assert result.first_pass_success is False
    assert result.final_success is True
    assert result.repair_count == 1
    # The second attempt must receive EVIDENCE, not a solution.
    assert calls[1]
    assert "A required element is missing or wrong." in calls[1]
    assert result.penalized_score < result.final_score


def test_runner_reports_failure_after_budget(tmp_path):
    from lm_optimizer.services.sandbox_lab import SandboxCheck

    task = _task(
        max_repair_attempts=1,
        checks=[SandboxCheck("impossible", "regex", r"NEVER_MATCHES_XYZ", weight=1.0)],
    )
    policy = SandboxPolicy(workdir=tmp_path / "wd")
    runner = SandboxRunner(task=task, policy=policy, workdir=tmp_path / "wd")

    def generate(feedback: str) -> str:
        return "<html></html>"

    result = runner.run(generate)
    assert result.final_success is False
    assert len(result.attempts) == 2  # first try + one repair
    assert result.repair_count == 1


def test_runner_retains_raw_output_and_thinking(tmp_path):
    """Model text not in the artefact is saved as sidecars, not scored."""
    task = _task(checks=[SandboxCheck("has_html", "regex", r"<html", weight=1.0)])
    workdir = tmp_path / "wd"
    policy = SandboxPolicy(workdir=workdir)
    runner = SandboxRunner(task=task, policy=policy, workdir=workdir)

    reply = GeneratedText("We need a page.\n<html>done</html>", thinking="Plan: make a page")
    result = runner.run(lambda feedback: reply)

    assert result.final_success is True
    # The artefact is the clean payload only.
    assert (workdir / "index.html").read_text(encoding="utf-8") == "<html>done</html>"
    # The reasoning preamble and the separate thinking channel are retained.
    raw = (workdir / RAW_OUTPUT_SIDECAR).read_text(encoding="utf-8")
    assert "We need a page" in raw
    assert "attempt 0" in raw
    think = (workdir / THINKING_SIDECAR).read_text(encoding="utf-8")
    assert "Plan: make a page" in think
    # Sidecars must never enter the scored artefact list.
    assert "index.html" in result.artifacts
    assert RAW_OUTPUT_SIDECAR not in task.artifacts


def test_runner_materialises_into_workdir(tmp_path):
    task = _task()
    workdir = tmp_path / "wd"
    policy = SandboxPolicy(workdir=workdir)
    runner = SandboxRunner(task=task, policy=policy, workdir=workdir)
    runner.run(lambda feedback: "<html>done</html>")
    assert (workdir / "index.html").read_text(encoding="utf-8") == "<html>done</html>"


def test_runner_does_not_score_audit_sidecars(tmp_path):
    """A regex must not pass because the raw reply contains the magic word."""
    task = _task(
        checks=[
            SandboxCheck("needle", "regex", r"NEEDLE", weight=1.0, critical=True)
        ],
        artifacts=("index.html",),
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task, policy=SandboxPolicy(workdir=workdir), workdir=workdir
    )
    reply = "We need NEEDLE in the plan.\n\n<html><body>clean</body></html>"
    result = runner.run(lambda feedback: reply)

    assert result.final_success is False
    assert "needle" in result.critical_failures
    assert (workdir / "index.html").read_text(encoding="utf-8") == (
        "<html><body>clean</body></html>"
    )
    raw = (workdir / RAW_OUTPUT_SIDECAR).read_text(encoding="utf-8")
    assert "NEEDLE" in raw


def test_runner_marks_reasoning_only_text_as_not_measured(tmp_path):
    """A reply that is only a planning trace has no viewable answer."""
    task = _task(
        kind=SandboxTaskKind.TEXT,
        artifacts=("output.txt",),
        max_repair_attempts=0,
        checks=[SandboxCheck("min_words", "min_words", 5, weight=1.0, critical=True)],
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task, policy=SandboxPolicy(workdir=workdir), workdir=workdir
    )
    reply = (
        "We need answer the task. The user wants a report. Let me think. "
        "I need to be careful. The prompt asks for headings."
    )
    result = runner.run(lambda feedback: reply)

    assert result.status == "not_measured"
    assert result.final_success is False
    assert (workdir / "output.txt").read_text(encoding="utf-8") == ""
    raw = (workdir / RAW_OUTPUT_SIDECAR).read_text(encoding="utf-8")
    assert "We need answer the task" in raw


def test_looks_like_blend_accepts_uncompressed_zstd_and_gzip():
    payload = b"BLENDER-v300" + b"\x00" * 16
    assert looks_like_blend(payload)
    assert looks_like_blend(gzip.compress(payload))
    # Blender 3.0+ default: zstd frame magic (decoder may be absent).
    assert looks_like_blend(b"\x28\xb5\x2f\xfd" + b"\x00" * 64)
    assert not looks_like_blend(b"not a blend file")


def test_blender_command_runs_once_per_attempt(tmp_path):
    script = (
        "from pathlib import Path\n"
        "Path('runs.txt').open('a', encoding='utf-8').write('x')\n"
        "Path('scene.blend').write_bytes(b'BLENDER' + b'0' * 200000)\n"
        "Path('frames').mkdir(exist_ok=True)\n"
        "Path('frames/frame_0001.png').write_bytes(b'png')\n"
    )
    task = _task(
        kind=SandboxTaskKind.BLENDER,
        artifacts=("build_scene.py",),
        max_repair_attempts=0,
        checks=[SandboxCheck("always", "custom", None, weight=1.0)],
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir, allowed_executables=("python",)),
        workdir=workdir,
        command=f'"{sys.executable}" build_scene.py',
        custom_checks={"always": (True, "ok")},
        blender_mode="script",
    )
    result = runner.run(lambda feedback: script)
    assert result.final_success is True
    assert (workdir / "runs.txt").read_text(encoding="utf-8") == "x"
    assert (workdir / "frames" / "frame_0001.png").exists()


def test_blender_without_executable_fails_blend_runs_with_a_reason(tmp_path):
    task = _task(
        kind=SandboxTaskKind.BLENDER,
        artifacts=("build_scene.py",),
        max_repair_attempts=0,
        checks=[SandboxCheck("blend_runs", "custom", None, weight=1.0, critical=True)],
    )
    policy = SandboxPolicy(workdir=tmp_path / "wd", allowed_executables=("blender",))
    runner = SandboxRunner(
        task=task,
        policy=policy,
        workdir=tmp_path / "wd",
        command="",
        blender_mode="script",
    )
    result = runner.run(
        lambda feedback: "import bpy\nbpy.ops.mesh.primitive_cube_add()"
    )
    first = result.attempts[0]
    assert first.passed is False
    assert "blend_runs" in result.critical_failures
    # The reason must name the real cause, not a fake exit=0 pass.
    assert "blender executable not found" in first.error
    assert not first.passed or "exit=0" not in first.error


def test_blender_repair_does_not_reuse_stale_artifacts(tmp_path):
    first = (
        "from pathlib import Path\n"
        "Path('scene.blend').write_bytes(b'BLENDER' + b'0' * 200000)\n"
        "Path('frames').mkdir(exist_ok=True)\n"
        "Path('frames/frame_0001.png').write_bytes(b'png')\n"
    )
    second = "print('no artifacts this time')\n"
    task = _task(
        kind=SandboxTaskKind.BLENDER,
        artifacts=("build_scene.py",),
        max_repair_attempts=1,
        checks=[SandboxCheck("impossible", "regex", r"NEVER_MATCHES_XYZ", weight=1.0)],
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir, allowed_executables=("python",)),
        workdir=workdir,
        command=f'"{sys.executable}" build_scene.py',
        blender_mode="script",
    )
    result = runner.run(lambda feedback: first if not feedback else second)
    assert result.final_success is False
    assert not (workdir / "scene.blend").exists()
    assert not (workdir / "frames").exists()


def test_blender_mcp_without_bridge_is_not_measured_and_never_runs_python(tmp_path):
    """No bridge -> honest BACKEND_UNAVAILABLE, no script fallback, no score."""
    import socket

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    task = _task(
        kind=SandboxTaskKind.BLENDER,
        artifacts=("build_scene.py", "scene.blend"),
        max_repair_attempts=0,
        checks=[
            SandboxCheck("blend_runs", "custom", None, weight=1.0, critical=True)
        ],
        blender_mode="mcp",
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir, allowed_executables=("python",)),
        workdir=workdir,
        command=f'"{sys.executable}" build_scene.py',
        mcp_host="127.0.0.1",
        mcp_port=port,
    )

    def generate(feedback: str) -> str:  # pragma: no cover - must never run
        raise AssertionError("no model call without a live MCP bridge")

    result = runner.run(generate)
    assert result.status == "not_measured"
    assert result.execution_backend == "mcp"
    assert result.backend_connection_status == "BACKEND_UNAVAILABLE"
    assert "not reachable" in result.error
    assert result.final_score == 0.0
    assert not (workdir / "build_scene.py").exists()


def test_cad_without_the_engine_server_is_not_measured(tmp_path, monkeypatch):
    """A missing cad server is an environment failure, never a model 0.0."""
    from lm_optimizer.services import sandbox_runner

    task = _task(
        kind=SandboxTaskKind.CAD,
        artifacts=("model.py", "part.stl"),
        max_repair_attempts=0,
        checks=[
            SandboxCheck("model_runs", "exit_code", None, weight=1.0, critical=True)
        ],
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
        command="cad run model.py",
    )
    monkeypatch.setattr(
        sandbox_runner,
        "_cad_server_error",
        lambda: "cad server is not running: run 'cad server start'",
    )

    def generate(feedback: str):  # pragma: no cover - must never run
        raise AssertionError("the model must not be called without cad")

    result = runner.run(generate)

    assert result.status == "not_measured"
    assert result.backend_connection_status == "BACKEND_UNAVAILABLE"
    assert result.execution_backend == "cad"
    assert "cad server is not running" in result.error
    assert result.final_score is None or result.final_score == 0.0


def test_minecraft_atlas_is_injected_before_the_artifact_is_written(tmp_path):
    """The runner, not the caller, must own atlas injection for every path."""
    from dataclasses import replace

    from lm_optimizer.services.sandbox_lab import (
        MINECRAFT_ATLAS_BASE64,
        MINECRAFT_ATLAS_PLACEHOLDER,
        MINECRAFT_WORLD_TASK,
    )

    task = replace(MINECRAFT_WORLD_TASK, max_repair_attempts=0, checks=[])
    html = (
        "<!DOCTYPE html><html><body><canvas></canvas><script>"
        'const ATLAS_URI = "' + MINECRAFT_ATLAS_PLACEHOLDER + '";'
        "</script></body></html>"
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
    )
    runner.run(lambda feedback: html)
    written = (workdir / "index.html").read_text(encoding="utf-8")
    assert MINECRAFT_ATLAS_PLACEHOLDER not in written
    assert MINECRAFT_ATLAS_BASE64 in written

def test_minecraft_repair_feedback_has_no_scaffold(tmp_path):
    """A failed first try gets Minecraft-specific hints, not a finished world;
    the repaired success is recorded with a lower penalized score."""
    from dataclasses import replace

    from lm_optimizer.services.sandbox_lab import MINECRAFT_WORLD_TASK

    task = replace(
        MINECRAFT_WORLD_TASK,
        max_repair_attempts=1,
        checks=[SandboxCheck("has_good", "regex", r"GOOD", critical=True)],
        artifacts=("index.html",),
    )
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
    )
    seen: list[str] = []

    def generate(feedback: str) -> str:
        seen.append(feedback)
        if not feedback:
            return "<html><body>bad</body></html>"
        assert "never paste base64" in feedback
        # Handing the model a complete template turns the creative benchmark
        # into a paste task.
        assert "<!DOCTYPE html>" not in feedback
        return "<html><body>GOOD</body></html>"

    result = runner.run(generate)

    assert result.first_pass_success is False
    assert result.final_success is True
    assert result.repair_count == 1
    assert result.penalized_score < result.final_score

def test_runner_records_generation_and_prefill_metrics(tmp_path):
    task = _task(checks=[], max_repair_attempts=0)
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
    )

    def generate(feedback: str) -> str:
        return GeneratedText(
            "<html></html>",
            stats={
                "tokens_per_second": 12.5,
                "time_to_first_token_seconds": 0.5,
                "input_tokens": 100,
            },
        )

    result = runner.run(generate)
    payload = result.as_dict()

    assert result.generation_tok_s == 12.5
    assert result.prefill_tok_s == 200.0
    assert payload["generation_tok_s"] == 12.5
    assert payload["prefill_tok_s"] == 200.0


def test_runner_records_thinking_and_generation_time(tmp_path):
    task = _task(checks=[], max_repair_attempts=0)
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
    )

    def generate(feedback: str) -> str:
        return GeneratedText(
            "<html></html>",
            thinking="I should build a page first.",
            stats={
                "tokens_per_second": 9.5,
                "time_to_first_token_seconds": 1.0,
                "input_tokens": 120,
                "total_output_tokens": 40,
            },
        )

    payload = runner.run(generate).as_dict()
    assert payload["thinking_chars"] == len("I should build a page first.")
    assert payload["generate_s"] is not None and payload["generate_s"] >= 0
    assert payload["ttft_s"] == 1.0
    assert payload["prompt_tokens"] == 120
    assert payload["completion_tokens"] == 40
    assert payload["attempts"][0]["thinking_chars"] == payload["thinking_chars"]


def test_runner_keeps_timing_when_output_is_empty(tmp_path):
    task = _task(checks=[], max_repair_attempts=0)
    workdir = tmp_path / "wd"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
    )

    def generate(feedback: str) -> str:
        return GeneratedText(
            "",
            thinking="planning only",
            stats={
                "tokens_per_second": 7.0,
                "time_to_first_token_seconds": 0.5,
                "input_tokens": 50,
                "total_output_tokens": 0,
            },
        )

    result = runner.run(generate)
    payload = result.as_dict()
    assert result.status == "not_measured"
    assert payload["generation_tok_s"] == 7.0
    assert payload["prefill_tok_s"] == 100.0
    assert payload["generate_s"] is not None
    assert payload["thinking_chars"] > 0
