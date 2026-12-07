"""Configurable sandbox output cap (thinking + answer)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lm_optimizer.api.main import app
from lm_optimizer.api.schemas import SettingsSchema
from lm_optimizer.services.sandbox_lab import (
    MAX_OUTPUT_TOKENS_OVERRIDE,
    SANDBOX_TASKS,
    effective_max_output_tokens,
    with_output_cap,
)


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_output_cap_raises_and_clamps():
    task = SANDBOX_TASKS["language_puzzle"]
    assert effective_max_output_tokens(task, 0) == task.max_output_tokens
    assert effective_max_output_tokens(task, None) == task.max_output_tokens
    assert effective_max_output_tokens(task, 16384) == 16384
    assert effective_max_output_tokens(task, 10**9) == MAX_OUTPUT_TOKENS_OVERRIDE


def test_with_output_cap_replaces_only_the_budget():
    task = SANDBOX_TASKS["email_write"]
    original = task.max_output_tokens
    capped = with_output_cap(task, 16384)
    assert capped.max_output_tokens == 16384
    assert capped.id == task.id
    assert capped.prompt == task.prompt
    assert capped.checks == task.checks
    assert capped.timeout_s == task.timeout_s
    # The registry definition is not mutated.
    assert task.max_output_tokens == original


def test_with_output_cap_keeps_the_task_when_no_override():
    task = SANDBOX_TASKS["email_write"]
    assert with_output_cap(task, 0) is task


def test_settings_schema_bounds_match_the_library_constant():
    field = SettingsSchema.model_fields["sandbox_max_output_tokens"]
    assert field.default == 0
    settings = SettingsSchema(sandbox_max_output_tokens=MAX_OUTPUT_TOKENS_OVERRIDE)
    assert settings.sandbox_max_output_tokens == MAX_OUTPUT_TOKENS_OVERRIDE
    with pytest.raises(ValidationError):
        SettingsSchema(sandbox_max_output_tokens=MAX_OUTPUT_TOKENS_OVERRIDE + 1)
    with pytest.raises(ValidationError):
        SettingsSchema(sandbox_max_output_tokens=-1)


def test_sandbox_api_rejects_an_oversized_cap(client):
    response = client.post(
        "/api/lab/sandbox-run",
        json={
            "task": "email_write",
            "model": "m",
            "max_output_tokens": MAX_OUTPUT_TOKENS_OVERRIDE + 1,
        },
    )
    assert response.status_code == 400
    assert "max_output_tokens" in response.json()["detail"]


def test_workspace_exposes_the_cap_setting():
    html = (
        Path(__file__).resolve().parents[1]
        / "lm_optimizer"
        / "ui"
        / "templates"
        / "workspace.html"
    ).read_text(encoding="utf-8")
    assert 'id="st-max-output"' in html
    assert "sandbox_max_output_tokens" in html
