"""Managed Unsloth server: launch one headless server per load configuration.

Unsloth Desktop owns the model it serves, so the plain ``unsloth`` provider
cannot apply a load config. Phase B starts a private server instead::

    unsloth run --model <id> --api-only -p <port> --disable-tools -c <ctx> ...

Each candidate configuration gets its own process tree on its own port; the
client stops it after the measurement. This is what makes a real context
ladder and a load-config search possible against Unsloth.

The API key is the same ``UNSLOTH_API_KEY`` the desktop server accepts.
``loaded_config`` is deliberately None: the flags were passed, but Unsloth's
memory fit can still clamp the served context, so the applied config stays
UNKNOWN instead of claiming a MATCH.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import time
from pathlib import Path

import httpx

from lm_optimizer.paths import which
from lm_optimizer.logging_config import get_logger
from lm_optimizer.services.best_effort import log_best_effort
from lm_optimizer.services.host.lm_studio import LoadModelResult
from lm_optimizer.services.host.unsloth import UNSLOTH_DEFAULT_URL, UnslothClient

logger = get_logger(__name__)

#: First port tried for a managed server; a free one is picked from here.
MANAGED_DEFAULT_PORT = 8890
#: Loading a 35B model can take minutes before the API answers - and on a
#: first use it also downloads the GGUF, which is far slower than loading.
MANAGED_START_TIMEOUT_S = 3600.0
PROBE_INTERVAL_S = 2.0


def _free_port(start: int = MANAGED_DEFAULT_PORT) -> int:
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise OSError("no free port for the managed Unsloth server")


def server_command(
    model: str,
    port: int,
    config,
    cli: str = "unsloth",
    reasoning_budget: int | None = None,
) -> list[str]:
    """Build the ``unsloth run`` command for one load configuration.

    Only levers that reach llama-server are passed; GUI-only settings (KV
    quantization, threads) stay out, exactly like the LM Studio path.

    ``reasoning_budget`` is llama-server's native thinking cap (tokens; -1 is
    unlimited, 0 ends thinking immediately). It is the only backend where the
    limit is enforced by the server instead of the client.
    """
    command = [
        cli,
        "run",
        "--model",
        model,
        "--api-only",
        "-p",
        str(port),
        "--disable-tools",
    ]
    if config.context_length:
        command += ["-c", str(config.context_length)]
    if getattr(config, "parallel", None):
        command += ["-np", str(config.parallel)]
    if getattr(config, "eval_batch_size", None):
        command += ["-b", str(config.eval_batch_size)]
    if getattr(config, "physical_batch_size", None):
        command += ["-ub", str(config.physical_batch_size)]
    if getattr(config, "flash_attention", None) is not None:
        command += ["-fa", "on" if config.flash_attention else "off"]
    if reasoning_budget is not None:
        command += ["--reasoning-budget", str(int(reasoning_budget))]
    return command


def reasoning_budget_from_env() -> int | None:
    """Native thinking cap from ``UNSLOTH_REASONING_BUDGET`` (None = unset).

    An environment variable keeps this opt-in: the cap is a llama-server
    launch flag, so it applies to the whole loaded model, not one request.
    """
    raw = (os.environ.get("UNSLOTH_REASONING_BUDGET") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


class UnslothManagedClient(UnslothClient):
    """Unsloth client that owns a headless server per load configuration."""

    backend_name = "unsloth-managed"
    #: It can start and stop its own server, so the empty-host guard applies.
    owns_model_loading = False

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        cli: str = "unsloth",
        start_timeout_s: float = MANAGED_START_TIMEOUT_S,
        probe_interval_s: float = PROBE_INTERVAL_S,
        log_dir: Path | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url or UNSLOTH_DEFAULT_URL,
            api_key=api_key,
            timeout=timeout,
            transport=transport,
        )
        self.cli = cli
        self.start_timeout_s = start_timeout_s
        self.probe_interval_s = probe_interval_s
        self.log_dir = log_dir or Path("results") / "logs"
        self._proc: subprocess.Popen | None = None
        self._log_handle = None
        self._managed_model = ""
        self._managed_port: int | None = None
        #: Exact command of the last managed server, for the run manifest.
        self.launch_command: list[str] = []
        self.manifest_path: Path | None = None

    async def connect(self, echo_probe: bool = True) -> None:
        """No server is required up front: one starts per load."""
        self._ensure_client()
        self._connected = True

    def _set_base_url(self, url: str) -> None:
        if self._client is not None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
        self.base_url = url.rstrip("/")
        self._client = None  # rebuilt against the new port

    async def _wait_ready(self, port: int, deadline: float) -> str | None:
        """Wait until one model reports ``loaded``; return its served id.

        The front proxy lists every local model and answers 200 before
        llama-server finishes loading, so only ``loaded: true`` means the
        server can chat - and only that id is valid for requests.
        """
        url = f"http://127.0.0.1:{port}/v1/models"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                return None
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(url, headers=headers)
                if response.status_code == 200:
                    payload = response.json()
                    items = payload.get("data") if isinstance(payload, dict) else None
                    loaded = [
                        str(item.get("id"))
                        for item in (items or [])
                        if isinstance(item, dict)
                        and item.get("loaded") is True
                        and item.get("id")
                    ]
                    if loaded:
                        return loaded[0]
            except Exception:  # noqa: BLE001 - not up yet
                pass
            await asyncio.sleep(self.probe_interval_s)
        return None

    def _log_tail(self, limit: int = 400) -> str:
        try:
            text = (self._log_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:].replace("\n", " ")

    async def load_model(self, model_id: str, load_config) -> LoadModelResult:
        """Start a private server with the requested flags and wait for it."""
        if self._proc is not None and self._proc.poll() is None:
            if self._managed_model == model_id:
                return LoadModelResult(
                    success=True, identifier=model_id, loaded_config=None
                )
            await self.unload_model()

        port = _free_port()
        command = server_command(
            model_id,
            port,
            load_config,
            cli=self.cli,
            reasoning_budget=reasoning_budget_from_env(),
        )
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = self.log_dir / f"unsloth-managed-{port}-{int(time.time())}.log"
        self._log_handle = self._log_path.open("w", encoding="utf-8", errors="replace")
        logger.info("Starting managed Unsloth server", port=port, command=command[:6])
        started = time.monotonic()
        try:
            self._proc = subprocess.Popen(
                command,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            self._log_handle.close()
            self._log_handle = None
            return LoadModelResult(
                success=False, error=f"cannot start unsloth: {exc}"[:200]
            )
        self._managed_model = model_id
        self._managed_port = port
        self._set_base_url(f"http://127.0.0.1:{port}")
        self.launch_command = list(command)
        self.manifest_path = self._log_path.with_suffix(".manifest.json")
        try:
            self.manifest_path.write_text(
                json.dumps(
                    {
                        "backend": "unsloth-managed",
                        "model": model_id,
                        "port": port,
                        "cli": self.cli,
                        "command": command,
                        "tools_enabled": False,
                        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError as exc:
            log_best_effort("could not write the Unsloth launch manifest", exc)
        served = await self._wait_ready(port, started + self.start_timeout_s)
        if not served:
            error = (
                f"managed Unsloth server did not answer on port {port} within "
                f"{self.start_timeout_s:.0f}s: {self._log_tail()}"
            )
            await self.unload_model()
            return LoadModelResult(success=False, error=error[:300])
        # Keep the client's loaded-model snapshot in sync for get_loaded_model.
        try:
            await self.list_models(force_refresh=True)
        except Exception as exc:  # noqa: BLE001 - the id above is already known
            logger.warning("Cannot refresh the managed model list", error=str(exc)[:160])
        logger.info(
            "Managed Unsloth server ready",
            port=port,
            served=served,
            load_s=round(time.monotonic() - started, 1),
        )
        # None means UNKNOWN: the flags were sent, but Unsloth's fit can clamp.
        return LoadModelResult(success=True, identifier=served, loaded_config=None)

    async def unload_model(
        self, model_id: str | None = None, identifier: str | None = None
    ) -> bool:
        """Stop the managed server tree. True when something was stopped."""
        proc = self._proc
        self._proc = None
        self._managed_model = ""
        self._managed_port = None
        if proc is None or proc.poll() is not None:
            if self._log_handle is not None:
                self._log_handle.close()
                self._log_handle = None
            return False
        try:
            if os.name == "nt":
                subprocess.run(
                    [which("taskkill") or "taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    text=True,
                )
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                pass
        finally:
            if self._log_handle is not None:
                self._log_handle.close()
                self._log_handle = None
        logger.info("Managed Unsloth server stopped")
        return True

    async def ensure_unloaded(self, model_id: str) -> bool:
        """Stop any managed server and report the empty state."""
        if self._proc is not None:
            await self.unload_model()
        return self._proc is None

    async def close(self) -> None:
        await self.unload_model()
        await super().close()
