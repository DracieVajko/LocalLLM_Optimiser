"""Local LM Studio judge for AI compare."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import httpx


@runtime_checkable
class AiJudge(Protocol):
    """A judge callable that completes a prompt with text."""

    async def complete(self, prompt: str) -> str: ...


class LocalAiJudge:
    """Call a local LM Studio model through the OpenAI-compatible endpoint."""

    def __init__(
        self,
        model: str,
        timeout_s: float = 300,
        *,
        base_url: str = "http://127.0.0.1:1234/v1",
    ) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self.client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s)

    async def complete(self, prompt: str) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are an expert model evaluator. Return ONLY valid JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 2048,
            "response_format": {"type": "json_object"},
        }
        try:
            response = await self.client.post("/chat/completions", json=payload)
            if getattr(response, "status_code", None) == 400:
                # Not every server knows this option; the prompt asks for JSON too.
                payload.pop("response_format")
                response = await self.client.post("/chat/completions", json=payload)
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise RuntimeError(f"judge model {self.model!r} unavailable: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"judge model {self.model!r} HTTP {exc.response.status_code}"
            ) from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError(f"judge model {self.model!r} returned invalid response") from exc

    async def close(self) -> None:
        await self.client.aclose()
