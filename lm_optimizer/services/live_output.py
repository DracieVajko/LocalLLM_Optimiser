"""Text of a running generation, for whoever is watching it.

A client that streams calls :func:`emit` for every piece; a job that wants the
text wraps its work in :func:`listen`. Nobody listening means nothing happens,
so a measurement outside a watched job is not touched.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

#: More text than this is cut from the start; the saved run keeps all of it.
MAX_CHARS = 200_000

_listener: ContextVar[Callable[[str, str], None] | None] = ContextVar(
    "live_output_listener", default=None
)


def listening() -> bool:
    return _listener.get() is not None


def emit(text: str = "", thinking: str = "") -> None:
    listener = _listener.get()
    if listener is not None and (text or thinking):
        listener(text, thinking)


@contextmanager
def listen(listener: Callable[[str, str], None]) -> Iterator[None]:
    token = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(token)


class LiveRun:
    """What one running test is doing right now. Read from other threads."""

    def __init__(self, job_id: str, task: str, model: str) -> None:
        self.job_id, self.task, self.model = job_id, task, model
        self.started = time.time()
        self.phase = "waiting"
        self.attempt = 0
        self.check = 0
        self.pieces = 0
        self._first: float | None = None
        self._last: float | None = None
        self._output: list[str] = []
        self._thinking: list[str] = []
        self._lock = threading.Lock()

    def begin_attempt(self, attempt: int, check: int = 0) -> None:
        with self._lock:
            self.check = check
            self.attempt, self.phase, self.pieces = attempt, "generating", 0
            self._first = self._last = None
            self._output, self._thinking = [], []

    def add(self, text: str, thinking: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._first = self._first or now
            self._last = now
            self.pieces += 1
            if text:
                self._output.append(text)
            if thinking:
                self._thinking.append(thinking)

    def finish_attempt(self, output: str, thinking: str) -> None:
        """The complete reply; also covers programs that do not stream."""
        with self._lock:
            self.phase = "checking"
            self._output, self._thinking = [output], [thinking]

    def as_dict(self, *, text: bool = True) -> dict[str, Any]:
        with self._lock:
            seconds = (self._last or 0.0) - (self._first or 0.0)
            speed = round((self.pieces - 1) / seconds, 1) if self.pieces > 5 and seconds > 0.5 else None
            answer: dict[str, Any] = {
                "phase": self.phase,
                "attempt": self.attempt,
                "check": self.check,
                "elapsed_s": round(time.time() - self.started, 1),
                # Pieces of a stream are close to tokens, not exactly tokens.
                "pieces": self.pieces,
                "approx_tok_s": speed,
            }
            if text:
                answer["output"] = "".join(self._output)[-MAX_CHARS:]
                answer["thinking"] = "".join(self._thinking)[-MAX_CHARS:]
            return answer
