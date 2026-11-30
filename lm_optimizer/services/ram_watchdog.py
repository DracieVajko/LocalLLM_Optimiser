"""RAM watchdog: unload models when system memory exceeds a threshold.

Runs a daemon thread that polls ``psutil.virtual_memory()``. When usage
crosses the configured threshold the registered callback is invoked once
(typically ``client.unload_all``) and the watchdog stops. Threshold of 0
disables the watchdog entirely.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import psutil


class RamWatchdog:
    def __init__(
        self,
        threshold_pct: float = 0.95,
        enabled: bool = True,
        on_trigger: Optional[Callable[[], None]] = None,
        interval_s: float = 1.0,
    ) -> None:
        self.threshold = max(0.0, min(1.0, float(threshold_pct)))
        self.enabled = bool(enabled) and self.threshold > 0.0
        self.on_trigger = on_trigger
        self.interval = max(0.1, float(interval_s))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.triggered = False
        self.last_pct: float = 0.0

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._stop.clear()
        self.triggered = False
        self._thread = threading.Thread(target=self._run, name="ram-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.last_pct = psutil.virtual_memory().percent / 100.0
                if self.last_pct >= self.threshold:
                    self.triggered = True
                    if self.on_trigger is not None:
                        try:
                            self.on_trigger()
                        except Exception:  # noqa: BLE001 - never crash the watchdog
                            pass
                    break
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(self.interval)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()