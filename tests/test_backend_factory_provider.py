"""API-side backend factory: provider aliases and client creation."""

import asyncio

import pytest

from lm_optimizer.services import backend_factory


class FakeClient:
    def __init__(self, base_url=None, ram_watchdog_enabled=True, ram_watchdog_threshold_pct=0.95):
        self.base_url = base_url
        self.ram_watchdog_enabled = ram_watchdog_enabled
        self.ram_watchdog_threshold_pct = ram_watchdog_threshold_pct
        self.calls = []


class FakeLM(FakeClient):
    async def connect(self, *, echo_probe=True):
        self.calls.append(("connect", echo_probe))


class FakeOllama(FakeClient):
    async def connect(self, *, echo_probe=True):
        self.calls.append(("connect", echo_probe))


class FakeLlama(FakeClient):
    async def connect(self):
        self.calls.append(("connect",))


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, "lm-studio"),
        ("", "lm-studio"),
        ("auto", "lm-studio"),
        ("lmstudio", "lm-studio"),
        ("lm_studio", "lm-studio"),
        ("ollama", "ollama"),
        ("llamacpp", "llama-cpp"),
        ("llama.cpp", "llama-cpp"),
        ("LLAMA_CPP", "llama-cpp"),
    ],
)
def test_normalize_provider_aliases(raw, expected):
    assert backend_factory.normalize_provider(raw) == expected


def test_normalize_provider_rejects_unknown():
    with pytest.raises(ValueError):
        backend_factory.normalize_provider("vllm")


def test_create_backend_client_dispatches_and_uses_base_url(monkeypatch):
    monkeypatch.setattr(backend_factory, "LMStudioClient", FakeLM)
    monkeypatch.setattr(backend_factory, "OllamaClient", FakeOllama)
    monkeypatch.setattr(backend_factory, "LlamaCppClient", FakeLlama)

    # Mock settings repository so the factory's watchdog forwarding is
    # deterministic and does not depend on a real database.
    class _Repo:
        def get_all(self):
            return {
                "ram_watchdog_enabled": {"value": "0"},
                "ram_watchdog_threshold_pct": {"value": "0.8"},
            }

    import lm_optimizer.database.repositories as _repos
    monkeypatch.setattr(_repos, "settings_repo", _Repo())

    lm = asyncio.run(
        backend_factory.create_backend_client("lmstudio", "http://lm:1", echo_probe=False)
    )
    assert isinstance(lm, FakeLM)
    assert lm.base_url == "http://lm:1"
    assert lm.ram_watchdog_enabled is False
    assert lm.ram_watchdog_threshold_pct == 0.8
    assert lm.calls == [("connect", False)]

    ollama = asyncio.run(
        backend_factory.create_backend_client("ollama", "http://ollama:1")
    )
    assert isinstance(ollama, FakeOllama)
    assert ollama.calls == [("connect", True)]

    llama = asyncio.run(
        backend_factory.create_backend_client("llama-cpp", "http://llama:1")
    )
    assert isinstance(llama, FakeLlama)
    assert llama.calls == [("connect",)]


def test_get_backend_url_uses_provider_specific_settings(monkeypatch):
    from lm_optimizer.api import routes

    # An address in the environment would win over the saved one.
    monkeypatch.delenv("LM_STUDIO_BASE_URL", raising=False)

    values = {
        "lm_studio_url": "http://lms:1234",
        "ollama_url": "http://ollama:11434",
        "llamacpp_url": "http://llama:8080",
    }
    monkeypatch.setattr(routes.settings_repo, "get", lambda key, default=None: values.get(key, default))

    assert routes.get_backend_url("lm-studio") == "http://lms:1234"
    assert routes.get_backend_url("ollama") == "http://ollama:11434"
    assert routes.get_backend_url("llama-cpp") == "http://llama:8080"
