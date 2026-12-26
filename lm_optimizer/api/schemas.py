"""API schemas for request/response validation."""

from datetime import datetime
from enum import Enum
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProfileWeightsSchema(BaseModel):
    generation_speed: float = 0.0
    prompt_speed: float = 0.0
    ttft: float = 0.0
    quality: float = 0.0
    stability: float = 0.0
    context: float = 0.0
    memory_efficiency: float = 0.0

    @field_validator("*")
    @classmethod
    def validate_range(cls, v: float) -> float:
        if not 0 <= v <= 1:
            raise ValueError("Weight must be between 0 and 1")
        return v


class OptimizationProfileSchema(str, Enum):
    SPEED = "speed"
    BALANCED = "balanced"
    CONTEXT = "context"
    QUALITY = "quality"
    CUSTOM = "custom"


class GPUInfoSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    index: int
    name: str
    vram_gb: float
    vendor: str
    driver_version: str | None = None
    compute_capability: str | None = None
    shared_memory_gb: float | None = None


class HardwareInfoSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    os: str
    cpu_name: str
    cpu_cores_physical: int
    cpu_cores_logical: int
    total_ram_gb: float
    mem_free_gb: float | None = None
    disk_total_gb: float | None = None
    disk_free_gb: float | None = None
    gpu_count: int
    gpus: list[GPUInfoSchema] = []
    cuda_version: str | None = None
    metal_available: bool = False
    vulkan_available: bool = False


class ModelIdentitySchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    architecture: str | None = None
    parameter_count: int | None = None
    quantization: str | None = None
    context_limit: int | None = None
    is_moe: bool = False
    num_experts: int | None = None
    size_bytes: int | None = None
    supports_vision: bool | None = None


class LoadConfigSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    context_length: int | None = None
    flash_attention: bool | None = None
    offload_kv_cache_to_gpu: bool | None = None
    eval_batch_size: int | None = None
    physical_batch_size: int | None = None
    parallel: int | None = None
    context_checkpoints: int | None = None
    reasoning_budget_message: str | None = None
    num_experts: int | None = None
    speculative_draft_max_tokens: int | None = None
    speculative_draft_min_tokens: int | None = None
    speculative_draft_min_continue_probability: float | None = None
    speculative_draft_mtp: bool | None = None
    speculative_draft_simple: bool | None = None
    speculative_draft_model: str | None = None


class AdvancedSettingsSchema(BaseModel):
    min_context: int | None = 2048
    max_context: int | None = 32768
    # Context for the quality suite. Default 8192 keeps the suite affordable;
    # it is independent of max_context (which only caps the search space).
    quality_context: int = Field(default=8192, ge=256)
    custom_contexts: list[int] = []
    min_gpu_ratio: float | None = 0.0
    max_gpu_ratio: float | None = 1.0
    gpu_ratio_step: float | None = 0.1
    test_flash_on: bool = True
    test_flash_off: bool = True
    test_kv_gpu: bool = True
    test_kv_cpu: bool = True
    auto_batch: bool = True
    min_batch: int | None = 64
    max_batch: int | None = 1024
    physical_batches: list[int] | None = None
    parallels: list[int] | None = None
    checkpoints: list[int] | None = None
    enable_rope: bool = False  # Experimental, disabled by default. Must be explicitly enabled.
    enable_rope_scaling: bool | None = None  # alias
    workload_type: str = "interactive"  # interactive | throughput
    style: str = "balanced"  # precise | balanced | creative
    max_tokens_scale: float = Field(default=1.0, ge=0.25, le=4.0)
    min_speed: float = Field(default=0.0, ge=0.0)
    selection_threshold: float = Field(default=0.05, ge=0.0, lt=1.0)
    optimize_context: bool = False  # Phase B opt-in: max-context on frozen winner
    min_context_speed: float = Field(default=1.0, ge=0.0)  # Phase B speed floor
    skip_phases: list[str] = []  # subset of: speed, quality, recovery, validation, context
    warmup_runs: int | None = Field(default=None, ge=0, le=5)  # None = server default
    # Granular test selection (v1.6.x): the same flags the CLI exposes.
    speed_only: bool = False
    quality_only: bool = False
    reasoning_sweep: bool = False
    mtp_test: bool = False
    quality_lab: bool = False
    speed_context: int | None = None

    # --- Speed floor (spec §3) ---
    min_generation_tok_s: float = Field(default=2.0, ge=0.0)
    enforce_min_generation_speed: bool = True

    # --- Preset and stage selection (spec §2, §7) ---
    run_preset: str = "standard"  # quick, standard, thorough, custom
    selected_stages: list[str] = []
    max_speed_probes: int | None = Field(default=None, ge=1)
    max_finalists: int | None = Field(default=None, ge=1)
    benchmark_repetitions: int = Field(default=3, ge=1, le=10)
    validation_repetitions_min: int = Field(default=2, ge=1, le=10)
    validation_repetitions_max: int = Field(default=5, ge=1, le=10)
    recovery_budget: int = Field(default=3, ge=0, le=20)

    # --- Context strategies (spec §5) ---
    context_strategy_modes: list[str] = []

    # --- Final sandbox (spec §6) ---
    final_sandbox_mode: str = "off"  # off, one, all, custom
    final_sandbox_preset_ids: list[str] = []
    final_sandbox_custom_prompts: list[dict] = []
    sandbox_compare_baseline: bool = False

    # --- Scheduled artifact test (fourth option, runs last) ---
    artifact_test_id: str | None = None  # builtin id or "custom:<path.json>"


class OptimizationRequest(BaseModel):
    model_id: str
    profile: OptimizationProfileSchema = OptimizationProfileSchema.BALANCED
    custom_weights: ProfileWeightsSchema | None = None
    quality_threshold: float = Field(default=0.97, ge=0.9, le=1.0)
    advanced_settings: AdvancedSettingsSchema | None = None
    workload_type: str = "interactive"  # interactive | throughput

    # --- Speed floor (spec §3) - top-level for easy access ---
    min_generation_tok_s: float = Field(default=2.0, ge=0.0)
    enforce_min_generation_speed: bool = True

    # --- Preset (spec §2) - top-level for easy access ---
    run_preset: str = "standard"  # quick, standard, thorough, custom


class OptimizationRunResponse(BaseModel):
    id: UUID
    model: ModelIdentitySchema
    hardware: HardwareInfoSchema
    profile: OptimizationProfileSchema
    profile_weights: ProfileWeightsSchema
    quality_threshold: float
    status: str
    stage: str
    search_space: dict
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_seconds: float = 0
    error: str | None = None
    baseline_config_id: UUID | None = None
    baseline_metrics: dict | None = None
    best_config_id: UUID | None = None
    pareto_config_ids: list[UUID] = []
    is_experimental: bool = False
    experimental_reason: str | None = None
    benchmark_params: dict | None = None
    # Phase A/B strategy surface (from benchmark_params["phase_ab"]; defaults
    # keep legacy runs readable).
    phase: str = "speed"
    raw_fastest_config_id: UUID | None = None
    phase_b_enabled: bool = False
    phase_b_result: dict | None = None
    pause: dict | None = None
    config_count: int = 0
    stale: bool = False
    # Winner metrics for history lists (server-computed from the actual
    # validated winner; None when no validated winner exists — never a fake 0).
    best_gen_tok_s: float | None = None
    best_quality: float | None = None
    best_context_length: int | None = None
    has_validated_winner: bool = False
    # Scheduled artifact test summary (None when not requested/run).
    artifact_test: dict | None = None


class StatsResponse(BaseModel):
    """Dashboard quick-stats (documented, tested meanings).

    - models_available: currently installed models eligible for text
      optimization (embedding-only models excluded).
    - models_total: all currently installed models (incl. embeddings).
    - models_embedding_only: installed models that cannot be optimized.
    - inventory_ok: False when the provider inventory could not be read
      (distinguishes "empty" from "error"; never a silent 0).
    - optimized_models: distinct models with a validated best configuration.
    - runs_today: runs created today (machine local day boundary).
    - total_runs: all runs ever recorded.
    """

    models_available: int = 0
    models_total: int = 0
    models_embedding_only: int = 0
    inventory_ok: bool = True
    inventory_error: str | None = None
    optimized_models: int = 0
    runs_today: int = 0
    total_runs: int = 0
    as_of: str


class ConfigurationResultResponse(BaseModel):
    id: UUID
    run_id: UUID
    config: LoadConfigSchema
    context_length: int
    status: str
    metrics: list[dict] = []
    quality: dict | None = None
    stability_score: float = 1.0
    peak_vram_gb: float | None = None
    peak_ram_gb: float | None = None
    error: str | None = None
    # None = scoreless by design (speed probes, quality-failed): listed, never wins.
    score: float | None = None
    score_breakdown: dict | None = None
    generation: dict | None = None
    score_weights: dict | None = None
    tested_at: datetime | None = None
    duration_ms: float = 0.0
    avg_generation_tok_s: float = 0.0
    avg_prompt_tok_s: float = 0.0
    avg_estimated_ttft_ms: float = 0.0
    avg_ttft_ms: float = 0.0  # backward compat alias


class RunProgressResponse(BaseModel):
    run_id: UUID
    stage: str
    progress: int
    configs_tested: int
    configs_total: int
    configs_passed: int
    configs_failed: int
    configs_oom: int
    current_config: LoadConfigSchema | None = None
    current_metrics: dict | None = None
    best_score: float = 0.0
    best_config: LoadConfigSchema | None = None


class PresetSchema(BaseModel):
    id: UUID
    model_id: str
    profile: OptimizationProfileSchema
    name: str | None = None
    config: LoadConfigSchema
    metrics: dict | None = None
    quality: dict | None = None
    run_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    optimizer_version: str


class SettingsSchema(BaseModel):
    lm_studio_url: str = "http://127.0.0.1:1234"
    prism_url: str = "http://127.0.0.1:8101"
    ollama_url: str = "http://127.0.0.1:11434"
    llamacpp_url: str = "http://127.0.0.1:8080"
    unsloth_url: str = "http://127.0.0.1:8888"
    provider_override: str = ""
    api_token: str = ""
    unsloth_api_key: str = ""
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    default_profile: str = "balanced"
    default_quality_threshold: float = 0.97
    default_benchmark_repetitions: int = 3
    default_validation_repetitions: int = 5
    auto_unload_after_tests: bool = True
    ram_watchdog_enabled: bool = True
    min_speed_tok_s: float = Field(default=1.0, ge=0.0, le=100.0)
    # Mirrors sandbox_lab.MAX_OUTPUT_TOKENS_OVERRIDE (asserted by tests): the
    # per-task output cap for sandbox runs, thinking + answer (0 = task budget).
    sandbox_max_output_tokens: int = Field(default=0, ge=0, le=65536)
    vision_model: str = ""
    ram_watchdog_threshold_pct: float = Field(default=0.95, ge=0.5, le=0.99)
    timeout_seconds: int = 300
    gpu_vram_gb: float | None = None
    system_ram_gb: float | None = None
    gpu_name: str | None = None
    #: Read-only: a key is stored. The key itself is never returned.
    unsloth_api_key_set: bool = False


class SettingsUpdate(SettingsSchema):
    """What a client may save. Only the fields it sends are changed.

    The limits live here and not in ``SettingsSchema``, so a value stored by an
    older version can still be shown and corrected.
    """

    web_port: int = Field(default=8080, ge=1024, le=65535)
    default_profile: Literal["speed", "balanced", "context", "quality"] = "balanced"
    default_quality_threshold: float = Field(default=0.97, ge=0.5, le=1.0)
    default_benchmark_repetitions: int = Field(default=3, ge=1, le=10)
    default_validation_repetitions: int = Field(default=5, ge=1, le=10)
    timeout_seconds: int = Field(default=300, ge=10, le=7200)
    gpu_vram_gb: float | None = Field(default=None, gt=0, le=4096)
    system_ram_gb: float | None = Field(default=None, gt=0, le=65536)
    gpu_name: str | None = Field(default=None, max_length=200)
    unsloth_api_key: str = Field(default="", max_length=4096)
    #: Forget the stored key; an empty ``unsloth_api_key`` keeps it.
    clear_unsloth_api_key: bool = False

    @field_validator(
        "lm_studio_url", "prism_url", "ollama_url", "llamacpp_url", "unsloth_url"
    )
    @classmethod
    def _http_address(cls, value: str) -> str:
        address = value.strip().rstrip("/")
        parts = urlsplit(address)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("Enter an address that starts with http:// or https://")
        if parts.username or parts.password:
            raise ValueError("Do not put a password into the address")
        return address


class ApplyConfigRequest(BaseModel):
    model_id: str
    config: LoadConfigSchema


class CompareTestSchema(BaseModel):
    name: str
    prompt: str
    max_tokens: int = 256
    temperature: float = 0.3
    category: str = "custom"


class CompareRequest(BaseModel):
    model_id: str
    config_a: LoadConfigSchema
    config_b: LoadConfigSchema
    tests: list[CompareTestSchema] | None = None
    repetitions: int = Field(default=2, ge=1, le=5)
    context_length: int = Field(default=2048, ge=256, le=131072)


class CompareResponse(BaseModel):
    compare_id: str
    status: str  # running | done | failed
    verdict: str | None = None
    result: dict | None = None
    error: str | None = None


class SandboxKind(str, Enum):
    TEXT = "text"
    HTML = "html"
    SCENE = "scene"


class SandboxRequest(BaseModel):
    model_a: str
    model_b: str
    prompt: str = Field(min_length=1, max_length=8000)
    kind: SandboxKind = SandboxKind.TEXT
    timeout_s: float = Field(default=600, ge=30, le=3600)


class SandboxResponse(BaseModel):
    job_id: str
    status: str  # running | done | failed
    kind: str
    result: dict | None = None
    error: str | None = None


class JudgeBackendSchema(str, Enum):
    LOCAL = "local"
    API = "api"
    HEURISTIC = "heuristic"


class JudgeRequest(BaseModel):
    run_ids: list[str] = Field(default_factory=list)
    config_ids: list[str] | None = None
    model_ids: list[str] | None = None
    use_case: str = "general"
    custom_prompt: str | None = None
    priority: str = "balanced"
    backend: JudgeBackendSchema = JudgeBackendSchema.HEURISTIC
    judge_model: str = "heuristic"
    api_key: str | None = None
    api_base: str | None = None
    top_n_detail: int = 3
    include_reasoning_matrix: bool = True
    fastest_context_preset: bool = False
    wait: bool = False


class AiCompareRequest(BaseModel):
    model_a: str
    model_b: str
    judge_model: str
    scope: str = "tests"
    seed: int = 42


class JudgeVerdictResponse(BaseModel):
    judge_id: str
    status: str  # pending | completed | failed
    verdict: dict | None = None
    error_message: str | None = None
    poll_url: str | None = None


class JudgeHistoryItem(BaseModel):
    id: str
    run_ids: list[str]
    use_case: str
    backend: str
    judge_model: str
    created_at: str
    status: str
    confidence: float | None = None
    overall_winner_model: str | None = None


class RestoreDefaultsRequest(BaseModel):
    model_id: str
    backup: str = "latest"
    dry_run: bool = False


class LMStudioStatusSchema(BaseModel):
    connected: bool
    url: str
    provider: str = "lm-studio"
    loaded_model: ModelIdentitySchema | None = None


class StatusResponse(BaseModel):
    lm_studio: LMStudioStatusSchema
    hardware: HardwareInfoSchema


class ModelsResponse(BaseModel):
    models: list[ModelIdentitySchema]


class RunsResponse(BaseModel):
    runs: list[OptimizationRunResponse]
    skipped: int = 0


class ConfigurationsResponse(BaseModel):
    configurations: list[ConfigurationResultResponse]
    skipped: int = 0


class CheckpointsResponse(BaseModel):
    checkpoints: list[dict[str, Any]]


class PresetsResponse(BaseModel):
    presets: list[PresetSchema]


class SavePresetResponse(BaseModel):
    id: str
    success: bool = True


# A load-config value echoed by LM Studio: a scalar config field or None when
# the server did not report it.
DefaultVerificationValue = int | float | bool | str | None


class DefaultVerificationCheck(BaseModel):
    expected: DefaultVerificationValue
    actual: DefaultVerificationValue
    match: bool


class DefaultVerificationMismatch(BaseModel):
    expected: DefaultVerificationValue
    actual: DefaultVerificationValue


class DefaultVerification(BaseModel):
    """Result of an echo-load verification of saved LM Studio defaults."""

    verified: bool
    checked: dict[str, DefaultVerificationCheck] = Field(default_factory=dict)
    mismatches: dict[str, DefaultVerificationMismatch] = Field(default_factory=dict)
    unverified: list[str] = Field(default_factory=list)
    unloaded: bool = False
    error: str | None = None


class DefaultVerificationSkipped(BaseModel):
    """Verification was intentionally not attempted."""

    skipped: Literal["dry_run", "no_winner"]


class SaveDefaultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    model_id: str
    path: str
    fields: dict[str, Any] = Field(default_factory=dict)
    created: bool = False
    backup_path: str | None = None
    dry_run: bool = False
    verification: DefaultVerification | DefaultVerificationSkipped | None = None
