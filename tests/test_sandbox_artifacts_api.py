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


def test_success_with_only_a_sidecar_is_downgraded(tmp_path: Path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    (workdir / "model_output.txt").write_text("raw reply", encoding="utf-8")
    row = {
        "workdir": str(workdir),
        "artifacts": ["index.html", "model_output.txt"],
        "status": "measured",
        "final_success": True,
    }

    out = _filter_existing_artifacts(row)

    assert out["artifacts"] == ["model_output.txt"]
    assert out["artifacts_missing"] == ["index.html"]
    assert out["final_success"] is False
    assert out["output_viewable"] is False
    assert out["status"] == "failed"
    assert out["verdict_note"] == "no viewable artifact"


def test_success_with_empty_primary_artifact_is_downgraded(tmp_path: Path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    (workdir / "index.html").write_text("", encoding="utf-8")
    row = {
        "workdir": str(workdir),
        "artifacts": ["index.html"],
        "status": "measured",
        "final_success": True,
    }

    out = _filter_existing_artifacts(row)

    assert out["artifacts_empty"] == ["index.html"]
    assert out["final_success"] is False
    assert out["status"] == "failed"


def test_success_with_a_viewable_artifact_is_kept(tmp_path: Path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    (workdir / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    row = {
        "workdir": str(workdir),
        "artifacts": ["index.html", "model_output.txt"],
        "status": "measured",
        "final_success": True,
    }

    out = _filter_existing_artifacts(row)

    assert out["final_success"] is True
    assert out["status"] == "measured"
    assert "output_viewable" not in out
