"""Blender custom checks: real .blend stats drive camera/light/city verdicts."""

import sys
from types import SimpleNamespace

from lm_optimizer.services import blend_inspect, blender_render, sandbox_runner
from lm_optimizer.services.sandbox_lab import (
    SandboxCheck,
    SandboxPolicy,
    SandboxTask,
    SandboxTaskKind,
)


_NAMES = (
    "blend_has_camera",
    "blend_has_light",
    "city_mesh_count",
    "city_height_variety",
    "city_footprint",
    "camera_frames_scene",
)


def _script():
    return (
        "from pathlib import Path\n"
        "Path('scene.blend').write_bytes(b'BLENDER' + b'0' * 200000)\n"
        "Path('frames').mkdir(exist_ok=True)\n"
        "Path('frames/frame_0001.png').write_bytes(b'png')\n"
    )


def _run(monkeypatch, tmp_path, stats):
    task = SandboxTask(
        id="blender_city",
        kind=SandboxTaskKind.BLENDER,
        title="city",
        prompt="p",
        checks=[SandboxCheck(n, "custom", None, weight=1.0) for n in _NAMES],
        max_repair_attempts=0,
        timeout_s=20,
        artifacts=("build_scene.py",),
    )
    workdir = tmp_path / "wd"
    runner = sandbox_runner.SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir, allowed_executables=("python",)),
        workdir=workdir,
        command=f'"{sys.executable}" build_scene.py',
        # The script backend is chosen explicitly: the default MCP backend
        # would talk to whatever Blender happens to be open (or refuse).
        blender_mode="script",
    )
    monkeypatch.setattr(blend_inspect, "inspect_blend", lambda path: stats)
    monkeypatch.setattr(
        blender_render,
        "render_blend",
        lambda *a, **k: blender_render.RenderOutcome(
            False, workdir / "harness_preview.png", "", 0.0, "test: no render"
        ),
    )
    captured = {}

    def fake_score(*args, **kwargs):
        captured.update(kwargs)
        from lm_optimizer.services.sandbox_lab import AttemptEvaluation

        return AttemptEvaluation(score=1.0, failing=[], critical=[])

    monkeypatch.setattr(sandbox_runner, "evaluate_attempt", fake_score)
    runner.run(lambda feedback: _script())
    return captured["custom_results"]


def test_city_scene_stats_produce_passing_custom_checks(monkeypatch, tmp_path):
    custom = _run(
        monkeypatch,
        tmp_path,
        SimpleNamespace(
            cameras=1, lights=2, meshes=80, vertices=1200,
            tall_objects=4, height_max=21, size=[50, 12, 50],
            meshes_in_view=42, mesh_visible_ratio=0.525,
        ),
    )
    assert custom["blend_has_camera"][0] is True
    assert custom["blend_has_light"][0] is True
    assert custom["city_mesh_count"][0] is True
    assert custom["city_height_variety"][0] is True
    assert custom["city_footprint"][0] is True
    assert custom["camera_frames_scene"][0] is True
    assert "42/80" in custom["camera_frames_scene"][1]
    assert "meshes=80" in custom["city_mesh_count"][1]


def test_sparse_scene_stats_produce_failing_custom_checks(monkeypatch, tmp_path):
    custom = _run(
        monkeypatch,
        tmp_path,
        SimpleNamespace(
            cameras=0, lights=0, meshes=12, vertices=30,
            tall_objects=1, height_max=8, size=[10, 3, 10],
            meshes_in_view=0, mesh_visible_ratio=0.0,
        ),
    )
    assert custom["blend_has_camera"][0] is False
    assert custom["blend_has_light"][0] is False
    assert custom["city_mesh_count"][0] is False
    assert custom["city_height_variety"][0] is False
    assert custom["city_footprint"][0] is False
    assert custom["camera_frames_scene"][0] is False
