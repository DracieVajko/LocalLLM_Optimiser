"""Static regressions for Web UI wiring that HTTP tests cannot see.

These guard the bugs found on 2026-10-26/27:
- sandbox presets initialised before PRESETS existed (script aborted)
- history bulk actions must be wired to the visible controls
- custom profile must actually send custom_weights + the speed floor
- experiments builder must expose the speed floor and quality context
"""

from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "lm_optimizer" / "ui"


def _read(rel: str) -> str:
    return (UI / rel).read_text(encoding="utf-8")


def test_sandbox_presets_initialised_after_definition():
    js = _read("static/js/sandbox.js")
    def_pos = js.index("var PRESETS")
    init_pos = js.index("renderPresets();", def_pos)
    assert def_pos < init_pos, "renderPresets() must run after PRESETS is assigned"
    assert "No own prompt? Try a preset" in _read("templates/sandbox.html")


def test_history_bulk_controls_and_handlers():
    js = _read("static/js/history.js")
    for needle in (
        "run-select",
        "select-all-runs",
        "bulk-delete",
        "bulk-rerun",
        "bulk-compare",
        "selectedIds()",
        "API.deleteRun",
        "API.startOptimization",
        "Compare selected runs",
    ):
        assert needle in js, f"history.js missing {needle}"


def test_dashboard_sends_custom_weights_and_speed_floor():
    js = _read("static/js/app.js")
    assert "_customWeights()" in js
    assert "custom_weights" in js
    assert "min-generation-tok-s" in js
    assert "min_generation_tok_s" in js
    # 0-1 priorities, not percentages
    ui = _read("static/js/ui.js")
    assert 'id="w-ttft"' in ui
    assert "must total 100%" not in ui
    assert "filterModels" not in ui  # dead search helper removed


def test_experiments_exposes_speed_floor_and_quality_context():
    js = _read("static/js/experiments.js")
    html = _read("templates/experiments.html")
    assert 'id="ex-min-tps"' in html
    assert 'id="ex-quality-ctx"' in html
    assert "min_generation_tok_s" in js
    assert "quality_context" in js


def test_results_can_persist_lmstudio_defaults():
    js = _read("static/js/results.js")
    api = _read("static/js/api.js")
    assert 'id="save-default-btn"' in js
    assert "API.saveLmStudioDefault" in js
    assert "/runs/${runId}/save-default" in api
    assert "Save as LM Studio default" in js
    # The one-shot apply must stay clearly separate from persistence.
    assert "does NOT change any saved default" in js


def test_brewery_hosts_the_experiment_builder():
    html = _read("templates/lab.html")
    assert "lab-panel-experiments" in html
    assert "ex-mode" in html
    js = _read("static/js/experiments.js")
    assert "embed=1" in js


def test_workspace_uses_shared_component_classes():
    html = _read("templates/workspace.html")
    css = _read("static/css/workspace-components.css")
    assert "/static/css/workspace-components.css" in html
    for cls in (".panel", ".btn", ".field", ".pill", ".badge", ".notice",
                ".table-wrap", ".page-actions", ".mt-3", ".text-muted"):
        assert cls in css
    assert 'style="margin-top:var(--space-3)"' not in html


def test_workspace_shows_a_loading_placeholder_before_data_arrives():
    # __REF_LOAD is async; without a placeholder the content area looks
    # blank/broken for the first seconds.
    html = _read("templates/workspace.html")
    assert 'id="view-root" tabindex="-1"><div class="view"><div class="empty"><p class="snapshot-note">Loading workspace data…</p></div></div></main>' in html


def test_run_preview_has_input_output_thinking_tabs():
    html = _read("templates/workspace.html")
    assert (
        "[['input', 'Input'], ['output', 'Output'], ['thinking', 'Thinking'], ['checks', 'Checks'], ['artifacts', 'Artifacts']]"
        in html
    )
    assert "async function ensureThinking" in html
    assert "raw=1" in html
    assert 'data-action="load-thinking"' in html
    assert "['raw', 'Raw JSON']" not in html


def test_sandbox_manage_mode_has_selection_and_bulk_delete():
    html = _read("templates/workspace.html")
    for needle in (
        'data-action="toggle-sandbox-manage"',
        'data-action="select-sandbox-run-check"',
        'data-action="delete-sandbox-selected"',
        'data-action="delete-sandbox-status"',
        "Delete all failed",
        "Delete not measured",
        "Delete all success",
    ):
        assert needle in html
    js = _read("static/js/reference-api.js")
    assert "__REF_DELETE_SANDBOX" in js
    assert "/api/sandbox/runs/clear" in js


def test_sandbox_by_test_mode_compares_models_per_test():
    html = _read("templates/workspace.html")
    assert "function renderSandboxByTest" in html
    assert 'data-action="set-sandbox-mode"' in html
    assert 'data-bind="sandbox-test"' in html
    assert 'data-bind="sandbox-test-sort"' in html
    # Every user-choice sort key exists, and failed/not-measured are separate
    # sections below the passes.
    for key in ("score", "decode", "context", "completion", "time"):
        assert f"{key}: (a, b) =>" in html
    assert "section('Passed'" in html
    assert "section('Failed'" in html
    assert "section('Not measured'" in html


def test_workspace_hides_vision_tasks_without_vision_capability():
    html = _read("templates/workspace.html")
    js = _read("static/js/reference-api.js")
    assert "supports_vision" in js
    assert "vision: m.supports_vision" in js
    assert "function modelSupportsVision" in html
    assert "function runFitsModel" in html
    assert "state.runs = (window.__REF_RUNS || state.runs).filter(runFitsModel)" in html
    assert "t.kind !== 'vision' || !m || m.vision !== false" in html


def test_sandbox_history_has_pass_fail_summary_and_chart():
    js = _read("static/js/sandbox.js")
    assert "Pass / Fail" in js
    assert "renderPassRateChart" in js
    assert "function passFail" in js
    # not_measured rows must be excluded from pass/fail tallies
    assert "not_measured" in js


def test_sandbox_history_groups_vision_into_one_test():
    js = _read("static/js/sandbox.js")
    assert "function isVisionTask" in js
    assert "renderVisionGroup" in js
    assert "subTasks" in js
    assert "fromVision" in js


def test_sandbox_preview_renders_images_and_offers_popup():
    js = _read("static/js/sandbox.js")
    assert "/api/sandbox/image?file_path=" in js
    assert "openDetailPopup" in js
    assert "sb-detail-modal" in js
    # history detail must also render image thumbnails
    hj = _read("static/js/history.js")
    assert "/api/sandbox/image?file_path=" in hj


def test_workspace_has_readonly_ladder_view():
    html = _read("templates/workspace.html")
    js = _read("static/js/reference-api.js")
    assert 'data-view="ladder"' in html
    assert "function renderLadder" in html
    assert "ladder: renderLadder" in html
    assert "window.__REF_LADDER" in js
    assert "/api/lab/ladder" in js


def test_ladder_view_is_readonly_and_never_invents_a_loss():
    html = _read("templates/workspace.html")
    start = html.index("function renderLadder")
    end = html.index("\n  function ", start + 1)
    body = html[start:end]
    # The header New run button stays the only place that starts measurements.
    assert 'data-action="new-run"' not in body
    assert "sandbox-run" not in body
    # loss_pct is null for real Markdown rows (header: "Loss vs peak"): the
    # view must say "not reported" instead of fabricating a percentage.
    assert "loss_pct" in body
    assert "not reported" in body


def test_personal_winner_button_has_confirm_and_disabled_state():
    html = _read("templates/workspace.html")
    assert 'data-action="load-program-winner"' in html
    assert "confirmAction('Load program winner as your personal winner?" in html
    assert "No scored run yet" in html
