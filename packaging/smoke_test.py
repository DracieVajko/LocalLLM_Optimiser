"""Start the packaged engine like a new user would: no Python, empty data folder.

    python packaging/smoke_test.py path/to/engine/llmoptimiser-engine[.exe] 1.10.0
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def clean_environment(home: Path) -> dict[str, str]:
    """Only what the operating system itself needs; no PATH to any Python."""
    if sys.platform == "win32":
        root = os.environ["SYSTEMROOT"]
        env = {name: os.environ[name] for name in ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE")}
        env["PATH"] = f"{root}\\System32"
    else:
        env = {"HOME": str(home), "PATH": "/nonexistent"}
    return {**env, "LM_OPTIMIZER_HOME": str(home)}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - fixed local address
        return response.read()


def main() -> None:
    engine, version = Path(sys.argv[1]).resolve(), sys.argv[2]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        home = Path(folder).resolve() / "home"
        home.mkdir()
        env = clean_environment(home)

        helper = Path(folder) / "helper.py"
        helper.write_text("import statistics; print(statistics.mean([1, 3]))", encoding="utf-8")
        output = subprocess.check_output([engine, "-I", helper], env=env, text=True, timeout=60)
        assert output.strip() == "2", output

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        log = (Path(folder) / "engine.log").open("w+", encoding="utf-8")
        process = subprocess.Popen(
            [engine, "web"], cwd=folder, env={**env, "WEB_UI_PORT": str(port)},
            stdout=log, stderr=subprocess.STDOUT,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 90
            while True:
                try:
                    answer = json.loads(fetch(f"{base}/api/version"))
                    break
                except (urllib.error.URLError, ConnectionError, TimeoutError):
                    if process.poll() is not None or time.monotonic() > deadline:
                        log.seek(0)
                        raise SystemExit(f"The engine did not start:\n{log.read()}") from None
                    time.sleep(0.5)
            assert answer == {"app": "llmoptimiser", "version": version, "engine": "bundled"}, answer
            assert b"<html" in fetch(f"{base}/").lower()
            assert json.loads(fetch(f"{base}/api/settings"))["default_profile"]
            bundle = engine.parent / "_internal"
            assert all((bundle / name).is_dir() for name in ("benchmarks", "skills", "prompts"))
            assert (home / "data" / "optimizer.db").is_file()
        finally:
            process.terminate()
            process.wait(timeout=20)
            log.close()
    print(f"OK: {engine.name} {version} works without Python")


if __name__ == "__main__":
    main()
