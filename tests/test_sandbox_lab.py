"""Sandbox Lab unit tests (P4, spec section 13)."""
import pytest

from lm_optimizer.services.sandbox_lab import (
    RESEARCH_PACKAGE,
    SANDBOX_TASKS,
    WEB_TASK,
    SandboxCheck,
    SandboxPolicy,
    SandboxResult,
    SandboxTask,
    SandboxTaskKind,
    build_minecraft_prompt,
    build_repair_feedback,
    repair_penalty,
    score_attempt,
)

# --- task definitions ---

def test_all_sandbox_tasks_exist():
    assert set(SANDBOX_TASKS) == {
        "company_website",
        "research_synthesis",
        "email_write",
        "calendar_event",
        "minecraft_world",
        "blender_city",
        "language_puzzle",
        "vision_describe",
        "vision_counting_coins",
        "vision_data_budget_chart",
        "vision_logic_penrose_triangle",
        "vision_ocr_prescription",
        "vision_objects_living_room",
        "vision_dense_market_street",
        "vision_dense_city_traffic",
        "vision_ui_confluence_page",
        "chaos_notes",
        "security_code_review",
    }
    kinds = {t.kind for t in SANDBOX_TASKS.values()}
    assert kinds == {
        SandboxTaskKind.WEB,
        SandboxTaskKind.RESEARCH,
        SandboxTaskKind.BLENDER,
        SandboxTaskKind.TEXT,
        SandboxTaskKind.VISION,
    }


def test_agentic_email_task_scores_good_output():
    task = SANDBOX_TASKS["email_write"]
    good = (
        "## Summary\n\n"
        "Alice asked for a faster dashboard and a fix for the broken export "
        "feature. Bob agreed to prioritize both and schedule a demo for next "
        "Friday. Alice also requested an updated timeline, which Bob will send "
        "by Wednesday.\n\n"
        "## Email\n\n"
        "Subject: Dashboard priorities and next steps\n\n"
        "Hello Alice,\n\n"
        "Thank you for the productive kickoff. The next step is to confirm the "
        "dashboard scope and the export fix, and I will send the updated "
        "timeline by Wednesday, 12 November 2026.\n\n"
        "Best regards,\nBob\n"
    )
    score, failing, critical = score_attempt(task, {"email.txt": good})
    assert score == 1.0, (failing, critical)


def test_agentic_calendar_task_scores_valid_json():
    task = SANDBOX_TASKS["calendar_event"]
    payload = (
        '{"title":"Project kickoff","start":"2026-11-10T10:00:00+01:00",'
        '"end":"2026-11-10T10:45:00+01:00",'
        '"attendees":["alice@example.com","bob@example.com"],'
        '"location":"Meet"}'
    )
    score, failing, critical = score_attempt(task, {"calendar.json": payload})
    assert score == 1.0, (failing, critical)


def test_every_task_has_criteria_and_prompt():
    for task in SANDBOX_TASKS.values():
        assert task.prompt.strip()
        assert task.checks
        assert task.max_repair_attempts >= 0
        assert task.timeout_s > 0


def test_network_is_off_by_default():
    for task in SANDBOX_TASKS.values():
        assert task.network_allowed is False


def test_research_package_has_all_source_kinds():
    assert "primary_official" in RESEARCH_PACKAGE
    assert "technical_secondary" in RESEARCH_PACKAGE
    assert "outdated_source" in RESEARCH_PACKAGE
    assert "conflicting_source" in RESEARCH_PACKAGE
    assert "irrelevant_source" in RESEARCH_PACKAGE
    # The irrelevant source must be recognisable so it can be penalised.
    assert "cassette" in RESEARCH_PACKAGE["irrelevant_source"].lower()


def test_blender_task_checks_all_spec_elements():
    names = {c.name for c in SANDBOX_TASKS["blender_city"].checks}
    for required in (
        "has_camera",
        "has_light",
        "saves_blend",
        "no_render",
        "blend_runs",
        "city_mesh_count",
    ):
        assert required in names
    assert "has_keyframes" not in names
    assert "renders" not in names


# --- scoring ---

def test_score_attempt_perfect_solution():
    from dataclasses import replace
    from pathlib import Path

    from lm_optimizer.services.sandbox_lab import SandboxPolicy
    from lm_optimizer.services.sandbox_runner import SandboxRunner, build_command_for

    reference = (
        Path(__file__).resolve().parents[1]
        / "benchmarks"
        / "deepseek_agent"
        / "company_website"
        / "index.html"
    )
    content = reference.read_text(encoding="utf-8")
    task = replace(WEB_TASK, max_repair_attempts=0)
    workdir = Path("results") / "pytest_perfect"
    runner = SandboxRunner(
        task=task,
        policy=SandboxPolicy(workdir=workdir, network_enabled=False, timeout_s=task.timeout_s),
        workdir=workdir,
        command=build_command_for(task),
    )
    result = runner.run(lambda feedback: content)
    assert result.final_score == pytest.approx(1.0)
    assert not result.attempts[0].failing_checks
    assert not result.critical_failures


def test_score_attempt_flags_external_resources():
    files = {
        "index.html": (
            '<html><head><meta name="viewport" content="x">'
            '<link rel="stylesheet" href="https://cdn.example.com/x.css">'
            "</head><body><div class=\"grid\"></div>"
            "<script src=\"https://cdn.example.com/x.js\"></script></body></html>"
        )
    }
    score, failing, critical = score_attempt(WEB_TASK, files)
    assert score < 1.0
    assert any("external" in c.name for c in failing)


def test_score_attempt_missing_critical_file():
    score, failing, critical = score_attempt(WEB_TASK, {"other.txt": "x"})
    assert critical
    assert any("index_html_exists" in c.name for c in critical)


def test_score_attempt_respects_custom_results():
    task = SandboxTask(
        id="t",
        kind=SandboxTaskKind.WEB,
        title="t",
        prompt="p",
        checks=[SandboxCheck("c1", "custom")],
    )
    score, failing, _ = score_attempt(task, {}, custom_results={"c1": (True, "ok")})
    assert score == pytest.approx(1.0)
    assert not failing


def test_score_attempt_custom_without_result_is_labeled_not_unknown_kind():
    """A custom check with no recorded result failed to run - say that, and
    never mask it behind "unknown check kind custom" (that reads like a
    configuration bug when the real cause is upstream, e.g. blender missing).
    """
    task = SandboxTask(
        id="t",
        kind=SandboxTaskKind.WEB,
        title="t",
        prompt="p",
        checks=[SandboxCheck("city_mesh_count", "custom", None, weight=2.0)],
    )
    score, failing, critical = score_attempt(task, {})
    assert any("city_mesh_count" in c.name for c in failing)
    assert not any("unknown check kind" in c.name for c in failing)


# --- repair loop ---

def test_repair_penalty_schedule():
    assert repair_penalty(0) == 1.0
    assert repair_penalty(1) == 0.9
    assert repair_penalty(2) == 0.8
    assert repair_penalty(5) == 0.8


def test_repair_feedback_contains_evidence_not_solution():
    failing = [
        SandboxCheck("index_html_exists", "files", ["index.html"], weight=1.0, critical=True,
                     hint="The HTML file is missing or empty."),
    ]
    feedback = build_repair_feedback(
        WEB_TASK,
        attempt=0,
        stdout="SyntaxError: unexpected token",
        stderr="line 3",
        failing_checks=failing,
        screenshot="shot.png",
    )
    # Evidence + hint are present...
    assert "The HTML file is missing or empty." in feedback
    assert "SyntaxError" in feedback
    assert "shot.png" in feedback
    assert "Remaining repair attempts: 1" in feedback
    # ...but never the check name, value or expected content (no answer leak).
    assert "index_html_exists" not in feedback
    assert "missing=[" not in feedback


def test_repair_feedback_last_attempt_is_marked():
    feedback = build_repair_feedback(WEB_TASK, attempt=2, failing_checks=[])
    assert "LAST attempt" in feedback
    assert "Remaining repair attempts: 0" in feedback


def test_sandbox_result_serializes():
    result = SandboxResult(task_id="company_website", first_pass_success=True, final_score=0.9)
    payload = result.as_dict()
    assert payload["first_pass_success"] is True
    assert "attempts" in payload


# --- security policy ---

def test_policy_blocks_unlisted_executables(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("blender",))
    assert policy.is_command_allowed("blender --background --python script.py")
    assert not policy.is_command_allowed("powershell -Command rm -rf C:\\")
    assert not policy.is_command_allowed("curl https://example.com")


def test_policy_with_empty_allowlist_blocks_everything(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path)
    assert not policy.is_command_allowed("python script.py")


def test_policy_sanitizes_displayed_command(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("blender",))
    shown = policy.sanitize_command(
        '"C:\\Program Files\\Blender\\blender.exe" --background --python x.py'
    )
    assert shown.startswith("blender.exe")
    assert "Program Files" not in shown


def test_policy_sanitizes_posix_path_too(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("blender",))
    shown = policy.sanitize_command('"/usr/local/bin/blender" --background --python x.py')
    assert shown.startswith("blender")
    assert "/usr/local/bin" not in shown


def test_policy_accepts_both_path_styles(tmp_path):
    # Policy checks must not depend on the host that happens to run them.
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("blender",))
    assert policy.is_command_allowed(
        '"C:\\Program Files\\Blender\\blender.exe" --background'
    )
    assert policy.is_command_allowed("/usr/local/bin/blender --background")


def test_policy_defaults_are_restrictive(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path)
    assert policy.network_enabled is False
    assert policy.timeout_s > 0
    assert policy.memory_mb > 0
    assert policy.disk_mb > 0

def test_minecraft_world_task_is_a_single_file_web_task():
    task = SANDBOX_TASKS["minecraft_world"]
    assert task.kind is SandboxTaskKind.WEB
    assert task.artifacts == ("index.html",)
    names = {check.name for check in task.checks}
    assert {"index_html_exists", "single_file_html", "has_threejs"} <= names

def test_minecraft_prompt_accepts_scene_variation():
    base = build_minecraft_prompt()
    varied = build_minecraft_prompt("fewer trees, a lighthouse and a bigger pond")
    assert varied.startswith(base)
    assert "fewer trees, a lighthouse and a bigger pond" in varied
    assert "floating skyblock" in varied
    assert build_minecraft_prompt("   ") == base

def test_blender_city_task_is_blend_only_and_forbids_renders():
    task = SANDBOX_TASKS["blender_city"]
    names = {check.name for check in task.checks}
    assert "no_render" in names
    assert "city_mesh_count" in names
    assert "preview_rendered" not in names
    assert "frames_rendered" not in names
    assert "scene.blend" in task.artifacts
    assert "preview.png" not in task.artifacts


def test_js_parses_flags_syntax_error():
    html = (
        "<!DOCTYPE html><html><head><meta name=\"viewport\"></head><body>"
        "<script>function f(){ document.getElementById('a') ).x = 1; }"
        "</script></body></html>"
    )
    score, failing, critical = score_attempt(SANDBOX_TASKS["company_website"], {"index.html": html})
    assert score == 0.0
    assert any("js_parses" in c.name for c in critical)


def test_email_subject_accepts_subject_line_wording():
    email = (
        "## Summary\n\n"
        "Alice asked for a faster dashboard and a fix for the broken export "
        "feature. Bob agreed to prioritize both and schedule a demo for next "
        "Friday. Alice also requested an updated timeline, which Bob will send "
        "by Wednesday.\n\n"
        "## Email\n\n"
        "**Subject line:** Kickoff follow-up\n\n"
        "Hi Sarah,\n\n"
        "Next step is the roadmap, due by Friday 14 November.\n\n"
        "Best regards,\nAlex\n"
    )
    score, failing, critical = score_attempt(SANDBOX_TASKS["email_write"], {"email.txt": email})
    assert not any("has_subject" in name for name in failing)


def test_email_subject_rejects_reasoning_dump():
    text = (
        "Thinking Process:\n\n"
        "1. The user wants a follow-up email.\n"
        "2. I should include a greeting, a deadline, and a closing.\n"
    )
    score, failing, critical = score_attempt(SANDBOX_TASKS["email_write"], {"email.txt": text})
    assert any("has_subject" in c.name for c in critical)


def test_blender_task_checks_python_syntax_before_running():
    names = {check.name for check in SANDBOX_TASKS["blender_city"].checks}
    assert "is_python_code" in names

def test_research_synthesis_accepts_everyday_gap_wording():
    task = SANDBOX_TASKS["research_synthesis"]
    answer = (
        "# API parameters\n"
        "- The API accepts context_length and flash_attention [**primary_official**].\n\n"
        "# MTP performance\n"
        "- MTP raised decode throughput from 31.2 to 40.3 tok/s [**technical_secondary**].\n\n"
        "# Q3/Q4 comparison\n"
        "- The conflicting claims are hardware-specific [**conflicting_source**].\n"
        "- The exact VRAM cost is not specified in the available sources."
    )
    score, failing, critical = score_attempt(task, {"answer.txt": answer})
    assert score == pytest.approx(1.0), failing
    assert not critical

def test_creative_3d_rejects_broken_scene_javascript():
    task = SANDBOX_TASKS["company_website"]
    scene = (
        "export function createScene({ THREE, random }) {\n"
        "  const root = new THREE.Group();\n"
        "  root.name = 'Terrain'; root.name = 'Trees';\n"
        "  root.name = 'Waterfall'; root.name = 'Vegetation';\n"
        "  const a = random(); root.add(terrain), trees);\n"
        "  return root;\n"
        "}\n"
    )
    score, failing, critical = score_attempt(task, {"scene.js": scene})
    assert score == 0.0
    assert any("js_parses" in c.name for c in critical)


def test_minecraft_requires_a_strong_render():
    task = SANDBOX_TASKS["minecraft_world"]
    check = next(c for c in task.checks if c.name == "renders_content")
    assert check.value == "canvas"
