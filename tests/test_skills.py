"""Tests for the bundled CAD / 3D modeling skills library."""

from __future__ import annotations

from pathlib import Path

from lm_optimizer.services.skills import (
    catalog,
    get_skill,
    list_skills,
    read_skill,
    search_skills,
    skill_index_text,
)


def test_bundled_skills_are_discovered_with_provenance():
    skills = list_skills()
    ids = {skill.id for skill in skills}
    assert len(skills) >= 40
    assert "original/blender-studio" in ids
    assert "blender/blender-core" in ids
    assert "blender-agent/blender-staged-scene-construction" in ids
    assert "cad/cad" in ids
    assert "cad/engineering-drawing" in ids
    assert "modeling/blender-python-integration" in ids
    assert "render/render" in ids
    assert "simulation/robot-simulation" in ids

    core = get_skill("blender/blender-core")
    assert core is not None
    assert core.license == "MIT"
    assert core.source == "EL4CTEO/blender-skills"
    assert "EL4CTEO" in core.upstream

    cad = get_skill("cad/cad")
    assert cad is not None
    assert cad.license == "MIT"
    assert "text-to-cad" in cad.source

    data = catalog()
    assert data["count"] == len(skills)
    assert data["by_category"]["blender"] == 28
    assert data["by_category"]["cad"] == 5


def test_skill_lookup_search_and_read():
    assert get_skill("blender-core") is not None  # suffix match
    assert get_skill("does/not/exist") is None

    hits = search_skills("hardsurface bevel")
    assert hits
    assert any("hardsurface" in skill.id or "hard-surface" in skill.id for skill in hits)

    text = read_skill("blender/blender-core", max_chars=500)
    assert "blender-core" in text or "Blender" in text
    assert "chars truncated" in text
    assert "Bundled files in blender/blender-core" in text

    missing = read_skill("nope/nope")
    assert missing.startswith("Unknown skill")

    index = skill_index_text()
    assert "cad/cad:" in index
    assert "blender/blender-core:" in index


def test_skill_files_exist_for_every_entry():
    for skill in list_skills():
        assert Path(skill.path).is_file()
        assert skill.description, f"{skill.id} has no description"
        assert skill.category
