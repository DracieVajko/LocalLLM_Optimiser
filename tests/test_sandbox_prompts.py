"""Regression: Minecraft uses the real texture atlas; Deep research asks for Markdown."""

from __future__ import annotations

from lm_optimizer.services import sandbox_lab as lab


def test_minecraft_prompt_uses_atlas_placeholder_not_the_blob():
    assert len(lab.MINECRAFT_ATLAS_BASE64) > 1000
    assert lab.MINECRAFT_ATLAS_BASE64.startswith("iVBORw0KGgo")
    assert "ATLAS_URI" in lab.MINECRAFT_BASE_PROMPT
    assert "NearestFilter" in lab.MINECRAFT_BASE_PROMPT
    assert "flat colored cubes" in lab.MINECRAFT_BASE_PROMPT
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
    assert "Complete working template" in feedback
    assert "cdn.jsdelivr.net/npm/three@0.160.0" in feedback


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


def test_minecraft_prompt_requirements():
    p = lab.MINECRAFT_BASE_PROMPT
    for token in ("tree", "lookAt", "camera", "orbit", "DESTROY", "PLACE"):
        assert token in p, token
    assert "cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js" in p
    # Animated sky / day-night is explicitly no longer required.
    assert "No animated sky" in p


def test_minecraft_checks_require_texture_and_content():
    names = {c.name for c in lab.MINECRAFT_WORLD_TASK.checks}
    assert {"uses_texture_atlas", "has_trees", "can_place_blocks",
            "can_destroy_blocks", "camera_aimed_at_island", "renders_content"} <= names
    # Dropped from the spec on purpose: they asked for a simple builder.
    assert not {"has_water", "has_waterfall", "has_house", "has_block_palette",
                "has_freecam"} & names
    # Textures matter for the score, but a missing atlas is not a hard gate.
    atlas = next(c for c in lab.MINECRAFT_WORLD_TASK.checks
                 if c.name == "uses_texture_atlas")
    assert atlas.critical is False


def test_deep_research_asks_for_markdown():
    p = lab.DEEP_RESEARCH_TASK.prompt
    assert "Markdown" in p
    assert "#" in p and "bullet" in p.lower()
    names = {c.name for c in lab.DEEP_RESEARCH_TASK.checks}
    assert {"has_markdown_headings", "has_bullet_lists", "has_subquestions"} <= names
