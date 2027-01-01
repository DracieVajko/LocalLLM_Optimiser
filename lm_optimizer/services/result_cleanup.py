"""Deleting results, and finding results of models that are gone.

Results are deleted only by their ids: the page shows a list, the user confirms
it, and exactly that list is deleted. A model counts as gone only when no file
on the disk fits its name and no running model program offers it. When in
doubt it counts as installed, because deleted results cannot be brought back.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any

PROGRAMS = {
    "lm-studio": "LM Studio",
    "unsloth": "Unsloth",
    "ollama": "Ollama",
    "llama-cpp": "llama.cpp",
}
_MODEL_FILES = (".gguf", ".safetensors")
_ANSWER_S = 4.0


def _words(name: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]+", name.lower())) - {"gguf"}


def _base(model: str) -> str:
    """A model id without the variant that LM Studio adds after ``@``."""
    return model.replace("\\", "/").split("@")[0].strip("/")


def files_on_disk(roots: list[Path] | None = None) -> list[frozenset[str]]:
    """For each model file: all words of its name and of the folders above it."""
    if roots is None:
        from lm_optimizer.services.model_security import _model_search_roots

        roots = _model_search_roots()
    found: set[frozenset[str]] = set()
    seen: set[str] = set()
    for root in roots:
        for folder, folders, files in os.walk(root):
            key = os.path.normcase(os.path.realpath(folder))
            if key in seen:
                folders[:] = []
                continue
            seen.add(key)
            above = Path(folder).relative_to(root).as_posix()
            for name in files:
                # A vision part alone (mmproj) is not a model that can run.
                if name.lower().endswith(_MODEL_FILES) and not name.lower().startswith("mmproj"):
                    found.add(_words(f"{above} {Path(name).stem}"))
    return list(found)


def is_installed(model: str, offered: set[str], files: list[frozenset[str]]) -> bool:
    base = _base(model)
    if {model.lower(), base.lower()} & offered:
        return True
    words = _words(base.split("/")[-1])
    # A name of nothing but "gguf" or signs says nothing: keep its results.
    return not words or any(words <= file for file in files)


async def _offered_by(program: str) -> set[str] | None:
    """Ids a model program offers, or None when it does not answer."""
    from lm_optimizer.api.routes import get_backend_url
    from lm_optimizer.services.backend_factory import create_backend_client

    client = None
    try:
        client = await asyncio.wait_for(
            create_backend_client(program, get_backend_url(program), echo_probe=False), _ANSWER_S
        )
        models = await asyncio.wait_for(client.list_models(), _ANSWER_S)
        return {name.lower() for model in models for name in (model.id, _base(model.id))}
    except Exception:
        return None
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception:  # the answer is already known
                pass


async def models_with_results(names: list[str]) -> dict[str, Any]:
    """Which of these models are still on this computer."""
    answers = await asyncio.gather(*(_offered_by(program) for program in PROGRAMS))
    files = await asyncio.to_thread(files_on_disk)
    offered = {name for answer in answers for name in (answer or ())}
    silent = [PROGRAMS[key] for key, answer in zip(PROGRAMS, answers, strict=True) if answer is None]
    return {
        "models": [
            {"model": name, "installed": is_installed(name, offered, files)}
            for name in sorted(set(names))
        ],
        "silent": silent,
    }
