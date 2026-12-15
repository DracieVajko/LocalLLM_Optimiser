"""Ollama defaults path resolution: a model id is a name, never a path."""

from pathlib import Path

import pytest

from lm_optimizer.services.ollama_defaults import (
    DefaultsError,
    resolve_ollama_defaults_path,
)


@pytest.mark.parametrize(
    "model_id",
    [
        "..\\..\\evil",
        "a/../../evil",
        "..",
        "a\\..\\b",
        "",
        "../../../Users/someone/.ssh/id_rsa",
    ],
)
def test_model_id_cannot_escape_the_defaults_directory(model_id: str, tmp_path: Path):
    with pytest.raises(DefaultsError):
        resolve_ollama_defaults_path(model_id, home=tmp_path)


@pytest.mark.parametrize("model_id", ["llama3:8b", "library/llama3", "qwen-2.5-coder"])
def test_normal_model_ids_stay_inside(model_id: str, tmp_path: Path):
    path = resolve_ollama_defaults_path(model_id, home=tmp_path)
    assert path.is_relative_to(tmp_path / "optimizer-defaults")
