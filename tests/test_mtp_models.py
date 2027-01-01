"""Pure service for the mtp-models listing (Task 1)."""
import json
import sqlite3

from lm_optimizer.services import mtp_models
from lm_optimizer.services.host import lms_cli


def _write_cache(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"json": {"map": entries}}), encoding="utf-8"
    )


def test_falls_back_to_backup_cache(monkeypatch, tmp_path):
    backup = tmp_path / ".local-tools" / "cache-backup-20261127"
    _write_cache(
        backup / "gguf-metadata-cache.json",
        [["C:/m/qwen.gguf", {"metadata": {"supportsMtp": True}}]],
    )
    monkeypatch.setattr(mtp_models, "_home", lambda: tmp_path)
    monkeypatch.setattr(mtp_models, "ROOT", tmp_path)
    assert mtp_models.load_mtp_support() == {"C:/m/qwen.gguf": True}


def test_unknown_without_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(mtp_models, "_home", lambda: tmp_path)
    monkeypatch.setattr(mtp_models, "ROOT", tmp_path)
    assert mtp_models.load_mtp_support() == {}


def test_lms_failure_is_graceful(monkeypatch):
    monkeypatch.setattr(lms_cli, "run_lms", lambda *a, **k: (1, "lms failed"))
    assert mtp_models.list_lms_models() == []


def test_invalid_report_has_no_recommendation():
    rows = mtp_models.build_rows(
        [{"modelKey": "m", "path": "p", "sizeBytes": 1}],
        {"p": True},
        {"m": {"comparison_valid": False, "speedup": None}},
    )
    assert rows[0]["recommendation"] == "not tested"


def test_resolve_config_writes_json(monkeypatch, tmp_path):
    db = tmp_path / "data" / "optimizer.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE runs (id TEXT, model_id TEXT)")
    conn.execute("CREATE TABLE configurations (id TEXT, run_id TEXT, config_json TEXT)")
    conn.execute("INSERT INTO runs VALUES ('r1','m')")
    conn.execute(
        "INSERT INTO configurations VALUES ('c1','r1',?)",
        (json.dumps({"context_length": 4096, "gpu_ratio": 0.8, "generation": {"x": 1}}),),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(mtp_models, "DB_PATH", db)
    monkeypatch.setattr(mtp_models, "OUT_DIR", tmp_path / "data" / "mtp-configs")
    p = mtp_models.resolve_config("m")
    assert p is not None
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["gpu_ratio"] == 0.8
    assert "generation" not in data


def test_a_page_does_not_start_a_closed_lm_studio(monkeypatch):
    calls = []
    monkeypatch.setattr(lms_cli, "run_lms", lambda *a, **k: calls.append(a) or (0, "[]"))
    monkeypatch.setattr(mtp_models, "lm_studio_running", lambda: False)
    assert mtp_models.list_lms_models(may_start=False) == []
    assert calls == []
    monkeypatch.setattr(mtp_models, "lm_studio_running", lambda: True)
    mtp_models.list_lms_models(may_start=False)
    assert calls == [("ls", "--json")]
