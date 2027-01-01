"""With Unsloth, the server says which model can see; LM Studio's folder does not."""

import httpx
import pytest

from lm_optimizer.config import config
from lm_optimizer.services.model_eligibility import has_vision

MODELS = {"data": [
    {"id": "a/sees", "capabilities": {"vision": True}},
    {"id": "a/blind", "capabilities": {"vision": False}},
    {"id": "a/silent"},
]}


@pytest.fixture(autouse=True)
def unsloth(monkeypatch):
    monkeypatch.setattr(config, "backend", "unsloth")


def _answer(monkeypatch, status, body):
    def get(url, **_):
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)


def test_the_server_decides(monkeypatch):
    _answer(monkeypatch, 200, MODELS)
    assert has_vision("a/sees")
    assert not has_vision("a/blind")
    assert not has_vision("a/silent")
    assert not has_vision("a/unknown")


def test_an_error_means_no_vision(monkeypatch):
    _answer(monkeypatch, 401, {"detail": "no"})
    assert not has_vision("a/sees")


def test_another_server_says_itself_whether_its_model_sees(monkeypatch):
    from lm_optimizer.config import config

    rows = [
        {"id": "sees", "architecture": {"input_modalities": ["text", "image"]}},
        {"id": "blind", "architecture": {"input_modalities": ["text"]}},
        {"id": "silent"},
    ]
    monkeypatch.setattr(config, "backend", "strata")
    monkeypatch.setattr(config, "engine_base_url", "http://127.0.0.1:8080")
    monkeypatch.setattr(
        "httpx.get",
        lambda url, **_: httpx.Response(
            200, json={"data": rows}, request=httpx.Request("GET", url)
        ),
    )
    assert has_vision("sees")
    assert not has_vision("blind")
    assert not has_vision("silent")
