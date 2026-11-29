"""Needle prompts must contain the key for every position (probe bug)."""
from lm_optimizer.services.context_explorer import (
    NEEDLE_KEY,
    build_filler,
    build_needles,
)


def test_every_needle_has_prompt_with_key():
    filler = build_filler(2000, kind="mixed", seed=42)
    needles = build_needles(filler)
    assert len(needles) == 5
    assert all(NEEDLE_KEY in needle.prompt for needle in needles)


def test_middle_needle_prompt_is_not_empty():
    filler = build_filler(2000, kind="mixed", seed=42)
    needles = build_needles(filler)
    assert needles[len(needles) // 2].prompt
