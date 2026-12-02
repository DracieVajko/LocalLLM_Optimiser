"""Sandbox context resolution.

A sandbox run may be forced to a different context than the optimizer winner.
The CLI option is called ``--context`` and must be able to lower the context as
well as raise it; previously a lower value was silently ignored.
"""

from lm_optimizer.services.sandbox_lab import (
    MIN_SANDBOX_CONTEXT,
    resolve_sandbox_context,
)


def test_requested_context_can_lower_the_best_context():
    assert resolve_sandbox_context(8192, 4096) == 4096


def test_requested_context_can_raise_the_best_context():
    assert resolve_sandbox_context(4096, 8192) == 8192


def test_requested_context_is_clamped_to_the_minimum():
    assert resolve_sandbox_context(8192, 512) == MIN_SANDBOX_CONTEXT


def test_best_context_is_used_when_nothing_is_requested():
    assert resolve_sandbox_context(8192, None) == 8192


def test_minimum_is_used_when_neither_is_available():
    assert resolve_sandbox_context(None, None) == MIN_SANDBOX_CONTEXT


def test_zero_request_falls_back_to_the_best_context():
    assert resolve_sandbox_context(8192, 0) == 8192
