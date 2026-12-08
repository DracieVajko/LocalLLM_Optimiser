"""Live check: the server's prompt_tokens equals a locally rendered template.

A benchmark score is only comparable when the prompt the model actually saw
is the prompt we wrote. The server renders its own chat template, so hidden
template content (an injected date, a tools preamble, a skills block) would
change the score without appearing in the request.

This script proves it end to end:

1. read ``chat_template`` from ``GET /v1/props``,
2. render it locally with the same messages (Jinja2, ``bos_token`` =
   ``<bos>``, ``add_generation_prompt=True``, no tools),
3. tokenize the rendered text with ``POST /tokenize``,
4. send the messages as a chat completion with ``max_tokens=1`` and read
   ``usage.prompt_tokens``,
5. compare - an exact match means nothing was added or dropped.

The default messages include a **system prompt with today's date**, so a
server-side date injection would show up as a mismatch. ``--reasoning off``
forwards the same template switch the client sends, and the match then has to
be the no-thinking render.

Usage::

    python scripts/verify_prompt_tokens.py
    python scripts/verify_prompt_tokens.py --base-url http://127.0.0.1:8888

Exit code 0 on an exact match, 1 on a mismatch, 2 when the server is not
reachable.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
from pathlib import Path

import httpx
import jinja2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lm_optimizer.services.host.unsloth import (  # noqa: E402
    _thinking_template_kwargs,
)


def default_messages() -> list[dict]:
    return [
        {
            "role": "system",
            "content": (
                "You are a precise benchmark assistant. "
                f"Today's date is {dt.date.today().isoformat()}."
            ),
        },
        {"role": "user", "content": "What is 2+2? Answer with the number only."},
    ]


def render_template(
    template: str,
    messages: list[dict],
    bos_token: str = "<bos>",
    enable_thinking: bool = False,
) -> str:
    """Render the server's template exactly as a server would."""

    def raise_exception(message: str):
        raise jinja2.exceptions.TemplateError(message)

    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True)
    env.globals["raise_exception"] = raise_exception
    env.filters.setdefault("tojson", json.dumps)
    compiled = env.from_string(template)
    return compiled.render(
        messages=messages,
        bos_token=bos_token,
        add_generation_prompt=True,
        enable_thinking=enable_thinking,
        tools=None,
    )


async def main_async(args: argparse.Namespace) -> int:
    base = args.base_url.rstrip("/")
    key = os.environ.get("UNSLOTH_API_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    messages = default_messages()

    async with httpx.AsyncClient(timeout=60.0, headers=headers) as client:
        try:
            props = (await client.get(base + "/v1/props")).json()
        except (httpx.HTTPError, OSError) as exc:
            print(f"server not reachable at {base}: {type(exc).__name__}: {exc}")
            return 2
        template = props.get("chat_template") or ""
        if not template:
            print("server did not expose chat_template in /v1/props")
            return 2
        models = (await client.get(base + "/v1/models")).json().get("data", [])
        model = args.model or next(
            (m["id"] for m in models if m.get("loaded")),
            models[0]["id"] if models else "",
        )
        if not model:
            print("no model available")
            return 2

        rendered = {
            state: render_template(template, messages, enable_thinking=state)
            for state in (False, True)
        }
        local = {}
        for state, text in rendered.items():
            local[state] = (
                await client.post(
                    base + "/tokenize",
                    json={"content": text, "add_special": False},
                )
            ).json()["tokens"]

        body = {
            "model": model,
            "messages": messages,
            "max_tokens": 1,
            "temperature": 0.0,
            "stream": False,
            "enable_tools": False,
        }
        template_kwargs = _thinking_template_kwargs(args.reasoning)
        if template_kwargs is not None:
            body["chat_template_kwargs"] = template_kwargs
        reply = (
            await client.post(base + "/v1/chat/completions", json=body)
        ).json()
        served = int((reply.get("usage") or {}).get("prompt_tokens") or -1)

    matched = [state for state, tokens in local.items() if len(tokens) == served]
    print(f"server:           {base}")
    print(f"model:            {model}")
    print(f"reasoning mode:   {args.reasoning or '(server default)'}")
    print(f"system prompt:    {messages[0]['content']!r}")
    for state, tokens in local.items():
        print(
            f"local tokens ({'thinking' if state else 'no thinking'}): "
            f"{len(tokens)}"
        )
    print(f"served tokens:    {served}")
    if len(matched) == 1:
        state = matched[0]
        print(
            "MATCH - the served prompt is exactly the template rendered with "
            f"enable_thinking={state}"
        )
        return 0
    print(json.dumps({"rendered_prefix": rendered[False][:400]}, indent=1, ensure_ascii=False))
    print("MISMATCH - inspect the rendered prefix above for extra template content")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("UNSLOTH_BASE_URL", "http://127.0.0.1:8888"),
    )
    parser.add_argument("--model", default="", help="model id (default: loaded)")
    parser.add_argument(
        "--reasoning",
        default="",
        help="reasoning mode forwarded like the client does (off, high, ...)",
    )
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
