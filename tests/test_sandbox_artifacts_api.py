"""Sandbox history must not advertise files that retention deleted."""

from pathlib import Path

from lm_optimizer.api.routes import _filter_existing_artifacts


def test_filters_missing_artifacts_and_keeps_existing(tmp_path: Path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    (workdir / "index.html").write_text("<html></html>", encoding="utf-8")
    row = {
        "workdir": str(workdir),
        "artifacts": ["index.html", "model_output.txt"],
    }

    out = _filter_existing_artifacts(row)

    assert out["artifacts"] == ["index.html"]
    assert out["artifacts_missing"] == ["model_output.txt"]
    # The caller's row is not mutated.
    assert row["artifacts"] == ["index.html", "model_output.txt"]


def test_keeps_row_unchanged_when_every_artifact_exists(tmp_path: Path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    (workdir / "index.html").write_text("<html></html>", encoding="utf-8")
    row = {"workdir": str(workdir), "artifacts": ["index.html"]}

    out = _filter_existing_artifacts(row)

    assert out is row
    assert "artifacts_missing" not in out


def test_missing_workdir_hides_all_artifacts(tmp_path: Path):
    row = {"workdir": str(tmp_path / "gone"), "artifacts": ["index.html"]}

    out = _filter_existing_artifacts(row)

    assert out["artifacts"] == []
    assert out["artifacts_missing"] == ["index.html"]


def test_row_without_artifacts_is_unchanged():
    row = {"workdir": "", "artifacts": []}
    assert _filter_existing_artifacts(row) is row
