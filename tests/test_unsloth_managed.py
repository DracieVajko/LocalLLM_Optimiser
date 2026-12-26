"""Managed Unsloth server: command mapping and process lifecycle."""

import asyncio
import json
import os
import subprocess
from pathlib import Path

from lm_optimizer.domain.models import LoadConfiguration, ModelIdentity
from lm_optimizer.services.backend_factory import normalize_provider
from lm_optimizer.services.host import unsloth_managed as um


def _flag(command, name):
    index = command.index(name)
    return command[index + 1]


class FakeProc:
    pid = 4321

    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.terminated = True
        self.returncode = 0


def test_server_command_maps_the_load_config():
    command = um.server_command(
        "my/model",
        8890,
        LoadConfiguration(
            context_length=8192,
            parallel=2,
            eval_batch_size=512,
            physical_batch_size=256,
            flash_attention=True,
        ),
    )
    assert command[:4] == ["unsloth", "run", "--model", "my/model"]
    assert "--api-only" in command
    assert _flag(command, "-p") == "8890"
    assert _flag(command, "-c") == "8192"
    assert _flag(command, "-np") == "2"
    assert _flag(command, "-b") == "512"
    assert _flag(command, "-ub") == "256"
    assert _flag(command, "-fa") == "on"


def test_managed_provider_alias():
    assert normalize_provider("unsloth-managed") == "unsloth-managed"
    assert normalize_provider("unsloth_managed") == "unsloth-managed"


def test_load_starts_the_server_and_unload_stops_it(tmp_path, monkeypatch):
    captured = {}
    proc = FakeProc()

    def fake_popen(command, **kwargs):
        captured["command"] = command
        return proc

    async def ready(self, port, deadline):
        return "unsloth/my-model"

    killed = []

    def fake_run(command, **kwargs):
        killed.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(um.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(um.UnslothManagedClient, "_wait_ready", ready)

    async def fake_models(self, force_refresh=False):
        return [ModelIdentity(id="unsloth/my-model", name="m")]

    monkeypatch.setattr(um.UnslothManagedClient, "list_models", fake_models)
    monkeypatch.setattr(um.subprocess, "run", fake_run)

    client = um.UnslothManagedClient(api_key="k", log_dir=tmp_path)
    asyncio.run(client.connect())
    result = asyncio.run(
        client.load_model("my/model", LoadConfiguration(context_length=8192))
    )
    assert result.success is True
    # Never claims the config was applied: Unsloth's fit can clamp it.
    assert result.loaded_config is None
    assert result.identifier == "unsloth/my-model"
    assert _flag(captured["command"], "-c") == "8192"
    assert client.launch_command == captured["command"]
    assert client.manifest_path is not None and client.manifest_path.exists()
    manifest = json.loads(client.manifest_path.read_text(encoding="utf-8"))
    assert manifest["command"] == captured["command"]
    assert manifest["tools_enabled"] is False
    assert manifest["backend"] == "unsloth-managed"

    assert asyncio.run(client.unload_model()) is True
    if os.name == "nt":
        assert killed and Path(killed[0][0]).stem.lower() == "taskkill"
        assert killed[0][1] == "/PID"
    else:
        assert proc.terminated is True
    assert asyncio.run(client.unload_model()) is False


def test_load_fails_when_the_server_never_answers(tmp_path, monkeypatch):
    proc = FakeProc()
    monkeypatch.setattr(um.subprocess, "Popen", lambda command, **kw: proc)

    async def never(self, port, deadline):
        return None

    killed = []
    monkeypatch.setattr(um.UnslothManagedClient, "_wait_ready", never)
    monkeypatch.setattr(
        um.subprocess,
        "run",
        lambda command, **kw: killed.append(command)
        or subprocess.CompletedProcess(command, 0),
    )

    client = um.UnslothManagedClient(api_key="k", log_dir=tmp_path)
    asyncio.run(client.connect())
    result = asyncio.run(
        client.load_model("my/model", LoadConfiguration(context_length=4096))
    )
    assert result.success is False
    assert "did not answer" in result.error
    # Windows stops the tree with taskkill; POSIX terminates the process.
    if os.name == "nt":
        assert killed
        assert Path(killed[0][0]).stem.lower() == "taskkill" and killed[0][1] == "/PID"
    else:
        assert proc.terminated is True


def test_ensure_unloaded_is_true_without_a_server(tmp_path):
    client = um.UnslothManagedClient(api_key="k", log_dir=tmp_path)
    asyncio.run(client.connect())
    assert asyncio.run(client.ensure_unloaded("my/model")) is True


def test_server_command_passes_the_native_reasoning_budget(monkeypatch):
    """llama-server is the only backend with a native thinking cap."""
    config = LoadConfiguration(context_length=8192)
    plain = um.server_command("my/model", 8890, config)
    assert "--reasoning-budget" not in plain

    capped = um.server_command("my/model", 8890, config, reasoning_budget=512)
    assert _flag(capped, "--reasoning-budget") == "512"

    monkeypatch.setenv("UNSLOTH_REASONING_BUDGET", "256")
    assert um.reasoning_budget_from_env() == 256
    monkeypatch.setenv("UNSLOTH_REASONING_BUDGET", "not-a-number")
    assert um.reasoning_budget_from_env() is None
    monkeypatch.delenv("UNSLOTH_REASONING_BUDGET")
    assert um.reasoning_budget_from_env() is None
