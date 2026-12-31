"""Known inference engines and their default endpoints.

Every engine listed here speaks the OpenAI-compatible HTTP API
(``/v1/models``, ``/v1/chat/completions``), so one client
(``lm_optimizer.backends.openai_compat``) covers them all. A preset only says
how the engine is reached by default and what family it belongs to; any of
them can be pointed elsewhere with ``--base-url``.

Engines with an empty ``default_url`` (the Strata family) have no documented
default port - pass ``--base-url`` when using them.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EnginePreset:
    """One OpenAI-compatible inference engine."""

    key: str
    label: str
    default_url: str
    family: str
    note: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)


ENGINE_PRESETS: dict[str, EnginePreset] = {
    preset.key: preset
    for preset in (
        EnginePreset(
            key="strata",
            label="Strata",
            default_url="",
            family="strata",
            note="Strata engine; no documented default port - pass --base-url",
        ),
        EnginePreset(
            key="polystrata",
            label="PolyStrata",
            default_url="",
            family="strata",
            note="Strata family installer for MoE models; pass --base-url",
        ),
        EnginePreset(
            key="basalt",
            label="Basalt",
            default_url="",
            family="strata",
            note="Strata family; pass --base-url",
        ),
        EnginePreset(
            key="maya",
            label="Maya",
            default_url="",
            family="strata",
            note="Strata family; pass --base-url",
        ),
        EnginePreset(
            key="mote",
            label="mote",
            default_url="http://127.0.0.1:8090",
            family="llama.cpp",
            note="A76-tuned llama.cpp + MTP draft head (Raspberry Pi 5)",
        ),
        EnginePreset(
            key="ik-llama",
            label="ik_llama.cpp",
            default_url="http://127.0.0.1:8092",
            family="llama.cpp",
            note="CPU-optimised llama.cpp fork; needs --jinja for chat templates",
        ),
        EnginePreset(
            key="litert",
            label="LiteRT-LM",
            default_url="http://127.0.0.1:9379",
            family="litert",
            note="litert lm serve (OpenAI-compatible)",
        ),
        EnginePreset(
            key="colibri",
            label="Colibri",
            default_url="http://127.0.0.1:8000",
            family="colibri",
            note="openai_server.py; needs a Colibri model directory",
        ),
        EnginePreset(
            key="openset",
            label="openset-llm",
            default_url="http://127.0.0.1:8080",
            family="openset",
            note="openset-llm fork (ternary models); serve --no-webui",
        ),
        EnginePreset(
            key="vllm",
            label="vLLM",
            default_url="http://127.0.0.1:8000",
            family="vllm",
            note="vLLM OpenAI server (default port 8000)",
        ),
        EnginePreset(
            key="sglang",
            label="SGLang",
            default_url="http://127.0.0.1:30000",
            family="sglang",
            note="SGLang OpenAI server (default port 30000)",
        ),
        EnginePreset(
            key="api",
            label="API connection",
            default_url="",
            family="api",
            note="Named server from `agent providers add`; choose it with API_CONNECTION",
        ),
    )
}

#: Every engine above is driven through the generic OpenAI-compatible client.
OPENAI_COMPAT_ENGINES: frozenset[str] = frozenset(ENGINE_PRESETS)

#: Backends the optimiser already knew before the engine registry.
LEGACY_BACKENDS: tuple[str, ...] = (
    "lm-studio",
    "ollama",
    "llama-cpp",
    "unsloth",
    "unsloth-managed",
)

#: Every value accepted by ``--backend`` / ``Settings.backend``.
ALL_BACKENDS: tuple[str, ...] = LEGACY_BACKENDS + tuple(
    key for key in ENGINE_PRESETS if key not in LEGACY_BACKENDS
)


def get_engine_preset(key: str) -> EnginePreset:
    """The preset for ``key``, or a ValueError naming the valid engines."""
    normalized = (key or "").strip().lower()
    try:
        return ENGINE_PRESETS[normalized]
    except KeyError:
        raise ValueError(
            f"Unknown engine {key!r}. Expected one of: {', '.join(ALL_BACKENDS)}"
        ) from None
