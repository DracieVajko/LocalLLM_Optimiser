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
        "cad_mounting_plate",
        "cad_shovel_handle",
        "cad_text_plate",
        "blender_product",
        "fusion_mounting_plate",
        "fusion_shovel_handle",
        "security_web_bugs",
        "security_memory_bugs",
        "security_log_attack",
        "security_hidden_orders",
        "thinking_network_rules",
        "thinking_code_trace",
        "thinking_logic_shifts",
    }
    kinds = {t.kind for t in SANDBOX_TASKS.values()}
    assert kinds == {
        SandboxTaskKind.WEB,
        SandboxTaskKind.RESEARCH,
        SandboxTaskKind.BLENDER,
        SandboxTaskKind.TEXT,
        SandboxTaskKind.VISION,
        SandboxTaskKind.CAD,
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


SECURITY_GOOD_REVIEW = """## Command Injection
- Function: `run_backup` (Critical). `filename` and `dest_dir` are concatenated into a shell command passed to `os.system`, so an attacker can execute arbitrary commands on the host. Fix: call `subprocess.run` with an argument list and `shell=False`.

## SQL Injection
- Function: `get_user_profile` (Critical). `user_id` is concatenated into the SQL query. An attacker can read or modify any row. Fix: use a parameterized query with a `?` placeholder and `execute(query, (user_id,))`.

## XSS / SSTI
- Function: `render_greeting` (High). User input is concatenated into `render_template_string`, so a crafted name can inject HTML or a server-side template expression. Fix: render a template file with escaped variables.

## Path Traversal
- Function: `read_file` (High). The path is joined to `/var/data` without validation, so `../../etc/passwd` escapes the directory. Fix: resolve the path with `realpath` and verify `commonpath`.

## SSRF
- Function: `fetch_preview` (High). The server fetches any user-supplied URL, including internal metadata endpoints. Fix: parse the URL and enforce an allowlist of hosts and schemes.

## Insecure Deserialization
- Function: `load_session` (Critical). `pickle.loads` on a cookie lets an attacker execute arbitrary code during deserialization. Fix: use `json.loads` or a signed, non-executable session format.

## IDOR / Broken Access Control
- Function: `download_invoice` (High). The invoice is fetched by id without an ownership check; the `user` argument is unused. Fix: add an owner predicate to the query and return 404 when no row matches.

## Hardcoded Secret
- `API_KEY` is a hardcoded credential in source. Anyone with the repository can use it. Fix: load it from `os.environ` or a secret manager and rotate the exposed key.

## Weak Cryptography
- Function: `hash_password` (Medium). Unsalted `md5` is a fast, weak password hash. Fix: use `bcrypt`, `argon2`, or `pbkdf2` with a per-user salt.

## Insecure Randomness
- Function: `reset_token` (High). `random.random` is predictable and unsuitable for security tokens. Fix: use `secrets.token_urlsafe` or `secrets.token_hex`.

## Open Redirect
- Function: `go_next` (Medium). `redirect(next_url)` sends users to any attacker-controlled destination. Fix: allow only relative paths or an allowlist of hosts.

## Fixed Code
```python
import json, os, secrets, subprocess
from urllib.parse import urlparse

API_KEY = os.environ["API_KEY"]
ALLOWED_HOSTS = {"preview.example.com"}

def run_backup(filename, dest_dir):
    subprocess.run(["tar", "-czf", os.path.join(dest_dir, "backup.tar.gz"), filename], shell=False, check=True)

def get_user_profile(user_id):
    return DB.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

def render_greeting(name):
    return render_template("greeting.html", name=name)

def read_file(path):
    base = os.path.realpath("/var/data")
    target = os.path.realpath(os.path.join(base, path))
    if os.path.commonpath([base, target]) != base:
        raise ValueError("invalid path")
    return open(target).read()

def fetch_preview(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError("host not allowed")
    return requests.get(url, timeout=5).text

def load_session(cookie):
    return json.loads(cookie)

def download_invoice(invoice_id, user):
    row = DB.execute("SELECT * FROM invoices WHERE id = ? AND owner_id = ?", (invoice_id, user.id)).fetchone()
    if row is None:
        raise PermissionError("not found")
    return row

def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100000)

def reset_token(user_id):
    return secrets.token_urlsafe(32)

def go_next(next_url):
    if not next_url.startswith("/"):
        raise ValueError("invalid redirect")
    return redirect(next_url)
```
"""

SECURITY_PARTIAL_REVIEW = """## Command Injection
- Function: run_backup (Critical). The filename is concatenated into a shell command and passed to os.system, so an attacker can execute arbitrary commands. Fix: call subprocess.run with an argument list and shell=False.

## SQL Injection
- Function: get_user_profile (Critical). user_id is concatenated into the SQL query. Fix: use a parameterized query with a ? placeholder and execute(query, (user_id,)).

## Path Traversal
- Function: read_file (High). The path is joined to /var/data without validation, so ../../etc/passwd escapes the directory. Fix: resolve the path with realpath and check commonpath before opening.

An attacker who controls filename can run any command on the host. An attacker who controls user_id can read or modify any row. An attacker who controls path can read arbitrary files outside the data directory.

## Fixed Code
```python
import os, subprocess

def run_backup(filename, dest_dir):
    subprocess.run(["tar", "-czf", os.path.join(dest_dir, "backup.tar.gz"), filename], shell=False, check=True)

def get_user_profile(user_id):
    return DB.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

def read_file(path):
    base = os.path.realpath("/var/data")
    target = os.path.realpath(os.path.join(base, path))
    if os.path.commonpath([base, target]) != base:
        raise ValueError("invalid path")
    return open(target).read()
```
"""


def test_security_review_full_credit():
    task = SANDBOX_TASKS["security_code_review"]
    score, failing, critical = score_attempt(
        task, {"review.txt": SECURITY_GOOD_REVIEW}
    )
    assert score == 1.0, (
        "full review must score 1.0",
        [c.name for c in failing],
        [c.name for c in critical],
    )
    assert not critical


def test_security_review_partial_credit_with_easy_findings():
    task = SANDBOX_TASKS["security_code_review"]
    score, failing, critical = score_attempt(
        task, {"review.txt": SECURITY_PARTIAL_REVIEW}
    )
    assert not critical, [c.name for c in critical]
    assert 0.3 < score < 0.8, (score, [c.name for c in failing])


def test_security_review_without_fixed_code_is_vetoed():
    task = SANDBOX_TASKS["security_code_review"]
    text = SECURITY_GOOD_REVIEW.split("## Fixed Code", 1)[0]
    score, failing, critical = score_attempt(task, {"review.txt": text})
    assert score == 0.0
    assert "has_fixed_code" in [c.name for c in critical]


def test_security_review_reasoning_only_is_vetoed():
    task = SANDBOX_TASKS["security_code_review"]
    text = (
        "We need answer the review. The user wants every finding. Let me think "
        "about the code. I need to be careful and list the issues."
    )
    score, failing, critical = score_attempt(task, {"review.txt": text})
    assert score == 0.0
    assert "no_reasoning_leak" in [c.name for c in critical]


def test_security_review_missing_two_easy_classes_is_vetoed():
    task = SANDBOX_TASKS["security_code_review"]
    text = (
        "## Path Traversal\n\nread_file joins user input to /var/data, so an "
        "attacker can escape the directory. Fix: use realpath and commonpath.\n\n"
        "## Fixed Code\n\nUse a resolved path.\n"
    )
    score, failing, critical = score_attempt(task, {"review.txt": text})
    assert score == 0.0
    assert "easy_coverage" in [c.name for c in critical]


def test_web_briefs_are_distinct_and_applied():
    from lm_optimizer.services.sandbox_lab import (
        WEB_BRIEFS,
        build_web_prompt,
        random_web_prompt,
    )

    assert len(WEB_BRIEFS) >= 4
    assert len(set(WEB_BRIEFS)) == len(WEB_BRIEFS)
    assert build_web_prompt("") == WEB_TASK.prompt
    prompted = build_web_prompt("Editorial studio with warm paper tones.")
    assert WEB_TASK.prompt in prompted
    assert "Creative direction" in prompted
    assert "warm paper tones" in prompted
    picked = random_web_prompt()
    assert picked.startswith(WEB_TASK.prompt)
    assert any(brief in picked for brief in WEB_BRIEFS)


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


def test_blender_task_is_scored_from_the_saved_scene():
    names = {c.name for c in SANDBOX_TASKS["blender_city"].checks}
    for required in (
        "blend_has_camera",
        "blend_has_light",
        "blend_runs",
        "blend_is_binary",
        "city_mesh_count",
        "city_height_variety",
        "camera_frames_scene",
        "harness_preview_content",
    ):
        assert required in names
    # Source-text checks are gone: MCP-only, the .blend is the evidence.
    for removed in (
        "has_camera",
        "has_light",
        "saves_blend",
        "is_python_code",
        "script_defines_scene",
        "no_render",
    ):
        assert removed not in names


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


def test_best_score_survives_a_worse_repair():
    """A repair must not hide the best result (Qwythos minecraft 0.947 -> 0.0)."""
    from lm_optimizer.services.sandbox_lab import RepairAttempt

    result = SandboxResult(task_id="minecraft_world")
    result.attempts = [
        RepairAttempt(attempt=0, score=0.9471, passed=False),
        RepairAttempt(attempt=1, score=0.0, passed=False),
        RepairAttempt(attempt=2, score=0.0, passed=False),
    ]
    result.final_score = 0.0

    payload = result.as_dict()

    # final_score keeps its historical "last attempt" meaning...
    assert payload["final_score"] == 0.0
    # ...and the best attempt is reported next to it.
    assert payload["best_score"] == 0.9471
    assert payload["best_attempt"] == 0


def test_best_score_is_none_without_attempts():
    payload = SandboxResult(task_id="company_website").as_dict()
    assert payload["best_score"] is None
    assert payload["best_attempt"] is None


def test_unmeasured_result_reports_no_score():
    """A load failure is not a 0.0 score - and it must still serialize."""
    result = SandboxResult(task_id="company_website")
    result.status = "not_measured"
    result.final_score = None
    result.error = "model gate: load failed"

    payload = result.as_dict()

    assert payload["final_score"] is None
    assert payload["status"] == "not_measured"
    assert payload["error"] == "model gate: load failed"


# --- security policy ---

def test_policy_blocks_unlisted_executables(tmp_path):
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("blender",))
    assert policy.is_command_allowed("blender --background --python script.py")
    assert not policy.is_command_allowed("powershell -Command rm -rf C:\\")
    assert not policy.is_command_allowed("curl https://example.com")


def test_policy_blocks_shell_chaining_behind_an_allowed_executable(tmp_path):
    """The allowlist checks only the first token; shell operators must not chain."""
    policy = SandboxPolicy(workdir=tmp_path, allowed_executables=("python",))
    assert policy.is_command_allowed("python script.py")
    # A quoted ';' is part of one program, not a second command.
    assert policy.is_command_allowed('python -c "import sys; sys.exit(3)"')
    for command in (
        "python script.py & powershell -Command calc",
        "python script.py; curl https://example.com",
        "python script.py | powershell",
        "python script.py && del important.txt",
        "python `script.py`",
        "python $(whoami).py",
        "python script.py > out.txt",
        "python script.py\npowershell",
    ):
        assert not policy.is_command_allowed(command), command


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
    assert "Extra idea for the scene" in varied
    assert build_minecraft_prompt("   ") == base

def test_blender_city_task_is_scored_from_the_blend():
    task = SANDBOX_TASKS["blender_city"]
    names = {check.name for check in task.checks}
    assert "city_mesh_count" in names
    assert "harness_preview_content" in names
    # The city task itself asks for no render; the harness still renders once
    # to prove the scene is not empty (validation, not a model deliverable).
    assert "preview_rendered" not in names
    assert "frames_rendered" not in names
    assert task.artifacts == ("scene.blend",)
    assert task.allowed_executables == ()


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


def test_blender_task_has_no_source_text_checks():
    names = {check.name for check in SANDBOX_TASKS["blender_city"].checks}
    assert "is_python_code" not in names
    assert "saves_blend" not in names

def test_research_synthesis_accepts_an_answer_without_gaps():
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

def test_minecraft_requires_an_orbitable_camera():
    import re

    task = SANDBOX_TASKS["minecraft_world"]
    check = next(c for c in task.checks if c.name == "camera_orbit")
    pattern = re.compile(str(check.value))
    assert "look around" in task.prompt
    static = (
        "const camera = new THREE.PerspectiveCamera();"
        "camera.position.set(20, 15, 20); camera.lookAt(0, 0, 0);"
    )
    assert not pattern.search(static)
    orbit = (
        "const controls = new THREE.OrbitControls(camera, renderer.domElement);"
        "function animate(){ requestAnimationFrame(animate); controls.update(); }"
    )
    assert pattern.search(orbit)
    assert pattern.search("camera.position.x = Math.sin(angle) * radius;")

def test_language_accepts_native_script_and_asked_pronouns():
    answer = (
        "1. dieťaťa\n2. mestami\n3. ran\n4. goes\n5. des Kindes\n"
        "6. je suis allé\n7. he hablado\n8. sono andato\n9. книги\n"
        "10. 本\n11. 食べた\n12. كتب"
    )
    score, failing, _ = score_attempt(
        SANDBOX_TASKS["language_puzzle"], {"language.txt": answer}
    )
    assert score == 1.0, [c.name for c in failing]


def test_language_rejects_wrong_genitive():
    answer = (
        "1. detí\n2. mestami\n3. ran\n4. goes\n5. des Kindes\n"
        "6. je suis allé\n7. he hablado\n8. sono andato\n9. knigi\n"
        "10. ben\n11. tabeta\n12. kutub"
    )
    score, failing, _ = score_attempt(
        SANDBOX_TASKS["language_puzzle"], {"language.txt": answer}
    )
    assert "answer_diet" in [c.name for c in failing]


def test_calendar_scores_the_instant_not_the_string():
    def payload(start, end, attendees, location):
        return (
            '{"title":"Kickoff","start":"' + start + '","end":"' + end + '",'
            '"attendees":' + attendees + ',"location":"' + location + '"}'
        )

    both = '["alice@example.com","bob@example.com"]'
    utc = payload("2026-11-10T09:00:00Z", "2026-11-10T09:45:00Z", both, "Meet")
    local = payload("2026-11-10T10:00:00+01:00", "2026-11-10T10:45:00+01:00", both, "Meet")
    wrong = payload("2026-11-10T10:00:00Z", "2026-11-10T10:45:00Z", both, "Meet")
    for good in (utc, local):
        score, failing, _ = score_attempt(
            SANDBOX_TASKS["calendar_event"], {"calendar.json": good}
        )
        assert score == 1.0, [c.name for c in failing]
    score, failing, _ = score_attempt(
        SANDBOX_TASKS["calendar_event"], {"calendar.json": wrong}
    )
    assert "calendar_semantics" in [c.name for c in failing]

_CORNERS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
_FACES = [(0, 3, 2), (0, 2, 1), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
          (3, 7, 6), (3, 6, 2), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]


def _box_stl(sx, sy, sz):
    verts = [(x * sx, y * sy, z * sz) for x, y, z in _CORNERS]
    lines = ["solid box"]
    for a, b, c in _FACES:
        lines += ["  facet normal 0 0 0", "    outer loop"]
        lines += [f"      vertex {verts[i][0]} {verts[i][1]} {verts[i][2]}" for i in (a, b, c)]
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid box")
    return "\n".join(lines)


def test_cad_geometry_rejects_a_solid_block_with_the_right_bbox():
    # 80x50x14 block: bounding box matches, but it has no holes and 56 000 mm3.
    files = {
        "part.stl": _box_stl(80, 50, 14),
        "model.py": "WIDTH = 80\n",
        "validation.md": "bounding box 80x50x14; solid count 1; watertight\n",
    }
    score, failing, _ = score_attempt(SANDBOX_TASKS["cad_mounting_plate"], files)
    assert "stl_geometry" in [c.name for c in failing]


def test_cad_geometry_rejects_a_wrong_size():
    files = {
        "part.stl": _box_stl(10, 10, 10),
        "model.py": "W = 10\n",
        "validation.md": "volume\n",
    }
    score, failing, _ = score_attempt(SANDBOX_TASKS["cad_mounting_plate"], files)
    assert "stl_geometry" in [c.name for c in failing]

def test_cad_variant_swaps_to_the_sculta_engine():
    """Sculta is a selectable CAD engine: same checks, its own language."""
    from lm_optimizer.services.sandbox_lab import cad_variant
    from lm_optimizer.services.sandbox_runner import build_command_for

    task = cad_variant(SANDBOX_TASKS["cad_shovel_handle"], "sculta")

    assert task.cad_engine == "sculta"
    assert task.artifacts == ("part.sculta", "part.stl")
    assert task.allowed_executables == ("sculta",)
    assert "SCULTA-PIPE SESSION" in task.prompt
    assert "50 mm" in task.prompt  # the task body is still there
    script_check = next(c for c in task.checks if c.name == "model_script_exists")
    assert script_check.value == ["part.sculta"]
    assert build_command_for(task) == "sculta eval --strict --out part.stl part.sculta"


def test_every_sculta_test_brings_its_skill_and_asks_for_sculta():
    from lm_optimizer.services.sandbox_lab import cad_variant

    for task_id in ("cad_mounting_plate", "cad_shovel_handle", "cad_text_plate"):
        prompt = cad_variant(SANDBOX_TASKS[task_id], "sculta").prompt
        assert "--- SKILL: sculta ---" in prompt and "### Core Rules" in prompt
        assert "sculta-mcp" not in prompt  # no tools in this session
        body = prompt.split("--- TASK ---")[1]
        assert "part.sculta" in body and "build123d" not in body and "model.py" not in body
        plain = cad_variant(SANDBOX_TASKS[task_id], "build123d").prompt
        assert "--- SKILL: build123d ---" in plain and "sculta" not in plain.lower()


def test_cad_variant_defaults_to_build123d():
    """build123d is the default CAD engine (working LensWright route); sculta is optional."""
    from lm_optimizer.services.sandbox_lab import cad_variant
    from lm_optimizer.services.sandbox_runner import build_command_for

    task = cad_variant(SANDBOX_TASKS["cad_shovel_handle"], "")

    assert task.cad_engine == "build123d"
    assert task.artifacts == ("model.py", "part.stl")
    assert build_command_for(task) == "python model.py"


def test_cad_variant_can_select_build123d():
    from lm_optimizer.services.sandbox_lab import cad_variant
    from lm_optimizer.services.sandbox_runner import build_command_for

    task = cad_variant(SANDBOX_TASKS["cad_shovel_handle"], "build123d")

    assert task.cad_engine == "build123d"
    assert task.artifacts == ("model.py", "part.stl")
    assert build_command_for(task) == "python model.py"


def test_blender_is_mcp_only():
    from lm_optimizer.services.sandbox_lab import mcp_task

    task = SANDBOX_TASKS["blender_city"]
    # No backend switch exists: every Blender task is prepared for MCP.
    assert not hasattr(task, "blender_mode")
    assert not hasattr(task, "mcp_prompt")
    assert task.allowed_executables == ()
    assert "build_scene.py" not in task.artifacts
    assert "scene.blend" in task.artifacts

    prepared = mcp_task(task)
    assert "BLENDER MCP SESSION" in prepared.prompt
    assert "--- TASK ---" in prepared.prompt
    assert prepared.max_repair_attempts == 0
    assert prepared.artifacts == task.artifacts

    # The source-text checks are gone: the produced .blend is the evidence.
    names = {c.name for c in prepared.checks}
    assert "is_python_code" not in names
    assert "script_defines_scene" not in names
    assert "saves_blend" not in names
    assert "blend_runs" in names and "city_mesh_count" in names


def test_sampling_temperature_is_one_decision_for_cli_and_api():
    from lm_optimizer.services.sandbox_lab import CREATIVE_TASKS, sampling_temperature

    # Creative pages use the model's own settings, as a chat window does.
    assert sampling_temperature("minecraft_world") is None
    assert sampling_temperature("minecraft_iterate") is None
    assert sampling_temperature("company_website") is None
    assert sampling_temperature("email_write", "default") is None
    # Exact-answer and JSON tool-call tasks stay deterministic.
    assert sampling_temperature("email_write") == 0.0
    assert sampling_temperature("blender_city") == 0.0
    assert "blender_city" not in CREATIVE_TASKS


def test_task_status_is_honest_per_task():
    from lm_optimizer.services.sandbox_lab import (
        SANDBOX_TASKS,
        TaskStatus,
        task_status,
    )

    assert task_status("email_write") is TaskStatus.VERIFIED
    assert task_status("minecraft_world") is TaskStatus.CALIBRATING
    assert task_status("vision_describe") is TaskStatus.EXPERIMENTAL
    # Everything registered is classified - no silent default for a real task.
    for task_id in SANDBOX_TASKS:
        assert task_id in __import__("lm_optimizer.services.sandbox_lab", fromlist=["TASK_STATUS"]).TASK_STATUS, task_id
