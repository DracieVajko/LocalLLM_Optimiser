"""Bugs found by the sweep before 1.12.2; each test failed on 1.12.1."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from lm_optimizer.domain.models import (
    BenchmarkMetrics,
    ConfigurationResult,
    ConfigurationStatus,
    LoadConfiguration,
)
from lm_optimizer.services import components, model_judge, saved_settings
from lm_optimizer.services.judge_prompt import JudgeRequest, PromptBuilder, RunData
from lm_optimizer.services.model_judge import (
    HeuristicJudge,
    JudgeBackend,
    JudgeConfig,
    ModelComparison,
    create_judge,
    parse_json_object,
)

ROOT = Path(__file__).resolve().parents[2]
ROW = {
    "id": "abcdef12-0000-4000-8000-000000000001",
    "run_id": "r",
    "model_id": "maker/model",
    "config_json": json.dumps({"context_length": 8192}),
    "metrics_json": json.dumps([{"success": True, "generation_tok_s": 20.0}]),
    "quality_json": json.dumps({"overall": 0.9}),
    "stability_score": None,
    "peak_vram_gb": None,
    "peak_ram_gb": None,
    "score": 0.5,
    "status": "passed",
}


def _comparison(config: object, priority: str = "balanced", **hardware: float) -> ModelComparison:
    return ModelComparison(
        run=None, configs=[config], use_case="general",
        hardware_constraints=hardware, priority=priority,
    )


def _result() -> ConfigurationResult:
    metric = SimpleNamespace(
        test_name="t", category="c", success=True, generation_tok_s=20.0, prompt_tok_s=100.0,
        estimated_ttft_ms=5.0, prompt_text="p", output_text="o", thinking_text="",
    )
    assert hasattr(BenchmarkMetrics, "__dataclass_fields__")
    return ConfigurationResult(
        config=LoadConfiguration(context_length=8192), context_length=8192,
        status=ConfigurationStatus.PASSED, metrics=[metric],
    )


def _judge(backend: str, handler) -> model_judge.ModelJudge:
    judge = create_judge(JudgeConfig(backend=JudgeBackend(backend), model="m", api_key="test-value"))
    judge.client = httpx.AsyncClient(
        base_url="http://judge/v1", transport=httpx.MockTransport(handler)
    )
    return judge


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["local", "api"])
@pytest.mark.parametrize("kind", ["stored row", "result object"])
async def test_a_chat_judge_reads_rows_and_objects(backend: str, kind: str) -> None:
    config = dict(ROW) if kind == "stored row" else _result()
    config_id = ROW["id"] if kind == "stored row" else str(config.id)
    asked: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        asked.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format.type"})
        verdict = {
            "overall_winner": {"model_id": "maker/model", "config_id": config_id[:8], "reasoning": "fast"},
            "confidence": 0.8,
            "warnings": "one text",
        }
        content = f"<think>hm {{</think>\n```json\n{json.dumps(verdict)}\n```"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    judge = _judge(backend, answer)
    verdict = await judge.evaluate(_comparison(config))
    await judge.close()

    assert verdict.recommended_config_id == config_id
    assert verdict.overall_winner["model_id"] == "maker/model"
    assert verdict.reasoning == "fast"
    assert verdict.warnings == ["one text"]
    assert "20.0" in asked[0]["messages"][1]["content"]


@pytest.mark.asyncio
async def test_an_invented_configuration_is_reported() -> None:
    def answer(_: httpx.Request) -> httpx.Response:
        content = json.dumps({"overall_winner": {"config_id": "zzz"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    judge = _judge("local", answer)
    verdict = await judge.evaluate(_comparison(dict(ROW)))
    await judge.close()
    assert any("not in this run" in warning for warning in verdict.warnings)


@pytest.mark.asyncio
async def test_the_rule_judge_names_a_winner_and_survives_unknown_memory() -> None:
    big = dict(ROW, id="big", peak_vram_gb=20.0)
    comparison = _comparison(big, "context", vram_gb=12)
    comparison.configs.append(dict(ROW, id="unknown"))
    verdict = await HeuristicJudge().evaluate(comparison)
    assert verdict.overall_winner == {
        "model_id": "maker/model", "config_id": "big",
        "reasoning": "Longest context among passing configs",
    }


def test_the_judge_prompt_uses_the_users_text_and_the_context() -> None:
    prompt = PromptBuilder.build(
        [RunData("r", "maker/model", 0.9, [dict(ROW)])],
        JudgeRequest(run_ids=["r"], use_case="custom", custom_prompt="Prefer Slovak answers"),
    )
    assert "Prefer Slovak answers" in prompt
    assert "| 8192 |" in prompt


@pytest.mark.parametrize("text", ["", "no json", "[1, 2]", "{broken"])
def test_an_answer_without_an_object_is_a_json_error(text: str) -> None:
    with pytest.raises(json.JSONDecodeError):
        parse_json_object(text)


def _run(code: str, home: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STORAGE_", "LM_STUDIO_", "WEB_UI_"))}
    env |= {"LM_OPTIMIZER_HOME": str(home), "PYTHONPATH": str(ROOT)} | extra
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=env, cwd=home, timeout=60, check=False,
    )


def test_the_env_file_reaches_every_section_and_settings_win_over_it(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "LM_STUDIO_BASE_URL=http://127.0.0.1:5555\nWEB_UI_PORT=9191\n", encoding="utf-8"
    )
    code = (
        "from lm_optimizer.config import config as c\n"
        "from lm_optimizer.database.repositories import settings_repo as r\n"
        "from lm_optimizer.services import saved_settings as s\n"
        "s.apply_saved_settings(); print(s.lm_studio_url(), c.web_ui.port)\n"
        "r.set('lm_studio_url', 'http://127.0.0.1:7777'); r.set('web_port', '9292')\n"
        "s.apply_saved_settings(); print(s.lm_studio_url(), c.web_ui.port)\n"
    )
    result = _run(code, tmp_path)
    lines = result.stdout.splitlines()[-2:]
    assert lines == ["http://127.0.0.1:5555 9191", "http://127.0.0.1:7777 9292"], result.stderr
    result = _run(code, tmp_path, LM_STUDIO_BASE_URL="http://127.0.0.1:6666")
    assert result.stdout.splitlines()[-1].startswith("http://127.0.0.1:6666"), result.stderr


def test_an_old_console_does_not_stop_a_command(tmp_path: Path) -> None:
    code = (
        "from lm_optimizer.cli.main import console\n"
        "from rich.progress import Progress, SpinnerColumn, TextColumn\n"
        "with Progress(SpinnerColumn(), TextColumn('{task.description}'), console=console) as p:\n"
        "    p.add_task('\\u2713 \\u010d')\n"
        "console.print('\\u2713 finished')\n"
    )
    result = _run(code, tmp_path, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    assert result.returncode == 0, result.stderr[-500:]
    assert "finished" in result.stdout


def test_a_program_is_asked_once_while_its_file_is_the_same(tmp_path: Path) -> None:
    program = tmp_path / "tool.exe"
    program.write_bytes(b"1")
    answers = iter(["", "1.0", "2.0"])
    ask = lambda: next(answers)  # noqa: E731
    assert components._remembered("version", str(program), ask) == ""
    assert components._remembered("version", str(program), ask) == "1.0"
    assert components._remembered("version", str(program), ask) == "1.0"
    program.write_bytes(b"changed")
    assert components._remembered("version", str(program), ask) == "2.0"


@pytest.mark.parametrize("path", ["/runs", "/duels", "/judge/history", "/sandbox/runs"])
@pytest.mark.parametrize("number", ["99999999999999999999", "-1"])
def test_extreme_page_numbers_are_not_a_server_error(path: str, number: str) -> None:
    from fastapi.testclient import TestClient

    from lm_optimizer.api.main import app

    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get(f"/api{path}?limit={number}&offset={number}").status_code == 200


def test_the_address_of_lm_studio_has_one_source() -> None:
    from lm_optimizer.api import lab_status_routes, routes

    assert routes.get_lm_studio_url() == saved_settings.lm_studio_url()
    assert lab_status_routes._backend_url("lm-studio") == saved_settings.lm_studio_url()


@pytest.mark.parametrize("model_id", ["maker/model", "maker%2Fmodel"])
def test_a_model_name_with_a_slash_has_a_detail_page(monkeypatch, model_id: str) -> None:
    from fastapi.testclient import TestClient

    from lm_optimizer.api import routes
    from lm_optimizer.api.main import app

    asked: list[str] = []

    class Client:
        async def get_model(self, name: str) -> object:
            asked.append(name)
            return object()

        async def close(self) -> None:
            return None

    async def connect(**_: object) -> Client:
        return Client()

    monkeypatch.setattr(routes, "get_lm_client", connect)
    monkeypatch.setattr(routes, "_convert_model", lambda _: {"id": "found"})
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get(f"/api/models/{model_id}").json() == {"id": "found"}
    assert asked == ["maker/model"]
    assert client.get(f"/models/{model_id}").status_code == 200


def test_a_backend_that_is_off_does_not_hold_the_model_page(monkeypatch) -> None:
    import asyncio
    import time

    from fastapi.testclient import TestClient

    from lm_optimizer.api import routes
    from lm_optimizer.api.main import app

    async def never(**_: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(routes, "get_lm_client", never)
    monkeypatch.setattr(routes, "PROVIDER_PROBE_TIMEOUT_S", 0.1)
    client = TestClient(app, base_url="http://127.0.0.1")
    started = time.monotonic()
    assert client.get("/api/models/maker/model").status_code == 503
    assert time.monotonic() - started < 5


def test_a_run_says_that_the_model_server_is_off(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from lm_optimizer.api import routes
    from lm_optimizer.api.main import app

    async def refused(**_: object) -> None:
        raise httpx.ConnectError("All connection attempts failed")

    monkeypatch.setattr(routes, "get_lm_client", refused)
    client = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    for _ in range(2):  # the second time shows that the lock was given back
        response = client.post("/api/optimize", json={"model_id": "maker/model"})
        assert response.status_code == 503, response.text
        assert "does not answer" in response.json()["detail"]
