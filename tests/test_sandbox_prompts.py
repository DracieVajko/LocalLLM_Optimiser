"""Regression: Minecraft uses the real texture atlas; Deep research asks for Markdown."""

from __future__ import annotations

from lm_optimizer.services import sandbox_lab as lab


def test_minecraft_prompt_uses_atlas_placeholder_not_the_blob():
    assert len(lab.MINECRAFT_ATLAS_BASE64) > 1000
    assert lab.MINECRAFT_ATLAS_BASE64.startswith("iVBORw0KGgo")
    assert "ATLAS_URI" in lab.MINECRAFT_BASE_PROMPT
    assert "NearestFilter" in lab.MINECRAFT_BASE_PROMPT
    assert "flat colours" in lab.MINECRAFT_BASE_PROMPT
    # The model must never be asked to reproduce the 5 KB base64 blob.
    assert lab.MINECRAFT_ATLAS_BASE64 not in lab.MINECRAFT_BASE_PROMPT
    assert lab.MINECRAFT_ATLAS_PLACEHOLDER in lab.MINECRAFT_BASE_PROMPT


def test_minecraft_atlas_is_injected_after_generation():
    raw = 'const ATLAS_URI = "' + lab.MINECRAFT_ATLAS_PLACEHOLDER + '";'
    out = lab.inject_minecraft_atlas(raw)
    assert lab.MINECRAFT_ATLAS_PLACEHOLDER not in out
    assert out.startswith('const ATLAS_URI = "data:image/png;base64,')
    assert lab.MINECRAFT_ATLAS_BASE64 in out
    # Idempotent / safe when no placeholder is present.
    assert lab.inject_minecraft_atlas("<html></html>") == "<html></html>"


def test_postprocess_only_touches_minecraft():
    raw = 'const ATLAS_URI = "' + lab.MINECRAFT_ATLAS_PLACEHOLDER + '";'
    assert lab.postprocess_sandbox_output("minecraft_world", raw) != raw
    assert lab.postprocess_sandbox_output("email_write", raw) == raw


def test_minecraft_output_budget_fits_a_full_scene():
    assert lab.MINECRAFT_WORLD_TASK.max_output_tokens >= 4096
    assert lab.MINECRAFT_WORLD_TASK.timeout_s >= 600.0


def test_minecraft_repair_feedback_carries_the_atlas_hint():
    feedback = lab.build_repair_feedback(
        lab.MINECRAFT_WORLD_TASK,
        1,
        failing_checks=list(lab.MINECRAFT_WORLD_TASK.checks[:2]),
    )
    assert lab.MINECRAFT_ATLAS_PLACEHOLDER in feedback
    assert "never paste base64" in feedback
    # The repair loop must not hand the model a finished world to copy: that
    # turns a creative benchmark into a paste task.
    assert "Complete working template" not in feedback
    assert "<!DOCTYPE html>" not in feedback


def test_repair_feedback_carries_browser_console_evidence():
    check = lab.SandboxCheck(
        "renders_content",
        "custom",
        "canvas",
        hint="The canvas was flat.",
        detail="1280x900 flat | console: ReferenceError: scene is not defined",
    )
    feedback = lab.build_repair_feedback(
        lab.MINECRAFT_WORLD_TASK, 1, failing_checks=[check]
    )
    assert "Browser console error" in feedback
    assert "ReferenceError: scene is not defined" in feedback


def test_continuation_refusal_is_rejected():
    from lm_optimizer.services.sandbox_runner import _is_continuation_refusal

    assert _is_continuation_refusal(
        "I cannot continue the previous response because there is no prior "
        "conversation history."
    )
    assert not _is_continuation_refusal("<html><body>ok</body></html>")


def test_minecraft_prompt_is_a_creative_brief_not_a_checklist():
    p = lab.MINECRAFT_BASE_PROMPT
    # The model gets a goal and the runtime contract, not a build spec.
    assert "Be creative" in p
    assert "cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js" in p
    for token in ("orbit", "place blocks", "destroy blocks"):
        assert token in p, token
    # No prescribed objects, counts or scene layout.
    for forbidden in ("At least 2 trees", "must contain", "waterfall", "cabin"):
        assert forbidden not in p, forbidden
    # Short enough to leave the output budget to the model.
    assert len(p) < 2000


def test_minecraft_iteration_prompt_carries_the_world_without_the_blob():
    html = (
        '<html><body><script>const ATLAS_URI = "'
        + lab.MINECRAFT_ATLAS_PLACEHOLDER
        + '";</script></body></html>'
    )
    stored = lab.inject_minecraft_atlas(html)
    assert lab.MINECRAFT_ATLAS_BASE64 in stored

    prompt = lab.build_minecraft_iteration_prompt(
        stored, "Add an animal that eats grass."
    )
    assert "Add an animal that eats grass." in prompt
    assert "<html>" in prompt
    # The next model must get the placeholder back, never the 5 KB blob.
    assert lab.MINECRAFT_ATLAS_BASE64 not in prompt
    assert lab.MINECRAFT_ATLAS_PLACEHOLDER in prompt
    assert "Return the COMPLETE updated index.html" in prompt


def test_minecraft_iterations_have_their_own_task_and_budget():
    task = lab.MINECRAFT_ITERATE_TASK
    assert task.id == "minecraft_iterate"
    assert task.id not in lab.SANDBOX_TASKS  # not part of "run everything"
    assert task.max_output_tokens > lab.MINECRAFT_WORLD_TASK.max_output_tokens
    assert task.prompt == ""
    # An iteration is still scored as the same world.
    assert [c.name for c in task.checks] == [
        c.name for c in lab.MINECRAFT_WORLD_TASK.checks
    ]
    raw = 'const ATLAS_URI = "' + lab.MINECRAFT_ATLAS_PLACEHOLDER + '";'
    assert lab.postprocess_sandbox_output("minecraft_iterate", raw) != raw


def test_minecraft_score_groups_follow_the_visual_first_profile():
    task = lab.MINECRAFT_WORLD_TASK
    assert task.score_weights == {"visual": 0.5, "functional": 0.3, "technical": 0.2}
    groups = {check.group for check in task.checks}
    assert groups == {"visual", "functional", "technical"}
    # A vision judge is a visual question about the render, not a code check.
    vision = next(c for c in task.checks if c.name == "vision_verify")
    assert vision.group == "visual"
    assert "polished" in str(vision.value)


def test_grouped_score_rewards_a_finished_world_over_a_broken_checklist():
    from lm_optimizer.services.sandbox_lab import SandboxCheck, SandboxTask

    checks = [
        SandboxCheck("looks", "custom", None, weight=1.0, group="visual"),
        SandboxCheck("works", "custom", None, weight=1.0, group="functional"),
        SandboxCheck("runs", "custom", None, weight=1.0, group="technical"),
    ]
    task = SandboxTask(
        id="grouped",
        kind=lab.SandboxTaskKind.WEB,
        title="grouped",
        prompt="x",
        checks=checks,
        score_weights={"visual": 0.5, "functional": 0.3, "technical": 0.2},
    )
    result = lab.evaluate_attempt(
        task,
        {},
        custom_results={
            "looks": (True, "ok"),
            "works": (False, "no"),
            "runs": (True, "ok"),
        },
    )
    # 0.5*1 + 0.3*0 + 0.2*1; the flat ratio would have been 0.67.
    assert round(result.score, 4) == 0.7
    assert result.groups == {"visual": 1.0, "functional": 0.0, "technical": 1.0}
    # A group that could not run is dropped and the remaining weights renormalise.
    partial = lab.evaluate_attempt(
        task,
        {},
        custom_results={
            "looks": (True, "ok"),
            "works": (None, "skip"),
            "runs": (True, "ok"),
        },
    )
    assert round(partial.score, 4) == 1.0
    assert "functional" not in partial.groups


def test_minecraft_checks_require_texture_and_content():
    names = {c.name for c in lab.MINECRAFT_WORLD_TASK.checks}
    assert {"uses_texture_atlas", "applies_face_uvs", "has_trees",
            "can_place_blocks", "can_destroy_blocks", "camera_aimed_at_island",
            "renders_content"} <= names
    # Dropped from the spec on purpose: they asked for a simple builder.
    assert not {"has_water", "has_waterfall", "has_house", "has_block_palette",
                "has_freecam"} & names
    # Textures matter for the score, but a missing atlas is not a hard gate.
    atlas = next(c for c in lab.MINECRAFT_WORLD_TASK.checks
                 if c.name == "uses_texture_atlas")
    assert atlas.critical is False
    uvs = next(c for c in lab.MINECRAFT_WORLD_TASK.checks
               if c.name == "applies_face_uvs")
    assert uvs.critical is False


def test_minecraft_uv_check_distinguishes_loading_from_mapping():
    """Nemotron loaded the atlas but never mapped it - that must not pass."""
    import re

    from lm_optimizer.services.sandbox_lab import MINECRAFT_WORLD_TASK

    uv = next(c for c in MINECRAFT_WORLD_TASK.checks if c.name == "applies_face_uvs")

    loaded_only = (
        "const ATLAS_URI = 'x';\n"
        "const tex = new THREE.TextureLoader().load(ATLAS_URI);\n"
        "const material = new THREE.MeshLambertMaterial({ map: tex });\n"
        "const uv = getAtlasUVs(tile); // computed but never applied\n"
    )
    assert not re.search(uv.value, loaded_only, re.IGNORECASE | re.DOTALL)

    mapped = (
        "const uvs = [];\n"
        "uvs.push(u0, v0, u1, v0);\n"
        "geo.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));\n"
    )
    assert re.search(uv.value, mapped, re.IGNORECASE | re.DOTALL)


def test_deep_research_asks_for_markdown():
    p = lab.DEEP_RESEARCH_TASK.prompt
    assert "Markdown" in p
    assert "#" in p and "bullet" in p.lower()
    names = {c.name for c in lab.DEEP_RESEARCH_TASK.checks}
    assert {"has_markdown_headings", "has_bullet_lists", "has_subquestions"} <= names


def test_minecraft_camera_orbit_accepts_a_hand_written_orbit():
    """Qwen4's real orbit (yaw/pitch in the handler, position elsewhere) counts."""
    from lm_optimizer.services.sandbox_lab import MINECRAFT_WORLD_TASK

    html = (
        "<!DOCTYPE html><html><body><canvas></canvas>\n"
        "<script>\n"
        "let orbitYaw = 0.5, orbitPitch = 0.5, orbitDistance = 35;\n"
        "const orbitTarget = new THREE.Vector3(0, 5, 0);\n"
        "function updateCamera(){\n"
        "  const x = orbitDistance * Math.sin(orbitYaw) * Math.cos(orbitPitch);\n"
        "  camera.position.set(orbitTarget.x + x, orbitTarget.y, orbitTarget.z);\n"
        "  camera.lookAt(orbitTarget);\n"
        "}\n"
        "function onMouseMove(e){ orbitYaw -= e.movementX * 0.005; orbitPitch += e.movementY * 0.005; }\n"
        "renderer.domElement.addEventListener('mousemove', onMouseMove);\n"
        "renderer.domElement.addEventListener('wheel', onWheel, {passive: false});\n"
        "</script></body></html>"
    )
    orbit = next(c for c in MINECRAFT_WORLD_TASK.checks if c.name == "camera_orbit")
    import re

    assert re.search(orbit.value, html, re.IGNORECASE | re.DOTALL)
    # A static camera with no input handling still fails.
    assert not re.search(orbit.value, "<html>camera.lookAt(0,0,0)</html>", re.IGNORECASE | re.DOTALL)


def test_sandbox_iterate_command_is_registered():
    from lm_optimizer.cli import lab as lab_cli

    names = {entry.name for entry in lab_cli.app.registered_commands}
    assert "sandbox-iterate" in names
    assert "sandbox" in names
