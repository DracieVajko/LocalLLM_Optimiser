"""Configuration management for LLMOptimiser."""

from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from lm_optimizer.engines import ALL_BACKENDS
from lm_optimizer.paths import custom_home, data_default, is_frozen, state_root


#: The optional settings file. Every section reads it, not only ``Config``:
#: a nested section does not inherit the file from its parent.
ENV_FILE = str(state_root() / ".env") if custom_home() or is_frozen() else ".env"


def _section(prefix: str) -> SettingsConfigDict:
    return SettingsConfigDict(
        env_prefix=prefix, env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )


class HardwareConfig(BaseSettings):
    """Hardware configuration with auto-detection support."""

    model_config = _section("HW_")

    gpu_vram_gb: float | None = Field(
        default=None, description="GPU VRAM in GB (auto-detected if not set)"
    )
    system_ram_gb: float | None = Field(
        default=None, description="System RAM in GB (auto-detected if not set)"
    )
    gpu_name: str | None = Field(default=None, description="GPU name (auto-detected if not set)")
    gpu_count: int = Field(default=1, description="Number of GPUs")


class LMStudioConfig(BaseSettings):
    """LM Studio connection configuration."""

    model_config = _section("LM_STUDIO_")

    base_url: str = Field(default="http://127.0.0.1:1234", description="LM Studio API base URL")
    api_version: str | None = Field(default=None, description="API version (auto-detected)")
    timeout: float = Field(default=120.0, description="Request timeout in seconds")
    chat_timeout_max: float = Field(
        default=3600.0,
        description=(
            "Hard ceiling for a single chat generation in seconds. The per-call "
            "timeout scales with max_output_tokens to allow slow models, but a "
            "stalled engine must not block a run indefinitely."
        ),
    )
    max_retries: int = Field(default=3, description="Maximum connection retries")
    retry_delay: float = Field(default=2.0, description="Delay between retries in seconds")

    @field_validator("base_url", mode="before")
    @classmethod
    def validate_url(cls, v: str) -> str:
        """Validate LM Studio URL is http(s) and not empty."""
        if not v or not isinstance(v, str):
            raise ValueError("LM Studio URL must be a non-empty string")
        v = v.strip().rstrip("/")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("LM Studio URL must start with http:// or https://")
        return v


class AssistantConfig(BaseSettings):
    """Optional external assistant endpoint (e.g., local LM Studio or external service)."""

    model_config = _section("LM_OPTIMIZER_")

    assistant_url: str | None = Field(
        default=None, description="Optional assistant endpoint URL"
    )
    assistant_key: str | None = Field(
        default=None, description="Optional assistant API key (from .env only)"
    )


class OptimizationConfig(BaseSettings):
    """Optimization behavior configuration."""

    model_config = _section("OPT_")

    default_profile: Literal["speed", "balanced", "context", "quality", "custom"] = Field(
        default="balanced", description="Default optimization profile"
    )
    minimum_quality_score: float = Field(
        default=0.97, ge=0.0, le=1.0, description="Minimum quality threshold (0-1)"
    )
    benchmark_runs: int = Field(
        default=3, ge=1, le=10, description="Number of measured benchmark runs"
    )
    validation_runs: int = Field(
        default=5, ge=1, le=10, description="Most repeats used to confirm the winner"
    )
    warmup_runs: int = Field(
        default=1, ge=0, le=5, description="Number of warmup runs before measurement"
    )

    benchmark_timeout: float = Field(
        default=300.0, description="Total benchmark timeout in seconds"
    )
    load_model_timeout: float = Field(default=60.0, description="Model load timeout in seconds")
    generation_timeout: float = Field(
        default=120.0, description="Single generation timeout in seconds"
    )


class StorageConfig(BaseSettings):
    """Storage paths configuration."""

    model_config = _section("STORAGE_")

    results_dir: Path = Field(
        default_factory=lambda: data_default("reports"), description="Benchmark results directory"
    )
    profiles_dir: Path = Field(
        default_factory=lambda: data_default("presets"), description="Optimized profiles directory"
    )
    logs_dir: Path = Field(default_factory=lambda: data_default("logs"), description="Log files directory")
    config_dir: Path = Field(
        default_factory=lambda: data_default(), description="Configuration and database directory"
    )
    database_path: Path = Field(
        default_factory=lambda: data_default("optimizer.db"), description="SQLite database path"
    )

    @field_validator(
        "results_dir", "profiles_dir", "logs_dir", "config_dir", "database_path", mode="before"
    )
    @classmethod
    def resolve_path(cls, v: str | Path) -> Path:
        return Path(v).resolve()


class LoggingConfig(BaseSettings):
    """Logging configuration."""

    model_config = _section("LOG_")

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(default="INFO")
    format: Literal["json", "text"] = Field(default="json")


class WebUIConfig(BaseSettings):
    """Web UI configuration."""

    model_config = _section("WEB_UI_")

    enabled: bool = Field(default=True, description="Enable web UI")
    host: str = Field(default="127.0.0.1", description="Web UI host")
    port: int = Field(default=8080, description="Web UI port")


class SafetyConfig(BaseSettings):
    """Safety and recovery configuration."""

    model_config = _section("SAFETY_")

    auto_unload_between_tests: bool = Field(
        default=True, description="Unload model between configuration tests"
    )
    force_unload_on_error: bool = Field(default=True, description="Force unload on any error")
    checkpoint_interval: int = Field(
        default=5, description="Save checkpoint every N configurations"
    )


class ModelGateConfig(BaseSettings):
    """Cross-backend model slot policy (LM Studio, Ollama, llama.cpp).

    The gate never unloads a model it did not load. When every slot is busy
    it waits and re-checks instead of failing the job, then tries fallbacks
    only after the timeout.
    """

    model_config = _section("MODEL_GATE_")

    enabled: bool = Field(
        default=True, description="Check loaded models before loading another one"
    )
    max_loaded_models: int = Field(
        default=1,
        ge=1,
        description="Maximum models loaded across backends, including ours",
    )
    wait_timeout_s: float = Field(
        default=3600.0,
        ge=0.0,
        description="How long to wait for a free slot before trying fallbacks",
    )
    poll_interval_s: float = Field(
        default=180.0,
        gt=0.0,
        description="How often to re-check while waiting for a slot",
    )
    fallback_models: str = Field(
        default="",
        description="Comma-separated model ids tried after the wait timeout",
    )
    probe_timeout_s: float = Field(
        default=2.0,
        gt=0.0,
        description="Per-backend HTTP probe timeout",
    )

    def fallbacks(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]


class WatchdogConfig(BaseSettings):
    """Configurable watchdog for LLM model loading priority.

    Priority mode: our automated task owns the GPU and evicts foreign models.
    Non-priority mode: yield to user/3rd-party models, wait, then resume.
    """

    model_config = _section("WATCHDOG_")

    enabled: bool = Field(default=True, description="Enable the watchdog")
    priority: bool = Field(
        default=False,
        description="True = our task has priority (evict others); False = yield to others",
    )
    poll_interval_s: float = Field(default=5.0, gt=0.0, description="Poll interval")
    wait_timeout_s: float = Field(
        default=3600.0, ge=0.0, description="Max wait for a free slot before fallback"
    )
    fallback_to_api: bool = Field(
        default=True, description="Fall back to API after timeout"
    )


class Config(BaseSettings):
    """Main application configuration."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    hardware: HardwareConfig = Field(default_factory=HardwareConfig)
    lm_studio: LMStudioConfig = Field(default_factory=LMStudioConfig)
    optimization: OptimizationConfig = Field(default_factory=OptimizationConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    web_ui: WebUIConfig = Field(default_factory=WebUIConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    model_gate: ModelGateConfig = Field(default_factory=ModelGateConfig)
    watchdog: WatchdogConfig = Field(default_factory=WatchdogConfig)

    backend: str = Field(
        default="lm-studio",
        description=(
            "Inference backend: an engine name from lm_optimizer.engines "
            "(strata, mote, ik-llama, litert, colibri, openset, vllm, sglang, ...) "
            "or lm-studio/ollama/llama-cpp/unsloth/unsloth-managed"
        ),
    )
    ollama_base_url: str = Field(
        default="http://127.0.0.1:11434", description="Ollama API base URL"
    )
    llamacpp_base_url: str = Field(
        default="http://127.0.0.1:8080", description="llama.cpp server base URL (phase 2)"
    )
    unsloth_base_url: str = Field(
        default="http://127.0.0.1:8888", description="Unsloth Desktop API base URL"
    )
    # Generic control over the OpenAI-compatible engines (see lm_optimizer.engines):
    # a server command template with a {model} placeholder, extra CLI flags and
    # extra request-body fields. Set as JSON in the environment, e.g.
    #   ENGINE_COMMAND='["/home/me/pi-engine.sh","ik"]'
    #   ENGINE_EXTRA_ARGS='["--threads","4"]'
    #   ENGINE_EXTRA_BODY='{"chat_template_kwargs":{"enable_thinking":false}}'
    engine_command: list[str] = Field(default_factory=list)
    engine_extra_args: list[str] = Field(default_factory=list)
    engine_extra_body: dict[str, Any] = Field(default_factory=dict)
    #: Override the selected engine's default endpoint, e.g.
    #: http://100.109.224.38:8020 for a Raspberry Pi server. Root URL (no /v1).
    engine_base_url: str = Field(default="")
    #: Name of the saved connection that backend ``api`` uses (API_CONNECTION).
    api_connection: str = Field(default="")

    @field_validator("engine_base_url", mode="before")
    @classmethod
    def validate_engine_base_url(cls, v: str) -> str:
        """Empty means 'use the preset default'; otherwise http(s) root URL."""
        if not v:
            return ""
        v = v.strip().rstrip("/")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("Engine base URL must start with http:// or https://")
        return v

    @field_validator(
        "ollama_base_url", "llamacpp_base_url", "unsloth_base_url", mode="before"
    )
    @classmethod
    def validate_backend_url(cls, v: str) -> str:
        """Validate backend URL is http(s) and not empty."""
        if not v or not isinstance(v, str):
            raise ValueError("Backend URL must be a non-empty string")
        v = v.strip().rstrip("/")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("Backend URL must start with http:// or https://")
        return v

    @field_validator("backend", mode="before")
    @classmethod
    def validate_backend_name(cls, v: str) -> str:
        """Validate the backend against the engine registry."""
        normalized = (v or "").strip().lower()
        if normalized not in ALL_BACKENDS:
            raise ValueError(
                f"Unknown backend {v!r}; expected one of: {', '.join(ALL_BACKENDS)}"
            )
        return normalized

    def ensure_directories(self) -> None:
        """Create all configured directories."""
        for dir_path in [
            self.storage.results_dir,
            self.storage.profiles_dir,
            self.storage.logs_dir,
            self.storage.config_dir,
        ]:
            dir_path.mkdir(parents=True, exist_ok=True)
        # Ensure database parent dir exists
        self.storage.database_path.parent.mkdir(parents=True, exist_ok=True)


# Global config instance
config = Config()
config.ensure_directories()
