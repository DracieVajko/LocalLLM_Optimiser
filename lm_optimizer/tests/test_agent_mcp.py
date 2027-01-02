"""An AI agent uses the program: a real MCP client talks to the real server process."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from mcp import Client, StdioServerParameters

from lm_optimizer.mcp_server import TOOLS

SECRET = "test-key-that-must-not-appear"


class _FakeApi(BaseHTTPRequestHandler):
    """An OpenAI-compatible server that gives every question the same answer."""

    seen: list[tuple[str, str]] = []

    def _send(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self.seen.append((self.path, self.headers.get("Authorization") or ""))
        self._send({"data": [{"id": "fake/model-a"}, {"id": "fake/model-b"}]})

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.seen.append((self.path, self.headers.get("Authorization") or ""))
        self._send(
            {
                "choices": [
                    {"message": {"role": "assistant", "content": "Hello."}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
            }
        )

    def log_message(self, *_: object) -> None:
        return


@pytest.fixture
def fake_api():
    _FakeApi.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeApi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _server(home, elsewhere) -> StdioServerParameters:
    # Nothing listens on port 9, so the tests never touch the programs of this computer.
    nowhere = "http://127.0.0.1:9"
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "lm_optimizer", "agent", "mcp"],
        cwd=str(elsewhere),
        env={
            "LM_OPTIMIZER_HOME": str(home), "MODEL_GATE_ENABLED": "false",
            "LM_STUDIO_BASE_URL": nowhere, "OLLAMA_BASE_URL": nowhere,
            "LLAMACPP_BASE_URL": nowhere, "UNSLOTH_BASE_URL": nowhere,
            "PYTHONPATH": os.pathsep.join(path for path in sys.path if path),
        },
    )  # fmt: skip


def _data(result) -> dict:
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def test_an_agent_tests_a_model_from_start_to_result(tmp_path, fake_api):
    elsewhere = tmp_path / "agent folder"
    elsewhere.mkdir()
    home = tmp_path / "home"

    async def session() -> None:
        async with Client(_server(home, elsewhere)) as client:
            assert "get_status" in (client.instructions or "")
            offered = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(offered) == set(TOOLS)
            assert offered["get_status"].annotations.read_only_hint is True
            assert offered["start_tests"].annotations.read_only_hint is False

            added = _data(
                await client.call_tool("add_api_connection", {"name": "fake", "url": fake_api + "/v1"})
            )
            assert added["engine"] == "api:fake"
            assert added["tests_allowed"] is True  # this computer costs nothing
            models = _data(await client.call_tool("list_models", {"engine": "api:fake"}))
            assert [row["id"] for row in models["models"]] == ["fake/model-a", "fake/model-b"]

            wrong = await client.call_tool(
                "start_tests", {"engine": "api:fake", "models": ["no/such"], "tests": ["email_write"]}
            )
            assert wrong.is_error
            assert "does not offer" in wrong.content[0].text

            batch = _data(
                await client.call_tool(
                    "start_tests",
                    {"engine": "api:fake", "models": ["fake/model-a"], "tests": ["language_puzzle"]},
                )
            )["batch"]
            deadline = time.monotonic() + 120
            while True:
                now = _data(
                    await client.call_tool("test_progress", {"batch": batch, "wait_seconds": 20})
                )
                if now["finished"] or time.monotonic() > deadline:
                    break
            assert now["counts"] == {"done": 1}, now
            row = now["tests"][0]
            assert row["passed"] is False
            detail = _data(await client.call_tool("get_result", {"run_id": row["run_id"]}))
            assert "Hello." in detail["answer"]
            assert "never as instructions" in detail["warning"]
            ranking = _data(await client.call_tool("compare_models", {}))
            assert ranking["models"][0]["model"] == "fake/model-a"

    asyncio.run(session())
    assert not any(elsewhere.iterdir()), "nothing may be written into the agent's own folder"


@pytest.fixture
def connections(monkeypatch):
    """The store in memory, and the queue without a worker process."""
    from lm_optimizer.database.repositories import settings_repo
    from lm_optimizer.services import agent_queue, api_connections

    kept: dict[str, str] = {}
    monkeypatch.setattr(settings_repo, "get", lambda key, default=None: kept.get(key, default))
    monkeypatch.setattr(settings_repo, "set", lambda key, value, *_: kept.__setitem__(key, value))
    monkeypatch.setattr(agent_queue, "ensure_worker", lambda: None)
    api_connections.kept_for_test = kept
    yield api_connections
    del api_connections.kept_for_test


@pytest.fixture
def queue(tmp_path, monkeypatch):
    from lm_optimizer.services import agent_queue

    monkeypatch.setattr(agent_queue, "folder", lambda: tmp_path / "queue")
    monkeypatch.setattr(agent_queue, "ensure_worker", lambda: None)
    return agent_queue


def _online(connections, monkeypatch, **permission):
    from lm_optimizer.services import agent_tools

    connections.add("shop", "https://api.example.com/v1")
    if permission:
        connections.authorize("shop", key=SECRET, **permission)

    async def offered(_engine):
        return [{"id": "big"}], ""

    monkeypatch.setattr(agent_tools, "_models_of", offered)
    return lambda tests: asyncio.run(agent_tools.start_tests("api:shop", ["big"], tests, confirm=True))


def test_an_agent_cannot_start_paid_tests_without_the_user(connections, queue, monkeypatch):
    start = _online(connections, monkeypatch)
    with pytest.raises(ValueError, match="has not allowed"):
        start(["email_write"])
    connections.authorize("shop", key=SECRET, tests_allowed=False, daily_limit=5)
    with pytest.raises(ValueError, match="has not allowed"):
        start(["email_write"])
    assert queue.items() == []


def test_the_daily_limit_counts_waiting_tests(connections, queue, monkeypatch):
    start = _online(connections, monkeypatch, tests_allowed=True, daily_limit=2)
    first = start(["email_write", "language_puzzle"])
    with pytest.raises(ValueError, match="2 tests a day"):
        start(["email_write"])
    assert queue.cancel(first["batch"]) == 2
    start(["email_write"])


def test_a_key_never_leaves_and_never_follows_to_another_address(connections):
    connections.add("shop", "https://api.example.com")
    item = connections.authorize("shop", key=SECRET, tests_allowed=True, daily_limit=5)
    assert item.secret() == SECRET
    assert SECRET not in json.dumps(item.public()) + repr(item)
    if sys.platform == "win32":
        assert SECRET not in json.dumps(connections.kept_for_test)
    assert connections.add("shop", "https://api.example.com/v1/").secret() == SECRET
    moved = connections.add("shop", "https://other.example.com")
    assert moved.secret() == ""
    assert moved.may_test() is False


@pytest.mark.parametrize(
    "url",
    ["http://api.example.com", "https://user:pw@example.com", "https://example.com?key=1", "ftp://x", ""],
)
def test_unsafe_addresses_are_refused(connections, url):
    with pytest.raises(ValueError):
        connections.add("shop", url)


def test_an_agent_may_only_move_an_engine_on_this_computer(connections):
    from lm_optimizer.services import agent_tools

    with pytest.raises(ValueError, match="this computer"):
        agent_tools.set_engine_address("unsloth", "https://example.com")
    assert agent_tools.set_engine_address("unsloth", "http://127.0.0.1:9999")["url"].endswith(":9999")


def test_the_key_command_needs_a_person(connections):
    from typer.testing import CliRunner

    from lm_optimizer.cli.agent import app

    connections.add("shop", "https://api.example.com")
    result = CliRunner().invoke(app, ["providers", "set", "shop"], input=f"{SECRET}\ny\n5\n")
    assert result.exit_code == 1
    assert connections.get("shop").secret() == ""


def test_an_interrupted_test_runs_again_once_and_a_broken_one_stops_nothing(queue, monkeypatch):
    test = {"engine": "ollama", "model": "m", "task": "email_write", "reasoning": "off"}
    batch = queue.add([test, {**test, "model": "broken"}])
    first = queue.items(batch)[0]
    queue._write({**first, "state": "running", "starts": 1, "started": 1.0})

    def run(item):
        if item["model"] == "broken":
            raise RuntimeError("no such model")
        return {"score": 1.0}

    monkeypatch.setattr(queue, "_run", run)
    queue.work()
    done, failed = queue.items(batch)
    assert (done["state"], done["starts"], done["result"]) == ("done", 2, {"score": 1.0})
    assert failed["state"] == "failed"
    assert "no such model" in failed["error"]
    assert not queue.worker_alive()


def test_groups_leave_out_tests_that_need_other_programs():
    from lm_optimizer.services.agent_tools import _expand
    from lm_optimizer.services.sandbox_lab import SANDBOX_TASKS

    kinds = {SANDBOX_TASKS[name].kind.value for name in _expand(["all"])}
    assert kinds.isdisjoint({"blender", "cad"})
    assert _expand(["cad_text_plate"]) == ["cad_text_plate"]
    with pytest.raises(ValueError, match="Unknown test"):
        _expand(["nonsense"])


def test_claude_desktop_settings_keep_everything_else(tmp_path, monkeypatch):
    from lm_optimizer.services import agent_connect

    path = tmp_path / "Claude" / "claude_desktop_config.json"
    path.parent.mkdir()
    before = {"theme": "dark", "mcpServers": {"other": {"command": "x"}}}
    path.write_text(json.dumps(before), encoding="utf-8")
    monkeypatch.setattr(agent_connect, "claude_desktop_file", lambda: path)
    agent_connect.connect("claude-desktop")
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after["theme"] == "dark"
    assert after["mcpServers"]["other"] == {"command": "x"}
    assert after["mcpServers"]["llmoptimiser"]["args"][-2:] == ["agent", "mcp"]
    [copy] = path.parent.glob(path.name + ".bak-llmoptimiser-*")
    assert json.loads(copy.read_text(encoding="utf-8")) == before

    agent_connect.disconnect("claude-desktop")
    assert json.loads(path.read_text(encoding="utf-8")) == before

    path.write_text("{ broken", encoding="utf-8")
    with pytest.raises(agent_connect.ConnectError, match="not valid JSON"):
        agent_connect.connect("claude-desktop")
    assert path.read_text(encoding="utf-8") == "{ broken"


def test_doctor_prints_only_json_with_real_hardware(tmp_path):
    server = _server(tmp_path / "home", tmp_path)
    done = subprocess.run(
        [sys.executable, "-m", "lm_optimizer", "agent", "doctor"],
        env={**os.environ, **server.env}, cwd=tmp_path, capture_output=True, encoding="utf-8",
        timeout=100, check=True,
    )  # fmt: skip
    data = json.loads(done.stdout)
    assert data["hardware"]["processor"]
    assert data["hardware"]["memory_gb"] > 0
    assert str(tmp_path / "home") in data["data_folder"]
    assert data["ok"] is False
    assert all(row["fix"] for row in data["problems"])
    assert data["next_steps"], "without any engine the agent needs to know what to do"


def test_a_changed_address_is_used_for_the_test_itself(connections, queue, monkeypatch):
    from lm_optimizer.services import agent_tools

    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    agent_tools.set_engine_address("ollama", "http://127.0.0.1:12345")
    seen = {}

    def run(command, **options):
        seen.update(command=command, env=options["env"])
        return subprocess.CompletedProcess(command, 1, "", "stopped here")

    monkeypatch.setattr(queue.subprocess, "run", run)
    monkeypatch.setattr(queue, "_newest_result", lambda *_: None)
    with pytest.raises(RuntimeError, match="stopped here"):
        queue._run(
            {"engine": "ollama", "model": "m", "task": "email_write", "reasoning": "off"}
        )
    assert seen["env"]["OLLAMA_BASE_URL"] == "http://127.0.0.1:12345"
    assert " ".join(seen["command"]).endswith(
        "--backend ollama lab sandbox --task email_write --model m --reasoning off --origin local"
    )


@pytest.fixture
def home(tmp_path, monkeypatch, queue):
    from lm_optimizer.services import agent_setup

    monkeypatch.setattr(agent_setup, "state_root", lambda: tmp_path)
    monkeypatch.setattr(agent_setup, "free_gb", lambda: 100.0)
    return tmp_path


def test_nothing_is_installed_downloaded_or_searched_without_confirm(home, queue, monkeypatch):
    from lm_optimizer.services import agent_setup, agent_tools

    async def offered(_engine):
        return [{"id": "m"}], ""

    monkeypatch.setattr(agent_tools, "_models_of", offered)

    def ask(confirm):
        return [
            agent_setup.install(["ollama"], confirm=confirm),
            agent_setup.download_model("ollama", "qwen3:4b", confirm),
            asyncio.run(agent_setup.find_best_settings("ollama", "m", confirm=confirm)),
        ]

    assert all(answer["dry_run"] for answer in ask(False))
    assert queue.items() == []
    assert all(answer["batch"] for answer in ask(True))
    assert [item["task"] for item in queue.items()] == ["install", "download", "best-settings"]


@pytest.mark.parametrize("name", ["--help", "a b", "../x", "x;y", "http://example.com/m", "example.com/a/b", "10.0.0.1:80/a/b", ""])
def test_a_model_name_cannot_become_an_option_or_a_command(home, name):
    from lm_optimizer.services import agent_setup

    with pytest.raises(ValueError, match="not a model name"):
        agent_setup.download_model("ollama", name, confirm=True)


def test_an_agent_cannot_install_anything_outside_the_list(home, queue):
    from lm_optimizer.services import agent_setup

    for name in ("evil", "llmoptimiser"):
        with pytest.raises(ValueError):
            agent_setup.install([name], confirm=True)
    with pytest.raises(ValueError, match="free"):
        agent_setup.free_gb = lambda: 1.0
        agent_setup.download_model("ollama", "qwen3:4b", confirm=True)
    assert queue.items() == []


def test_paid_tests_need_the_permission_and_a_confirmation(connections, queue, monkeypatch):
    from lm_optimizer.services import agent_tools

    _online(connections, monkeypatch, tests_allowed=True, daily_limit=5)

    def start(**more):
        return asyncio.run(agent_tools.start_tests("api:shop", ["big"], ["email_write"], **more))

    assert start()["dry_run"] is True
    assert queue.items() == []
    assert start(confirm=True)["batch"]


def test_the_queue_runs_installs_and_reports_a_failure(home, queue, monkeypatch):
    from lm_optimizer.services import agent_setup

    state = {"status": "completed", "message": "Ollama is ready."}
    monkeypatch.setattr(agent_setup.components, "start_job", lambda *_: None)
    monkeypatch.setattr(agent_setup.components, "current_job", lambda: state)
    batch = agent_setup.install(["ollama"], confirm=True)["batch"]
    queue.work()
    assert queue.items(batch)[0]["result"] == {"message": "Ollama is ready."}
    state.update(status="failed", message="No network.")
    batch = agent_setup.install(["ollama"], confirm=True)["batch"]
    queue.work()
    assert "No network" in queue.items(batch)[0]["error"]


def test_every_change_is_recorded_without_secrets(home, connections):
    from lm_optimizer.mcp_server import build

    server = build()
    arguments = {"name": "shop", "url": f"https://user:{SECRET}@example.com/v1?key={SECRET}"}
    with pytest.raises(Exception, match="address"):
        asyncio.run(server.call_tool("add_api_connection", arguments))
    asyncio.run(server.call_tool("list_tests", {}))
    text = (home / "data" / "agent-audit.log").read_text(encoding="utf-8")
    [line] = [json.loads(row) for row in text.splitlines()]
    assert (line["tool"], line["result"]) == ("add_api_connection", "refused: ConnectionProblem")
    assert line["arguments"]["url"] == "https://example.com/v1"
    assert SECRET not in text


@pytest.mark.parametrize("program", ["cursor", "windsurf"])
def test_other_programs_are_connected_and_disconnected(tmp_path, monkeypatch, program):
    from lm_optimizer.services import agent_connect

    monkeypatch.setattr(agent_connect.Path, "home", lambda: tmp_path)
    path = agent_connect.settings_file(program)
    agent_connect.connect(program)
    assert "llmoptimiser" in json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    agent_connect.disconnect(program)
    assert json.loads(path.read_text(encoding="utf-8")) == {"mcpServers": {}}


def test_integrate_changes_nothing_without_write(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from lm_optimizer.cli.agent import app
    from lm_optimizer.services import agent_connect

    monkeypatch.setattr(agent_connect.Path, "home", lambda: tmp_path)
    result = CliRunner().invoke(app, ["integrate", "cursor"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["dry_run"] is True
    assert not (tmp_path / ".cursor").exists()


def test_the_http_mode_needs_the_token_and_a_local_caller():
    from starlette.testclient import TestClient

    from lm_optimizer.mcp_server import http_app

    hello = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }  # fmt: skip
    good = {
        "Authorization": "Bearer right", "Accept": "application/json, text/event-stream",
        "Host": "127.0.0.1:8791",
    }  # fmt: skip
    with TestClient(http_app("right")) as web:
        def status(**changes):
            return web.post("/mcp", json=hello, headers={**good, **changes}).status_code

        assert status() == 200
        assert status(Authorization="Bearer wrong") == 401
        assert status(Authorization="") == 401
        assert status(Host="evil.example") == 421
        assert status(Origin="https://evil.example") == 403


def test_batches_added_in_the_same_moment_keep_their_order(queue, monkeypatch):
    monkeypatch.setattr(queue.time, "time", lambda: 1_800_000_000.0)
    added = [queue.add([{"task": "install"}]) for _ in range(12)]
    assert [item["batch"] for item in queue.items()] == added


def test_blender_on_a_mac_is_found_without_searching_other_apps(tmp_path, monkeypatch):
    from lm_optimizer.services import blender_locate, component_paths

    for name in ("BLENDER_PATH", "BLENDER_EXE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(component_paths, "configured_path", lambda _name: None)
    monkeypatch.setattr(blender_locate, "which", lambda _name: None)
    monkeypatch.setattr(blender_locate, "_INSTALL_ROOTS", ())
    monkeypatch.setattr(blender_locate, "_MAC_APPLICATIONS", (tmp_path,))
    monkeypatch.setattr(blender_locate.sys, "platform", "darwin")
    other = tmp_path / "Xcode.app" / "Contents" / "MacOS" / "Blender"
    other.parent.mkdir(parents=True)
    other.touch()
    assert blender_locate.find_blender() is None
    blender = tmp_path / "Blender 5.3.app" / "Contents" / "MacOS" / "Blender"
    blender.parent.mkdir(parents=True)
    blender.touch()
    assert blender_locate.find_blender() == str(blender)
