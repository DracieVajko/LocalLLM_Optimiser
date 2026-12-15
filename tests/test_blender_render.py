"""Deterministic harness render: fixed settings, honest failure without Blender."""

import subprocess
from pathlib import Path

from lm_optimizer.services import blend_inspect, blender_locate, blender_render


def test_missing_blender_is_a_clear_failure(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(blender_locate, "find_blender", lambda: None)
    scene = tmp_path / "scene.blend"
    scene.write_bytes(b"BLENDER")
    out = tmp_path / "preview.png"
    out.write_bytes(b"stale")

    outcome = blender_render.render_blend(scene, out)

    assert outcome.ok is False
    assert outcome.detail == "blender not found"
    # A stale preview must never survive a failed render.
    assert not out.exists()


def test_missing_scene_is_a_clear_failure(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        blender_locate, "find_blender", lambda: "C:/fake/blender.exe"
    )

    outcome = blender_render.render_blend(
        tmp_path / "missing.blend", tmp_path / "preview.png"
    )

    assert outcome.ok is False
    assert outcome.detail == "scene.blend missing"


def test_render_script_uses_fixed_engine_settings():
    script = blender_render.RENDER_SCRIPT
    assert "resolution_x = __WIDTH__" in script
    assert "taa_render_samples = samples" in script
    assert "scene.cycles.seed = 0" in script
    assert blender_render.RENDER_WIDTH == 1280
    assert blender_render.RENDER_HEIGHT == 960
    assert blender_render.RENDER_SAMPLES == 32
    assert blender_render.RENDER_FRAME == 1


def test_render_invocation_disables_blend_autoexec(monkeypatch, tmp_path: Path):
    """A model-generated .blend must never run embedded Python during render."""
    monkeypatch.setattr(
        blender_locate, "find_blender", lambda: "C:/fake/blender.exe"
    )
    scene = tmp_path / "scene.blend"
    scene.write_bytes(b"BLENDER")
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(blender_render.subprocess, "run", fake_run)
    blender_render.render_blend(scene, tmp_path / "preview.png")
    assert "--disable-autoexec" in seen["argv"]


def test_inspect_invocation_disables_blend_autoexec(monkeypatch, tmp_path: Path):
    """Inspecting a model-generated .blend must never run embedded Python."""
    monkeypatch.setattr(
        blend_inspect.shutil, "which", lambda name: "C:/fake/blender.exe"
    )
    blend = tmp_path / "scene.blend"
    blend.write_bytes(b"BLENDER")
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, "BLEND_JSON {}\n", "")

    monkeypatch.setattr(blend_inspect.subprocess, "run", fake_run)
    blend_inspect.inspect_blend(blend)
    assert "--disable-autoexec" in seen["argv"]
