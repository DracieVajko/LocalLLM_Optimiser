"""Structured ladder evidence API tests.

All fixtures live under ``tmp_path``: the tests never read or write the live
``results/`` tree. The endpoint's source directory is redirected there via the
module-level path constant, and DB access is stubbed at the repository seam.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api import routes
from lm_optimizer.api.main import app

MODEL = "publisher/Qwythos"


@pytest.fixture
def client():
    return TestClient(app)


def _results_dir(tmp_path, monkeypatch):
    """Point the ladder endpoint at an isolated, empty results tree."""
    directory = tmp_path / "results"
    directory.mkdir()
    # raising=False keeps the RED phase about the missing endpoint (404),
    # not about the not-yet-added source-path seam.
    monkeypatch.setattr(routes, "_LADDER_RESULTS_DIR", directory, raising=False)
    # No DB evidence unless a test explicitly supplies it.
    monkeypatch.setattr(routes.run_repo, "get_by_model", lambda model_id, limit=20: [])
    monkeypatch.setattr(routes.config_repo, "get", lambda config_id: None)
    return directory


def _write_markdown(directory, *, chosen_ctx=131072, peak=46.0, chosen=12.3, loss=73.3,
                    model=MODEL):
    (directory / "ladder_contexts.md").write_text(
        "| model | chosen_ctx | peak_tok_s | chosen_tok_s | loss_pct |\n"
        "| --- | ---: | ---: | ---: | ---: |\n"
        f"| {model} | {chosen_ctx} | {peak} | {chosen} | {loss} |\n",
        encoding="utf-8",
    )


def _write_picks(directory, *, chosen_ctx=65536, loss=56.5, model=MODEL):
    (directory / "ladder_picks.json").write_text(
        json.dumps(
            {
                "models": [
                    {
                        "model": model,
                        "chosen_ctx": chosen_ctx,
                        "peak_tok_s": 46.0,
                        "chosen_tok_s": 20.0,
                        "loss_pct": loss,
                    }
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def _write_explorer(directory, points, *, model=MODEL):
    """Write a context-explorer report in the CLI's as_dict() shape."""
    payload = {
        "points": [
            {
                "ctx": ctx,
                "verdict": verdict,
                "median_tok_s": tok_s,
                "fill_ratio": 0.0,
                "error": "",
                "retrieval_passed": retrieval,
            }
            for ctx, tok_s, verdict, retrieval in points
        ],
        "notes": [],
    }
    name = model.replace("/", "_").replace(":", "_")
    (directory / f"context-explorer-{name}.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )


class _FakeQuality:
    overall = 0.98


class _FakeConfig:
    quality_score = _FakeQuality()

    def get_avg_generation_tok_s(self):
        return 8.25


class _FakeRun:
    def __init__(self, *, run_id, best_config_id, search_space=None):
        self.id = run_id
        self.best_config_id = best_config_id
        self.search_space = search_space or {}


def test_ladder_prefers_markdown_chosen_context(client, monkeypatch, tmp_path):
    # ladder_contexts.md is newest and wins over the historical ladder_picks.json.
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, chosen_ctx=131072)
    _write_picks(directory, chosen_ctx=65536)

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    models = r.json()["models"]
    assert models
    assert models[0]["model"] == MODEL
    assert models[0]["chosen_ctx"] == 131072
    assert models[0]["source"] == "ladder_contexts.md"


def test_ladder_recall_failure_caps_context(client, monkeypatch, tmp_path):
    # Rungs reach 131072 but recall FAILs at 65536: the cap is the largest
    # rung strictly below the failing one (32768), as with Qwythos.
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, chosen_ctx=131072)
    _write_explorer(
        directory,
        [
            (8192, 41.0, "PASS", None),
            (32768, 24.0, "PASS", None),
            (65536, 18.0, "PASS", False),
            (131072, 10.0, "PASS", None),
        ],
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["chosen_ctx"] == 32768
    assert model["recall"] == {"status": "fail", "rung": 65536}
    assert model["chosen_tok_s"] == 24.0


def test_ladder_recall_failure_can_only_lower_the_chosen_context(
    client, monkeypatch, tmp_path
):
    # Real qwen3.8-9b-distill evidence: Markdown chose 7168 and retrieval FAILed
    # at 131072 while a 118272 rung existed. The FAIL cap must never raise the
    # chosen context above what the speed rule chose.
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, chosen_ctx=7168)
    _write_explorer(
        directory,
        [
            (4096, 30.0, "PASS", None),
            (7168, 25.0, "PASS", None),
            (118272, 8.0, "PASS", None),
            (131072, 7.0, "PASS", False),
        ],
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["recall"] == {"status": "fail", "rung": 131072}
    assert model["chosen_ctx"] == 7168
    assert model["chosen_tok_s"] == 25.0


def test_ladder_untested_recall_is_warning_not_cap(client, monkeypatch, tmp_path):
    # No retrieval evidence at any rung: do not cap, flag it as untested.
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, chosen_ctx=131072)
    _write_explorer(
        directory,
        [(8192, 41.0, "PASS", None), (131072, 10.0, "PASS", None)],
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["recall"] == {"status": "untested", "rung": None}
    assert model["chosen_ctx"] == 131072


def test_ladder_explicit_recall_pass_caps_context(client, monkeypatch, tmp_path):
    # An explicit PASS creates a cap at the largest rung with passing recall.
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, chosen_ctx=131072)
    _write_explorer(
        directory,
        [
            (32768, 24.0, "PASS", True),
            (65536, 18.0, "PASS", True),
            (131072, 10.0, "PASS", None),
        ],
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["recall"] == {"status": "pass", "rung": 65536}
    assert model["chosen_ctx"] == 65536


def test_ladder_shape_is_stable_for_the_ui(client, monkeypatch, tmp_path):
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory)
    _write_explorer(directory, [(32768, 24.0, "PASS", None), (131072, 10.0, "PASS", None)])

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert set(model) == {
        "model", "chosen_ctx", "peak_tok_s", "chosen_tok_s", "loss_pct", "source",
        "rungs", "recall", "stable", "raw_fastest",
    }
    assert model["peak_tok_s"] == 46.0
    assert model["chosen_tok_s"] == 10.0
    assert model["loss_pct"] == 73.3
    assert model["rungs"] == [
        {"ctx": 32768, "tok_s": 24.0, "status": "PASS"},
        {"ctx": 131072, "tok_s": 10.0, "status": "PASS"},
    ]
    assert model["stable"] == {"tok_s": None, "quality": None, "run_id": None}
    assert model["raw_fastest"] == {"tok_s": None, "note": ""}


def test_ladder_stable_and_raw_fastest_come_from_newest_db_winner(
    client, monkeypatch, tmp_path
):
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory)
    runs = [
        _FakeRun(run_id="older-no-winner", best_config_id=None),
        _FakeRun(
            run_id="run-123",
            best_config_id="cfg-1",
            search_space={"speed_floor": {"fastest_tok_s": 46.0}},
        ),
    ]
    monkeypatch.setattr(routes.run_repo, "get_by_model", lambda model_id, limit=20: runs)
    monkeypatch.setattr(routes.config_repo, "get", lambda config_id: _FakeConfig())

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["stable"] == {"tok_s": 8.25, "quality": 0.98, "run_id": "run-123"}
    assert model["raw_fastest"] == {"tok_s": 46.0, "note": "quality N/A"}


def test_ladder_falls_back_to_picks_when_markdown_has_no_row(client, monkeypatch, tmp_path):
    directory = _results_dir(tmp_path, monkeypatch)
    (directory / "ladder_contexts.md").write_text("| model | chosen_ctx |\n| --- | ---: |\n", encoding="utf-8")
    _write_picks(directory, chosen_ctx=65536)

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["chosen_ctx"] == 65536
    assert model["source"] == "ladder_picks.json"


def test_ladder_markdown_reads_the_real_loss_vs_peak_header(client, monkeypatch, tmp_path):
    # The real ladder_contexts.md header is "Loss vs peak", normalised to
    # "lossvspeak"; without the alias every real row reported a null loss.
    directory = _results_dir(tmp_path, monkeypatch)
    (directory / "ladder_contexts.md").write_text(
        "| model | chosen_ctx | peak_tok_s | chosen_tok_s | Loss vs peak |\n"
        "| --- | ---: | ---: | ---: | ---: |\n"
        f"| {MODEL} | 131072 | 46.0 | 12.3 | 73.3 |\n",
        encoding="utf-8",
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    assert r.json()["models"][0]["loss_pct"] == 73.3


def test_ladder_picks_keeps_a_genuine_zero_loss(client, monkeypatch, tmp_path):
    # A 0.0 loss is real evidence; `or` would collapse it to None.
    directory = _results_dir(tmp_path, monkeypatch)
    _write_picks(directory, loss=0.0)

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    assert r.json()["models"][0]["loss_pct"] == 0.0


def test_ladder_uses_newest_markdown_row_for_a_model(client, monkeypatch, tmp_path):
    directory = _results_dir(tmp_path, monkeypatch)
    (directory / "ladder_contexts.md").write_text(
        "| model | chosen_ctx | peak_tok_s | chosen_tok_s | loss_pct |\n"
        "| --- | ---: | ---: | ---: | ---: |\n"
        f"| {MODEL} | 65536 | 46.0 | 20.0 | 56.5 |\n"
        f"| {MODEL} | 131072 | 46.0 | 12.3 | 73.3 |\n",
        encoding="utf-8",
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    assert r.json()["models"][0]["chosen_ctx"] == 131072


def test_ladder_without_any_evidence_returns_empty_models(client, monkeypatch, tmp_path):
    _results_dir(tmp_path, monkeypatch)

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    assert r.json() == {"models": []}


def test_ladder_ignores_malformed_source_files(client, monkeypatch, tmp_path):
    directory = _results_dir(tmp_path, monkeypatch)
    (directory / "ladder_picks.json").write_text("{not json", encoding="utf-8")
    name = MODEL.replace("/", "_").replace(":", "_")
    (directory / f"context-explorer-{name}.json").write_text("[1, 2]", encoding="utf-8")
    _write_markdown(directory)

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["chosen_ctx"] == 131072
    assert model["rungs"] == []
    assert model["recall"] == {"status": "untested", "rung": None}


QWYTHOS = "qwythos-9b-claude-mythos-5-1m"


def _write_log(directory, name, text):
    (directory / name).write_text(text, encoding="utf-8")


def test_ladder_log_rungs_and_retrieval_fail_cap_qwythos(client, monkeypatch, tmp_path):
    """A ctx_<model>.log supplies rungs and caps the Markdown chosen context.

    Regression for the controller smoke test: Markdown said 131072, and with
    no explorer JSON the model came back with rungs=[] and recall=untested.
    """
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, model=QWYTHOS)
    _write_log(
        directory,
        f"ctx_{QWYTHOS}.log",
        "Context ladder: qwythos\n"
        "  4096     PASS            9.5 tok/s\n"
        "  8192     PASS            9.5 tok/s\n"
        "  16384    PASS            9.3 tok/s\n"
        "  32768    PASS            9.5 tok/s\n"
        "  65536    PASS            9.5 tok/s\n"
        "Retrieval: FAIL (key VERDIGEN-8412)\n",
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["model"] == QWYTHOS
    assert model["source"] == "ladder_contexts.md"
    assert model["recall"] == {"status": "fail", "rung": 65536}
    assert model["chosen_ctx"] == 32768
    assert model["chosen_tok_s"] == 9.5
    assert model["rungs"] == [
        {"ctx": 4096, "tok_s": 9.5, "status": "PASS"},
        {"ctx": 8192, "tok_s": 9.5, "status": "PASS"},
        {"ctx": 16384, "tok_s": 9.3, "status": "PASS"},
        {"ctx": 32768, "tok_s": 9.5, "status": "PASS"},
        {"ctx": 65536, "tok_s": 9.5, "status": "PASS"},
    ]


def test_ladder_logs_named_by_picks_cover_qwythos_131072(client, monkeypatch, tmp_path):
    """Real-shaped logs: picks points at one log, a second adds the top rung."""
    directory = _results_dir(tmp_path, monkeypatch)
    _write_markdown(directory, model=QWYTHOS, peak=9.5, chosen=9.5, loss=2.1)
    (directory / "ladder_picks.json").write_text(
        json.dumps(
            [
                {
                    "model": QWYTHOS,
                    "chosen": 65536,
                    "peak": 9.5,
                    "chosen_tps": 9.5,
                    "loss_pct": 0.0,
                    "rows": [
                        {"ctx": ctx, "ok": True, "tok_s": tok}
                        for ctx, tok in (
                            (4096, 9.5), (8192, 9.5), (16384, 9.3),
                            (32768, 9.5), (65536, 9.5),
                        )
                    ],
                    "log": "results\\ctx_morning2_qwythos2.log",
                }
            ],
            indent=2,
        ),
        encoding="utf-8",
    )
    _write_log(
        directory,
        "ctx_morning2_qwythos2.log",
        "  4096     PASS            9.5 tok/s\n"
        "  8192     PASS            9.5 tok/s\n"
        "  16384    PASS            9.3 tok/s\n"
        "  32768    PASS            9.5 tok/s\n"
        "  65536    PASS            9.5 tok/s\n"
        "Retrieval: FAIL (key VERDIGEN-8412)\n",
    )
    _write_log(
        directory,
        "ctx_morning3_qwythos_131072.log",
        "  131072   PASS            9.3 tok/s\n",
    )

    r = client.get("/api/lab/ladder")

    assert r.status_code == 200, r.text
    model = r.json()["models"][0]
    assert model["recall"] == {"status": "fail", "rung": 65536}
    assert model["chosen_ctx"] == 32768
    assert [rung["ctx"] for rung in model["rungs"]] == [
        4096, 8192, 16384, 32768, 65536, 131072
    ]
    assert model["peak_tok_s"] == 9.5
