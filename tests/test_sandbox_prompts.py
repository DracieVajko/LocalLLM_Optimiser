"""Regression: Minecraft uses the real texture atlas; Deep research asks for Markdown."""

from __future__ import annotations

from lm_optimizer.services import sandbox_lab as lab


def test_minecraft_prompt_embeds_real_atlas():
    assert len(lab.MINECRAFT_ATLAS_BASE64) > 1000
    assert lab.MINECRAFT_ATLAS_BASE64.startswith("iVBORw0KGgo")
    assert "ATLAS_URI" in lab.MINECRAFT_BASE_PROMPT
    assert "NearestFilter" in lab.MINECRAFT_BASE_PROMPT
    assert "flat colored cubes" in lab.MINECRAFT_BASE_PROMPT


def test_minecraft_prompt_requirements():
    p = lab.MINECRAFT_BASE_PROMPT
    for token in ("waterfall", "tree", "cabin", "lookAt", "camera"):
        assert token in p, token
    # Animated sky / day-night is explicitly no longer required.
    assert "No animated sky" in p


def test_minecraft_checks_require_texture_and_content():
    names = {c.name for c in lab.MINECRAFT_WORLD_TASK.checks}
    assert {"uses_texture_atlas", "has_waterfall", "has_trees", "has_house",
            "camera_aimed_at_island", "renders_content"} <= names


def test_deep_research_asks_for_markdown():
    p = lab.DEEP_RESEARCH_TASK.prompt
    assert "Markdown" in p
    assert "#" in p and "bullet" in p.lower()
    names = {c.name for c in lab.DEEP_RESEARCH_TASK.checks}
    assert {"has_markdown_headings", "has_bullet_lists", "has_subquestions"} <= names
