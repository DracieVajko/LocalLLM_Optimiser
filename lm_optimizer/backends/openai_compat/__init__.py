"""OpenAI-compatible backend: one client for every engine in the registry."""

from lm_optimizer.backends.openai_compat.client import (
    OpenAICompatCapabilities,
    OpenAICompatClient,
)

__all__ = ["OpenAICompatCapabilities", "OpenAICompatClient"]
