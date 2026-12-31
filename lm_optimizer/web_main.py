#!/usr/bin/env python3
"""Web UI entry point for LLMOptimiser."""

import os
import threading
import time

import uvicorn

from lm_optimizer.config import config
from lm_optimizer.logging_config import make_output_safe, setup_logging
from lm_optimizer.paths import enter_state_root

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _check_host_exposure() -> None:
    """Refuse a non-loopback bind unless remote mode and a token are set.

    The API has no user login. A non-loopback bind is allowed only with
    ``LM_OPTIMIZER_ALLOW_REMOTE=1`` and ``LM_OPTIMIZER_API_TOKEN``; the token
    middleware then requires the token on every API call from non-loopback
    clients.
    """
    host = config.web_ui.host
    if host in _LOOPBACK_HOSTS:
        return
    if os.environ.get("LM_OPTIMIZER_ALLOW_REMOTE") != "1":
        raise SystemExit(
            f"Refusing to bind the unauthenticated web UI to {host!r}. "
            "Use 127.0.0.1, or set LM_OPTIMIZER_ALLOW_REMOTE=1 to accept the risk."
        )
    if not os.environ.get("LM_OPTIMIZER_API_TOKEN"):
        raise SystemExit(
            "Refusing a remote bind without LM_OPTIMIZER_API_TOKEN. "
            "Set a token so mutating API calls from non-loopback clients are authenticated."
        )


def _exit_with_parent() -> None:
    """Stop when the desktop window that started this engine is gone.

    The window stops its engine on a normal exit. After a crash nobody would,
    and the orphan would keep the port and lock the program files.
    """
    import psutil

    raw = os.environ.get("LM_OPTIMIZER_PARENT_PID", "")
    if not raw.isdigit():
        return
    try:
        parent = psutil.Process(int(raw))
        parent.create_time()  # Pins the identity, so a reused pid is not a match.
    except psutil.Error:
        return

    def watch() -> None:
        while parent.is_running():
            time.sleep(3)
        os._exit(0)

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


def main() -> None:
    """Start the web UI (also used by the ``lm-optimizer-web`` script)."""
    from lm_optimizer.services.saved_settings import apply_saved_settings

    make_output_safe()
    enter_state_root()
    apply_saved_settings()
    _check_host_exposure()
    setup_logging()
    _exit_with_parent()
    from lm_optimizer.api.main import app

    uvicorn.run(
        app,
        host=config.web_ui.host,
        port=config.web_ui.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
