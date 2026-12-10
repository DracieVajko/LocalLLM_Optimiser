"""Blender custom checks: real .blend stats drive camera/light/city verdicts."""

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


def _run(monkeypatch, tmp_path, stats):
    task = SandboxTask(
        id="blender_city",
        kind=SandboxTaskKind.BLENDER,
        title="city",
        prompt="p",
        checks=[SandboxCheck(n, "custom", None, weight=1.0) for n in _NAMES],
        max_repair_attempts=0,
        timeout_s=20,
        artifacts=("scene.blend",),
    )
    workdir = tmp_path / "wd"
    runner = sandbox_runner.SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir),
        workdir=workdir,
    )
    monkeypatch.setattr(blend_inspect, "inspect_blend", lambda path: stats)
    monkeypatch.setattr(
        blender_render,
        "render_blend",
        lambda *a, **k: blender_render.RenderOutcome(
            False, workdir / "harness_preview.png", "", 0.0, "test: no render"
        ),
    )
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "scene.blend").write_bytes(b"BLENDER" + b"0" * 200000)
    execution = sandbox_runner.ExecutionResult(
        ok=True, exit_code=0, stdout="", stderr="", duration_s=0.0
    )
    # Validation is harness-side: it inspects the saved .blend, not model code.
    return runner._blender_validation(execution)


def test_city_scene_stats_produce_passing_custom_checks(monkeypatch, tmp_path):
    custom = _run(
        monkeypatch,
        tmp_path,
        SimpleNamespace(
            cameras=1, lights=2, meshes=80, vertices=1200,
            tall_objects=4, height_max=21, size=[50, 12, 50],
            meshes_in_view=42, mesh_visible_ratio=0.525, camera_active=True,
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


def test_an_absurdly_large_city_fails_the_footprint(monkeypatch, tmp_path):
    """48 x 48 m is the map; a city sprawled over kilometres is not it."""
    custom = _run(
        monkeypatch,
        tmp_path,
        SimpleNamespace(
            cameras=1, lights=2, meshes=80, vertices=1200,
            tall_objects=4, height_max=21, size=[1936.0, 192.0, 29.25],
            meshes_in_view=42, mesh_visible_ratio=0.525, camera_active=True,
        ),
    )
    assert custom["city_footprint"][0] is False


def test_sparse_scene_stats_produce_failing_custom_checks(monkeypatch, tmp_path):
    custom = _run(
        monkeypatch,
        tmp_path,
        SimpleNamespace(
            cameras=0, lights=0, meshes=12, vertices=30,
            tall_objects=1, height_max=8, size=[10, 3, 10],
            meshes_in_view=0, mesh_visible_ratio=0.0, camera_active=False,
        ),
    )
    assert custom["blend_has_camera"][0] is False
    assert custom["blend_has_light"][0] is False
    assert custom["city_mesh_count"][0] is False
    assert custom["city_height_variety"][0] is False
    assert custom["city_footprint"][0] is False
    assert custom["camera_frames_scene"][0] is False


def test_a_camera_object_that_is_not_the_scene_camera_fails(monkeypatch, tmp_path):
    """The render uses scene.camera; an unassigned camera renders nothing."""
    custom = _run(
        monkeypatch,
        tmp_path,
        SimpleNamespace(
            cameras=1, lights=1, meshes=80, vertices=1200,
            tall_objects=4, height_max=21, size=[50, 12, 50],
            meshes_in_view=0, mesh_visible_ratio=0.0, camera_active=False,
        ),
    )
    assert custom["blend_has_camera"][0] is False
    assert "scene.camera set=False" in custom["blend_has_camera"][1]
