"""Does the Unsloth server inject its skill catalog into API requests?

The same prompt is sent twice to the same model: once with the skills
directory present and once with it temporarily moved aside. The prompt token
counts must be identical - if they differ by the size of the catalog, the
skills are part of every request.

The skills directory is moved, never deleted, and always restored in a
``finally`` block.

Usage::

    python scripts/check_unsloth_skills_in_prompt.py
    python scripts/check_unsloth_skills_in_prompt.py --base-url http://127.0.0.1:8890

Exit code 0 when both requests have the same prompt_tokens, 1 when they
differ, 2 when the server or the skills directory is unavailable.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import uuid
from pathlib import Path

import httpx

DEFAULT_SKILLS = Path(os.environ.get("USERPROFILE", "~")).expanduser() / (
    ".unsloth/llama.cpp/skills"
)

PROMPT = (
    "You are answering a fixed benchmark question. Reply with one word: "
    "what is the capital of Slovakia?"
)


def _prompt_tokens(base: str, model: str, headers: dict[str, str]) -> int:
    with httpx.Client(timeout=180.0, headers=headers) as client:
        reply = client.post(
            base + "/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": PROMPT}],
                "max_tokens": 1,
                "temperature": 0.0,
                "stream": False,
                "enable_tools": False,
            },
        )
        reply.raise_for_status()
        return int((reply.json().get("usage") or {}).get("prompt_tokens") or -1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("UNSLOTH_BASE_URL", "http://127.0.0.1:8888"),
    )
    parser.add_argument("--model", default="", help="model id (default: loaded)")
    parser.add_argument(
        "--skills-dir", default=str(DEFAULT_SKILLS), help="Unsloth skills directory"
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    skills = Path(args.skills_dir)
    key = os.environ.get("UNSLOTH_API_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}

    try:
        with httpx.Client(timeout=20.0, headers=headers) as client:
            models = client.get(base + "/v1/models").json().get("data", [])
    except (httpx.HTTPError, OSError) as exc:
        print(f"server not reachable at {base}: {type(exc).__name__}: {exc}")
        return 2
    model = args.model or next(
        (m["id"] for m in models if m.get("loaded")),
        models[0]["id"] if models else "",
    )
    if not model:
        print("no model available")
        return 2
    if not skills.is_dir():
        print(f"skills directory not found: {skills}")
        return 2

    names = sorted(p.name for p in skills.iterdir())
    print(f"server:  {base}")
    print(f"model:   {model}")
    print(f"skills:  {skills} -> {names}")

    with_skills = _prompt_tokens(base, model, headers)

    backup = skills.with_name(skills.name + ".moved-" + uuid.uuid4().hex[:8])
    moved = False
    try:
        shutil.move(str(skills), str(backup))
        moved = True
        without_skills = _prompt_tokens(base, model, headers)
    finally:
        if moved:
            if skills.exists():
                shutil.rmtree(skills)
            shutil.move(str(backup), str(skills))
        print(f"skills restored: {skills.is_dir()}")

    print(f"prompt_tokens with skills:    {with_skills}")
    print(f"prompt_tokens without skills: {without_skills}")
    if with_skills == without_skills:
        print(
            "MATCH - token-count parity: the catalog is not counted into the "
            "request. (Equal counts alone do not prove equal content; the "
            "content-level proof is scripts/verify_prompt_tokens.py, which "
            "compares against the server's own rendered template.)"
        )
        return 0
    print(f"DIFFERENCE {without_skills - with_skills:+d} tokens - the skills are injected")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
