"""Lab API + UI smoke tests (P6 web surface for the P2-P5 workflows)."""
import pytest
from fastapi.testclient import TestClient

from lm_optimizer.api.main import app


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_lab_recommend_endpoint(client):
    response = client.get("/api/lab/recommend?min_tps=3&min_context=8192")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "hardware" in payload
    assert isinstance(payload["recommendations"], list)
    for rec in payload["recommendations"]:
        assert "model" in rec
        assert "fit_class" in rec
        assert rec["fit_class"] in (
            "gpu_resident",
            "hybrid_interactive",
            "hybrid_quality",
            "not_recommended",
        )


def test_lab_recommend_rejects_unknown_use_case(client):
    response = client.get("/api/lab/recommend?use_case=not-a-case")
    assert response.status_code == 400


def test_lab_quality_tasks_endpoint(client):
    response = client.get("/api/lab/quality-tasks")
    assert response.status_code == 200, response.text
    tasks = response.json()["tasks"]
    assert tasks
    ids = [t["id"] for t in tasks]
    assert len(ids) == len(set(ids))
    for task in tasks:
        assert task["prompt"].strip()
        assert task["validators"] or task["hard_gates"]


def test_lab_duel_types_endpoint(client):
    response = client.get("/api/lab/duel-types")
    assert response.status_code == 200, response.text
    types = response.json()["types"]
    ids = {t["id"] for t in types}
    assert {"micro_quality", "web", "research", "blender"} <= ids
    for t in types:
        assert t["tasks"]


def test_lab_sandbox_tasks_endpoint(client):
    response = client.get("/api/lab/sandbox-tasks")
    assert response.status_code == 200, response.text
    tasks = response.json()["tasks"]
    ids = {t["id"] for t in tasks}
    assert {
        "company_website",
        "research_synthesis",
        "blender_city",
        "email_write",
        "calendar_event",
        "minecraft_world",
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
    } == ids
    for task in tasks:
        assert task["checks"]
        # Vision tasks have no honest repair path (WP-1); text tasks may repair.
        assert task["max_repair_attempts"] >= 0
        if task["id"].startswith("vision_"):
            assert task["max_repair_attempts"] == 0
        assert task["network_allowed"] is False


def test_lab_sandbox_run_validates_input(client):
    assert client.post("/api/lab/sandbox-run", json={"task": "nope", "model": "m"}).status_code == 400
    assert client.post("/api/lab/sandbox-run", json={"task": "company_website"}).status_code == 400


def test_lab_sandbox_run_ignores_a_legacy_blender_mode(client, monkeypatch):
    """There is no backend switch: an old caller's field cannot select script."""
    from lm_optimizer.api import routes

    started = {}

    def fake_task(*args, **kwargs):
        started["called"] = True

    monkeypatch.setattr(routes, "_run_sandbox_job", fake_task)
    response = client.post(
        "/api/lab/sandbox-run",
        json={"task": "blender_city", "model": "m", "blender_mode": "script"},
    )
    assert response.status_code == 200
    assert started["called"] is True


def test_sandbox_tasks_are_mcp_only(client):
    tasks = {t["id"]: t for t in client.get("/api/lab/sandbox-tasks").json()["tasks"]}
    assert "blender_mode" not in tasks["blender_city"]
    assert tasks["blender_city"]["artifacts"] == ["scene.blend"]
    assert tasks["blender_product"]["artifacts"] == ["scene.blend", "preview.png"]


def test_lab_sandbox_unknown_job(client):
    assert client.get("/api/lab/sandbox-run/not-a-job").status_code == 404


def test_lab_page_renders(client):
    response = client.get("/lab")
    assert response.status_code == 200, response.text
    assert "LLM Optimiser" in response.text
    assert "/static/js/reference-api.js" in response.text


def test_lab_nav_present_on_other_pages(client):
    for path in ("/", "/history", "/settings"):
        response = client.get(path)
        assert response.status_code == 200
        # CLI & scripts is the reference UI entry point for lab workflows.
        assert 'data-view="cli"' in response.text, f"CLI nav missing on {path}"


def test_brewery_page_hosts_lab_and_experiments(client):
    response = client.get("/brewery")
    assert response.status_code == 200
    assert "LLM Optimiser" in response.text
    assert 'data-view="cli"' in response.text
    assert 'data-view="mtp"' in response.text


def test_experiments_page_still_available(client):
    response = client.get("/experiments")
    assert response.status_code == 200
    assert "Experiment" in response.text


def test_lab_sandbox_run_rejects_invalid_min_speed(client):
    for bad in (-1, "abc", 1000):
        response = client.post(
            "/api/lab/sandbox-run",
            json={"task": "email_write", "model": "m", "min_speed": bad},
        )
        assert response.status_code == 400, (bad, response.text)


def test_min_speed_zero_means_task_default():
    from lm_optimizer.api.routes import _parse_min_speed

    assert _parse_min_speed({"min_speed": 0}) == 0


def test_sandbox_tasks_report_maturity(client):
    tasks = {t["id"]: t for t in client.get("/api/lab/sandbox-tasks").json()["tasks"]}
    assert tasks["email_write"]["status"] == "verified"
    assert tasks["minecraft_world"]["status"] == "calibrating"
    assert tasks["vision_describe"]["status"] == "experimental"
