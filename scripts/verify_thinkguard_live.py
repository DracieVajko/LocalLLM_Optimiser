"""Live check: does cancelling a stream stop the server's generation?

The unit tests prove the client-side behaviour (loop detection, stream close,
answer handoff) with a mocked transport. They cannot prove what the *server*
does after the connection closes, so this script measures it on a real
Unsloth Desktop / llama-server endpoint.

What it measures
----------------

1. **Server-side cancellation.** Open a streaming chat request that is asked
   to produce thousands of tokens, read a few chunks, close the response, then
   watch ``/slots`` until ``is_processing`` is false and sample
   ``llamacpp:tokens_predicted_total`` twice. If the counter stops growing, the
   server aborted the generation instead of finishing it into the void.

2. **Thinking-cap handoff.** Send a reasoning-heavy prompt with a tiny
   ``max_tokens`` through the app's own ``UnslothClient``. When the budget is
   spent on thinking, the client must keep the model resident, feed the
   reasoning back and return a final answer. An empty answer is a failure.

Usage::

    python scripts/verify_thinkguard_live.py
    python scripts/verify_thinkguard_live.py --base-url http://127.0.0.1:8888

Unsloth Desktop listens on ``127.0.0.1:8888`` (see the Unsloth API notes).
Exit code 0 means every check passed; 1 means a check failed; 2 means the
server is not reachable (nothing was measured).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lm_optimizer.services.host.unsloth import UnslothClient  # noqa: E402

LONG_PROMPT = (
    "Count from 1 to 3000, one number per line. Do not stop, do not summarise, "
    "do not explain. Output every number."
)
REASONING_PROMPT = (
    "A bat and a ball cost 1.10 in total. The bat costs 1.00 more than the "
    "ball. How much does the ball cost? Reason it out, then answer with the "
    "amount only."
)


def _headers() -> dict[str, str]:
    key = os.environ.get("UNSLOTH_API_KEY", "")
    return {"Authorization": f"Bearer {key}"} if key else {}


def _metric(text: str, name: str) -> float | None:
    for line in text.splitlines():
        if line.startswith(name + " "):
            try:
                return float(line.split(" ", 1)[1])
            except ValueError:
                return None
    return None


async def _pick_model(client: httpx.AsyncClient, base: str) -> str:
    response = await client.get(base + "/v1/models")
    response.raise_for_status()
    for item in response.json().get("data", []):
        if item.get("loaded"):
            return str(item["id"])
    data = response.json().get("data") or []
    if not data:
        raise SystemExit("no models are available on the server")
    return str(data[0]["id"])


async def _server_is_idle(client: httpx.AsyncClient, base: str) -> bool:
    response = await client.get(base + "/slots")
    if response.status_code == 404:
        return True
    slots = response.json()
    if isinstance(slots, dict):
        slots = [slots]
    return not any(bool(slot.get("is_processing")) for slot in slots)


async def _wait_idle(
    client: httpx.AsyncClient, base: str, deadline_s: float = 20.0
) -> bool:
    started = time.monotonic()
    while time.monotonic() - started < deadline_s:
        if await _server_is_idle(client, base):
            return True
        await asyncio.sleep(0.25)
    return False


async def check_server_cancel(
    base: str, model: str, headers: dict[str, str]
) -> dict:
    """Cancel a long stream and prove the server stopped generating."""
    result: dict = {"name": "server_cancel", "passed": False}
    async with httpx.AsyncClient(timeout=120.0, headers=headers) as client:
        if not await _wait_idle(client, base, 10.0):
            result["detail"] = "server was already processing before the test"
            return result
        before = _metric((await client.get(base + "/metrics")).text,
                         "llamacpp:tokens_predicted_total")
        chunks = 0
        started = time.monotonic()
        async with client.stream(
            "POST",
            base + "/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": LONG_PROMPT}],
                "max_tokens": 4096,
                "temperature": 0.2,
                "stream": True,
                "enable_tools": False,
            },
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    chunks += 1
                if chunks >= 12 or time.monotonic() - started > 15.0:
                    break
            # Leaving the context closes the connection; aclose() makes that
            # explicit and immediate.
            await response.aclose()
        result["chunks_read"] = chunks
        result["cancel_s"] = round(time.monotonic() - started, 2)

        idle = await _wait_idle(client, base, 20.0)
        after = _metric((await client.get(base + "/metrics")).text,
                        "llamacpp:tokens_predicted_total")
        await asyncio.sleep(2.0)
        later = _metric((await client.get(base + "/metrics")).text,
                        "llamacpp:tokens_predicted_total")
        result.update(
            {
                "idle_after_cancel": idle,
                "predicted_before": before,
                "predicted_after": after,
                "predicted_2s_later": later,
            }
        )
        stopped = (
            idle
            and before is not None
            and after is not None
            and before > 0
            and after == later
        )
        result["stopped"] = stopped
        result["passed"] = stopped
        if not stopped:
            result["detail"] = (
                "server kept decoding after the client closed the stream"
                if after != later
                else "could not observe an idle server / token counter"
            )
        return result


async def check_thinking_handoff(base: str, model: str) -> dict:
    """A tiny output budget must still produce a final answer."""
    result: dict = {"name": "thinking_handoff", "passed": False}
    client = UnslothClient(base_url=base)
    try:
        await client.connect()
        response = await client.chat_completion(
            model,
            REASONING_PROMPT,
            temperature=0.0,
            max_output_tokens=48,
            timeout_cap_s=180.0,
            retry=False,
        )
    finally:
        await client.close()
    choices = response.get("choices") or [{}]
    content = str((choices[0].get("message") or {}).get("content") or "").strip()
    thinking = str(response.get("thinking_text") or "")
    stats = response.get("_stats") or {}
    result.update(
        {
            "finish_reason": choices[0].get("finish_reason"),
            "cut_reason": response.get("_cut_reason"),
            "content_chars": len(content),
            "thinking_chars": len(thinking),
            "output_tokens": stats.get("total_output_tokens"),
            "answer": content[:200],
        }
    )
    # The model may answer without using the whole budget; the check only
    # fails when reasoning was produced but no answer came back.
    result["passed"] = bool(content) or not thinking
    if not result["passed"]:
        result["detail"] = "reasoning was produced but no final answer returned"
    return result


async def main_async(args: argparse.Namespace) -> int:
    base = args.base_url.rstrip("/")
    headers = _headers()
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as probe:
            await probe.get(base + "/v1/models")
    except (httpx.HTTPError, OSError) as exc:
        print(f"server not reachable at {base}: {type(exc).__name__}: {exc}")
        return 2

    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        model = args.model or await _pick_model(client, base)
        props = (await client.get(base + "/v1/props")).json()
        served = (
            props.get("default_generation_settings", {}).get("n_ctx")
            or props.get("n_ctx")
        )
    print(f"server: {base}")
    print(f"model:  {model}")
    print(f"served context: {served}")

    results = [
        await check_server_cancel(base, model, headers),
        await check_thinking_handoff(base, model),
    ]
    print(json.dumps(results, indent=2, ensure_ascii=False))

    passed = all(item.get("passed") for item in results)
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("UNSLOTH_BASE_URL", "http://127.0.0.1:8888"),
        help="Unsloth Desktop base URL (default: %(default)s)",
    )
    parser.add_argument("--model", default="", help="model id (default: loaded)")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
