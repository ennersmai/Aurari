"""Application configuration using Pydantic Settings."""

import logging

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# (stack, layer) pairs already warned about an unset per-stack fallback.
_FALLBACK_WARNED: set[tuple[int, str]] = set()


class Settings(BaseSettings):
    """Application settings with environment variable support."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # SurrealDB Configuration
    surreal_url: str = Field(
        default="ws://localhost:8000/rpc",
        validation_alias="SURREAL_URL"
    )
    surreal_user: str = Field(
        default="root",
        validation_alias="SURREAL_USER"
    )
    surreal_pass: str = Field(
        default="root",
        validation_alias="SURREAL_PASS"
    )
    surreal_ns: str = Field(
        default="aura",
        validation_alias="SURREAL_NS"
    )
    surreal_db: str = Field(
        default="main",
        validation_alias="SURREAL_DB"
    )

    # OpenRouter API Configuration
    openrouter_api_key: str = Field(default="")
    openrouter_base_url: str = Field(default="https://openrouter.ai/api/v1")

    # =========================================================================
    # LOCAL LLM (Ollama) Configuration
    # =========================================================================
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        validation_alias="AURA_OLLAMA_URL",
        description="Ollama server URL for local LLM inference",
    )

    # -------------------------------------------------------------------------
    # CONTEXT-MODE INFERENCE ROUTING (Sovereign Orchestrator)
    # -------------------------------------------------------------------------
    local_inference_url: str = Field(
        default="http://127.0.0.1:8000/v1/chat/completions",
        validation_alias="AURA_LOCAL_INFERENCE_URL",
        description="OpenAI-compatible endpoint for private_rp context mode "
                    "(llama.cpp server, text-generation-webui, vLLM, Ollama API, etc.)",
    )
    local_inference_api_key: str = Field(
        default="",
        validation_alias="AURA_LOCAL_INFERENCE_API_KEY",
        description="Optional API key for local inference endpoint (e.g., vLLM auth)",
    )
    local_inference_timeout: float = Field(
        default=300.0,
        validation_alias="AURA_LOCAL_INFERENCE_TIMEOUT",
        description="Timeout in seconds for local inference requests (models can be slow on cold start)",
    )

    local_llm_enabled: bool = Field(
        default=False,
        validation_alias="AURA_LOCAL_LLM_ENABLED",
        description="Master switch: enable local LLM inference via Ollama",
    )
    local_llm_fallback_to_cloud: bool = Field(
        default=True,
        validation_alias="AURA_LOCAL_LLM_FALLBACK_TO_CLOUD",
        description="If local model fails, automatically fall back to cloud",
    )

    # =========================================================================
    # LOCAL TTS (Qwen3-TTS) Configuration
    # =========================================================================
    qwen3_tts_base_url: str = Field(
        default="http://localhost:50000",
        validation_alias="AURA_QWEN3_TTS_URL",
        description="Qwen3-TTS server URL for local TTS with voice cloning and emotional control",
    )
    qwen3_tts_enabled: bool = Field(
        default=True,
        validation_alias="AURA_QWEN3_TTS_ENABLED",
        description="Enable local Qwen3-TTS (voice cloning + emotional control). Auto-detects availability; fallback to Edge-TTS is automatic.",
    )
    qwen3_tts_default_speaker: str = Field(
        default="serena",
        validation_alias="AURA_QWEN3_TTS_SPEAKER",
        description="Default speaker/voice for Qwen3-TTS (serena, vivian, ryan, aiden, ono_anna, sohee, eric, dylan, uncle_fu)",
    )
    qwen3_tts_model_dir: str = Field(
        default="./Qwen3-TTS",
        validation_alias="AURA_QWEN3_TTS_MODEL_DIR",
        description="Path to Qwen3-TTS model directory",
    )
    tts_provider: str = Field(
        default="edge",
        validation_alias="AURA_TTS_PROVIDER",
        description="TTS provider: 'edge' (cloud Edge-TTS), 'qwen3' (local Qwen3-TTS), or 'fishaudio' (local FishAudio)",
    )

    # =========================================================================
    # LOCAL TTS (FishAudio / Fish-Speech) Configuration
    # =========================================================================
    fish_audio_base_url: str = Field(
        default="http://localhost:50001",
        validation_alias="AURA_FISH_AUDIO_URL",
        description="FishAudio server URL for local TTS with voice cloning",
    )
    fish_audio_enabled: bool = Field(
        default=True,
        validation_alias="AURA_FISH_AUDIO_ENABLED",
        description="Enable local FishAudio (voice cloning + multi-speaker). Auto-detects availability; fallback to Edge-TTS is automatic.",
    )
    fish_audio_default_speaker: str = Field(
        default="default",
        validation_alias="AURA_FISH_AUDIO_SPEAKER",
        description="Default speaker/voice for FishAudio",
    )
    fish_audio_model_dir: str = Field(
        default="./FishAudio",
        validation_alias="AURA_FISH_AUDIO_MODEL_DIR",
        description="Path to FishAudio (fish-speech-1.5) model directory",
    )

    # =========================================================================
    # MODEL STACK INDEX — Live-switch between 3 model configurations
    # 0 = Default stack (AURA_L1_MODEL, etc.)
    # 1 = Stack 1 (AURA_L1_MODEL1, etc.)
    # 2 = Stack 2 (AURA_L1_MODEL2, etc.)
    # =========================================================================
    model_stack_index: int = Field(
        default=0,
        validation_alias="AURA_MODEL_STACK_INDEX",
        description="Active model stack: 0 (default), 1 (stack1), 2 (stack2). Hot-swappable at runtime.",
        ge=0,
        le=2,
    )

    # LLM Model Configuration (Hot-Swappable via Environment Variables)
    # --- DEFAULT STACK (index 0) ---
    l1_model: str = Field(
        default="google/gemini-2.0-flash-001",
        validation_alias="AURA_L1_MODEL",
        description="L1 Instinct Layer - Fast responses (<500ms)",
    )
    l1_model_fallback: str | None = Field(
        default=None,
        validation_alias="AURA_L1_MODEL_FALLBACK",
        description="L1 Fallback Model - Used when primary model fails (rate limit/5xx)",
    )
    l2_model: str = Field(
        default="anthropic/claude-3.5-sonnet",
        validation_alias="AURA_L2_MODEL",
        description="L2 Reasoning Layer - Deep analysis (async)",
    )
    l2_model_fallback: str | None = Field(
        default=None,
        validation_alias="AURA_L2_MODEL_FALLBACK",
        description="L2 Fallback Model - Used when primary model fails (rate limit/5xx)",
    )
    l3_model: str = Field(
        default="deepseek/deepseek-chat",
        validation_alias="AURA_L3_MODEL",
        description="L3 Synthesis Layer - Primary response generation",
    )
    l3_model_fallback: str | None = Field(
        default=None,
        validation_alias="AURA_L3_MODEL_FALLBACK",
        description="L3 Fallback Model - Used when primary model fails (rate limit/5xx)",
    )
    l4_model: str = Field(
        default="qwen/qwen-2.5-72b-instruct",
        validation_alias="AURA_L4_MODEL",
        description="L4 Emotion Analysis Layer - Emotion detection from conversation (async).",
    )
    l4_model_fallback: str | None = Field(
        default=None,
        validation_alias="AURA_L4_MODEL_FALLBACK",
        description="L4 Fallback Model - Used when primary model fails (rate limit/5xx)",
    )
    l5_model: str = Field(
        default="google/gemini-2.0-flash-001",
        validation_alias="AURA_L5_MODEL",
        description="L5 Structure Layer - Specialized for JSON extraction, summarization, and structural tasks.",
    )
    l5_model_fallback: str | None = Field(
        default=None,
        validation_alias="AURA_L5_MODEL_FALLBACK",
        description="L5 Fallback Model - Used when primary model fails (rate limit/5xx)",
    )

    # --- PER-STACK FALLBACKS (stack 1 = FALLBACK1, stack 2 = FALLBACK2) ---
    l1_model_fallback1: str | None = Field(
        default=None,
        validation_alias="AURA_L1_MODEL_FALLBACK1",
        description="Stack 1: L1 Fallback Model. Unset: the shared AURA_L1_MODEL_FALLBACK is used (warns once).",
    )
    l1_model_fallback2: str | None = Field(
        default=None,
        validation_alias="AURA_L1_MODEL_FALLBACK2",
        description="Stack 2: L1 Fallback Model. Unset: the shared AURA_L1_MODEL_FALLBACK is used (warns once).",
    )
    l2_model_fallback1: str | None = Field(
        default=None,
        validation_alias="AURA_L2_MODEL_FALLBACK1",
        description="Stack 1: L2 Fallback Model. Unset: the shared AURA_L2_MODEL_FALLBACK is used (warns once).",
    )
    l2_model_fallback2: str | None = Field(
        default=None,
        validation_alias="AURA_L2_MODEL_FALLBACK2",
        description="Stack 2: L2 Fallback Model. Unset: the shared AURA_L2_MODEL_FALLBACK is used (warns once).",
    )
    l3_model_fallback1: str | None = Field(
        default=None,
        validation_alias="AURA_L3_MODEL_FALLBACK1",
        description="Stack 1: L3 Fallback Model. Unset: the shared AURA_L3_MODEL_FALLBACK is used (warns once).",
    )
    l3_model_fallback2: str | None = Field(
        default=None,
        validation_alias="AURA_L3_MODEL_FALLBACK2",
        description="Stack 2: L3 Fallback Model. Unset: the shared AURA_L3_MODEL_FALLBACK is used (warns once).",
    )
    l4_model_fallback1: str | None = Field(
        default=None,
        validation_alias="AURA_L4_MODEL_FALLBACK1",
        description="Stack 1: L4 Fallback Model. Unset: the shared AURA_L4_MODEL_FALLBACK is used (warns once).",
    )
    l4_model_fallback2: str | None = Field(
        default=None,
        validation_alias="AURA_L4_MODEL_FALLBACK2",
        description="Stack 2: L4 Fallback Model. Unset: the shared AURA_L4_MODEL_FALLBACK is used (warns once).",
    )
    l5_model_fallback1: str | None = Field(
        default=None,
        validation_alias="AURA_L5_MODEL_FALLBACK1",
        description="Stack 1: L5 Fallback Model. Unset: the shared AURA_L5_MODEL_FALLBACK is used (warns once).",
    )
    l5_model_fallback2: str | None = Field(
        default=None,
        validation_alias="AURA_L5_MODEL_FALLBACK2",
        description="Stack 2: L5 Fallback Model. Unset: the shared AURA_L5_MODEL_FALLBACK is used (warns once).",
    )

    # --- STACK 1 (MODEL1 suffix) ---
    l1_model1: str = Field(
        default="google/gemini-2.0-flash-001",
        validation_alias="AURA_L1_MODEL1",
        description="Stack 1: L1 Instinct Layer",
    )
    l2_model1: str = Field(
        default="google/gemini-2.0-flash-001",
        validation_alias="AURA_L2_MODEL1",
        description="Stack 1: L2 Reasoning Layer",
    )
    l3_model1: str = Field(
        default="x-ai/grok-4.3",
        validation_alias="AURA_L3_MODEL1",
        description="Stack 1: L3 Synthesis Layer",
    )
    l4_model1: str = Field(
        default="qwen/qwen-2.5-72b-instruct",
        validation_alias="AURA_L4_MODEL1",
        description="Stack 1: L4 Emotion Analysis Layer",
    )
    l5_model1: str = Field(
        default="google/gemini-3.1-flash-lite",
        validation_alias="AURA_L5_MODEL1",
        description="Stack 1: L5 Structure Layer",
    )

    # --- STACK 2 (MODEL2 suffix) ---
    l1_model2: str = Field(
        default="google/gemma-4-26b-a4b-it",
        validation_alias="AURA_L1_MODEL2",
        description="Stack 2: L1 Instinct Layer",
    )
    l2_model2: str = Field(
        default="deepseek/deepseek-v4-pro",
        validation_alias="AURA_L2_MODEL2",
        description="Stack 2: L2 Reasoning Layer",
    )
    l3_model2: str = Field(
        default="google/gemini-3.1-pro-preview",
        validation_alias="AURA_L3_MODEL2",
        description="Stack 2: L3 Synthesis Layer",
    )
    l4_model2: str = Field(
        default="anthropic/claude-haiku-4.5",
        validation_alias="AURA_L4_MODEL2",
        description="Stack 2: L4 Emotion Analysis Layer",
    )
    l5_model2: str = Field(
        default="qwen/qwen3.6-plus",
        validation_alias="AURA_L5_MODEL2",
        description="Stack 2: L5 Structure Layer",
    )

    # --- SWIFT AND SAGE helper models (P2-27, D11) ---
    # Unset: Swift = the stack's L4 model, Sage = the stack's L2 model. Used only by
    # the consult tool; nothing else reads them.
    swift_model: str | None = Field(default=None, validation_alias="AURA_SWIFT_MODEL",
        description="Stack 0: Swift helper model. Unset: the stack's L4 model (D11).")
    swift_model1: str | None = Field(default=None, validation_alias="AURA_SWIFT_MODEL1",
        description="Stack 1: Swift helper model. Unset: the stack's L4 model (D11).")
    swift_model2: str | None = Field(default=None, validation_alias="AURA_SWIFT_MODEL2",
        description="Stack 2: Swift helper model. Unset: the stack's L4 model (D11).")
    sage_model: str | None = Field(default=None, validation_alias="AURA_SAGE_MODEL",
        description="Stack 0: Sage helper model. Unset: the stack's L2 model (D11).")
    sage_model1: str | None = Field(default=None, validation_alias="AURA_SAGE_MODEL1",
        description="Stack 1: Sage helper model. Unset: the stack's L2 model (D11).")
    sage_model2: str | None = Field(default=None, validation_alias="AURA_SAGE_MODEL2",
        description="Stack 2: Sage helper model. Unset: the stack's L2 model (D11).")
    swift_pool: list[str] = Field(default_factory=list, validation_alias="AURA_SWIFT_POOL",
        description="Stack 0: models from different families for consult(diverse=true), as a JSON "
                    "list. Empty: the Swift model only.")
    swift_pool1: list[str] = Field(default_factory=list, validation_alias="AURA_SWIFT_POOL1",
        description="Stack 1: the diverse Swift pool. Empty: the Swift model only.")
    swift_pool2: list[str] = Field(default_factory=list, validation_alias="AURA_SWIFT_POOL2",
        description="Stack 2: the diverse Swift pool. Empty: the Swift model only.")

    # =========================================================================
    # Embeddings Configuration
    # SOVEREIGN-NATIVE: All stacks use local nomic-embed-text-v1.5 (768D).
    # Cloud LLMs must NEVER write to the vector space — SurrealDB schema is
    # locked at 768 dimensions.  Changing these defaults will corrupt the DB.
    # =========================================================================
    embeddings_model: str = Field(
        default="nomic-ai/nomic-embed-text-v1.5",
        validation_alias="AURA_EMBEDDING_MODEL",
        description="Embedding model — sovereign-native local (768D). Do NOT change to a cloud model.",
    )
    embeddings_model1: str = Field(
        default="nomic-ai/nomic-embed-text-v1.5",
        validation_alias="AURA_EMBEDDING_MODEL1",
        description="Stack 1: Embedding model — sovereign-native local (768D).",
    )
    embeddings_model2: str = Field(
        default="nomic-ai/nomic-embed-text-v1.5",
        validation_alias="AURA_EMBEDDING_MODEL2",
        description="Stack 2: Embedding model — sovereign-native local (768D).",
    )
    embeddings_dimension: int = Field(
        default=768,
        validation_alias="AURA_EMBEDDING_DIMENSION",
        description="Embedding vector dimension (768 = nomic-embed-text-v1.5). Locked by SurrealDB schema.",
    )
    embeddings_dimension1: int = Field(
        default=768,
        validation_alias="AURA_EMBEDDING_DIMENSION1",
        description="Stack 1: Embedding vector dimension (768, locked).",
    )
    embeddings_dimension2: int = Field(
        default=768,
        validation_alias="AURA_EMBEDDING_DIMENSION2",
        description="Stack 2: Embedding vector dimension (768, locked).",
    )

    # =========================================================================
    # SGLang Constrained Sampler Configuration
    # Provides radix-attention + constrained output for XML thought clusters.
    # Active only when local_llm_enabled=True AND sglang_enabled=True.
    # =========================================================================
    sglang_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SGLANG_ENABLED",
        description="Enable SGLang constrained sampling for local L1/L3 layers.",
    )
    sglang_url: str = Field(
        default="http://127.0.0.1:30000",
        validation_alias="AURA_SGLANG_URL",
        description="SGLang server URL (default port 30000).",
    )
    sglang_l1_enabled: bool = Field(
        default=True,
        validation_alias="AURA_SGLANG_L1_ENABLED",
        description="Inject SGLang sampling params into L1 (Instinct) calls.",
    )
    sglang_l3_enabled: bool = Field(
        default=True,
        validation_alias="AURA_SGLANG_L3_ENABLED",
        description="Inject SGLang sampling params into L3 (Synthesis) calls.",
    )
    sglang_max_new_tokens: int = Field(
        default=4096,
        validation_alias="AURA_SGLANG_MAX_NEW_TOKENS",
        description="SGLang max_new_tokens sampling parameter.",
    )
    sglang_temperature: float = Field(
        default=0.7,
        validation_alias="AURA_SGLANG_TEMPERATURE",
        description="SGLang temperature sampling parameter.",
    )
    sglang_top_p: float = Field(
        default=0.9,
        validation_alias="AURA_SGLANG_TOP_P",
        description="SGLang top_p sampling parameter.",
    )
    sglang_top_k: int = Field(
        default=50,
        validation_alias="AURA_SGLANG_TOP_K",
        description="SGLang top_k sampling parameter.",
    )
    sglang_repetition_penalty: float = Field(
        default=1.05,
        validation_alias="AURA_SGLANG_REPETITION_PENALTY",
        description="SGLang repetition_penalty to reduce token repetition in long XML outputs.",
    )

    # =========================================================================
    # INFERENCE COCKPIT — Runtime-mutable via POST /system/inference-config
    # All values are hot-swappable without restart.
    # =========================================================================
    inference_temperature: float = Field(
        default=0.7,
        validation_alias="AURA_INFERENCE_TEMPERATURE",
        ge=0.0,
        le=2.0,
        description="Generation temperature (0=deterministic, 1.5=creative). Applied to L1 and L3.",
    )
    inference_top_p: float = Field(
        default=0.9,
        validation_alias="AURA_INFERENCE_TOP_P",
        ge=0.0,
        le=1.0,
        description="Nuclear sampling — tokens outside top-p are discarded.",
    )
    inference_min_p: float = Field(
        default=0.05,
        validation_alias="AURA_INFERENCE_MIN_P",
        ge=0.0,
        le=1.0,
        description="Min-P: minimum probability relative to top token. extra_body for cloud; sampling_params for SGLang.",
    )
    inference_frequency_penalty: float = Field(
        default=0.0,
        validation_alias="AURA_INFERENCE_FREQUENCY_PENALTY",
        ge=-2.0,
        le=2.0,
        description="Penalize tokens proportional to their past frequency.",
    )
    inference_presence_penalty: float = Field(
        default=0.0,
        validation_alias="AURA_INFERENCE_PRESENCE_PENALTY",
        ge=-2.0,
        le=2.0,
        description="Flat penalty for any token that has appeared in the context.",
    )
    inference_context_length: int = Field(
        default=8192,
        validation_alias="AURA_INFERENCE_CONTEXT_LENGTH",
        ge=2048,
        le=131072,
        description="Max context window in tokens. Enforced during prompt assembly (3090 VRAM safeguard).",
    )
    inference_max_tokens: int = Field(
        default=2048,
        validation_alias="AURA_INFERENCE_MAX_TOKENS",
        ge=256,
        le=32768,
        description="Max new tokens to generate per L3 response.",
    )
    l3_native_tools: bool = Field(
        default=False,
        validation_alias="AURA_L3_NATIVE_TOOLS",
        description="Offer L3 tools through the model API's native tools parameter (W2-36). Off unless the model supports tools.",
    )

    # =========================================================================
    # LAYER ENABLE / DISABLE — Per-layer cognitive bypass
    # Enables running a single 24B on L3 only, or any custom layer mix.
    # =========================================================================
    layer_l1_enabled: bool = Field(
        default=True,
        validation_alias="AURA_LAYER_L1_ENABLED",
        description="L1 Instinct: intent classification & vector routing. Disable → all input routed as CHAT to L3.",
    )
    layer_l2_enabled: bool = Field(
        default=True,
        validation_alias="AURA_LAYER_L2_ENABLED",
        description="L2 Reasoning: async deep analysis & insight extraction. Disable → skips silently.",
    )
    layer_l3_enabled: bool = Field(
        default=True,
        validation_alias="AURA_LAYER_L3_ENABLED",
        description="L3 Synthesis: primary response generation. Disable → L1 cold-start reply used as fallback.",
    )
    layer_l4_enabled: bool = Field(
        default=True,
        validation_alias="AURA_LAYER_L4_ENABLED",
        description="L4 Emotion: post-response emotion delta analysis. Disable → skips silently.",
    )
    layer_l5_enabled: bool = Field(
        default=True,
        validation_alias="AURA_LAYER_L5_ENABLED",
        description="L5 Structure: JSON extraction & retry logic. Disable → 1-shot call, no repair.",
    )

    def model_for(self, layer: str) -> str:
        """Return the model of ``layer`` ("l1".."l5") for the active stack."""
        if layer not in ("l1", "l2", "l3", "l4", "l5"):
            raise ValueError(f"Unknown layer {layer!r}; expected 'l1'..'l5'")
        suffix = {1: "1", 2: "2"}.get(self.model_stack_index, "")
        return getattr(self, f"{layer}_model{suffix}")

    def models_for_stack(self, index: int) -> dict[str, str]:
        """Return {"l1".."l5": model} for stack ``index`` (0, 1 or 2)."""
        if index not in (0, 1, 2):
            raise ValueError(f"Unknown stack {index!r}; expected 0..2")
        suffix = {1: "1", 2: "2"}.get(index, "")
        return {
            layer: getattr(self, f"{layer}_model{suffix}")
            for layer in ("l1", "l2", "l3", "l4", "l5")
        }

    def fallback_for(self, layer: str) -> str | None:
        """Return the fallback model of ``layer`` for the active stack.

        Stack 1/2 read ``lX_model_fallback1`` / ``lX_model_fallback2``. If that
        is unset the shared ``lX_model_fallback`` is used and a warning is
        logged once per process per (stack, layer). Stack 0 reads the shared one.
        """
        if layer not in ("l1", "l2", "l3", "l4", "l5"):
            raise ValueError(f"Unknown layer {layer!r}; expected 'l1'..'l5'")
        stack = self.model_stack_index
        shared = getattr(self, f"{layer}_model_fallback")
        if stack not in (1, 2):
            return shared
        value = getattr(self, f"{layer}_model_fallback{stack}")
        if value is not None:
            return value
        if (stack, layer) not in _FALLBACK_WARNED:
            _FALLBACK_WARNED.add((stack, layer))
            logging.getLogger(__name__).warning(
                "AURA_%s_MODEL_FALLBACK%d is unset; stack %d uses the shared "
                "AURA_%s_MODEL_FALLBACK.", layer.upper(), stack, stack, layer.upper(),
            )
        return shared

    def swift_model_for(self, index: int | None = None) -> str:
        """The Swift helper model of stack ``index`` (default: active). Unset: its L4 model (D11)."""
        index = self.model_stack_index if index is None else index
        suffix = {1: "1", 2: "2"}.get(index, "")
        return getattr(self, f"swift_model{suffix}") or self.models_for_stack(index)["l4"]

    def sage_model_for(self, index: int | None = None) -> str:
        """The Sage helper model of stack ``index`` (default: active). Unset: its L2 model (D11)."""
        index = self.model_stack_index if index is None else index
        suffix = {1: "1", 2: "2"}.get(index, "")
        return getattr(self, f"sage_model{suffix}") or self.models_for_stack(index)["l2"]

    def swift_pool_for(self, index: int | None = None) -> list[str]:
        """The diverse Swift pool of stack ``index`` (default: active). Empty: the Swift model only."""
        index = self.model_stack_index if index is None else index
        suffix = {1: "1", 2: "2"}.get(index, "")
        pool = [m for m in getattr(self, f"swift_pool{suffix}") if isinstance(m, str) and m.strip()]
        return pool or [self.swift_model_for(index)]

    @property
    def active_l1_model(self) -> str:
        """Return the L1 model for the active stack."""
        return self.model_for("l1")

    @property
    def active_l2_model(self) -> str:
        """Return the L2 model for the active stack."""
        return self.model_for("l2")

    @property
    def active_l3_model(self) -> str:
        """Return the L3 model for the active stack."""
        return self.model_for("l3")

    @property
    def active_l4_model(self) -> str:
        """Return the L4 model for the active stack."""
        return self.model_for("l4")

    @property
    def active_l5_model(self) -> str:
        """Return the L5 model for the active stack."""
        return self.model_for("l5")

    @property
    def active_embeddings_model(self) -> str:
        """Return the embeddings model for the active stack."""
        if self.model_stack_index == 1:
            return self.embeddings_model1
        elif self.model_stack_index == 2:
            return self.embeddings_model2
        return self.embeddings_model

    @property
    def active_embeddings_dimension(self) -> int:
        """Return the embeddings dimension for the active stack."""
        if self.model_stack_index == 1:
            return self.embeddings_dimension1
        elif self.model_stack_index == 2:
            return self.embeddings_dimension2
        return self.embeddings_dimension

    # Application Configuration
    environment: str = Field(default="development")
    log_level: str = Field(default="INFO")
    api_host: str = Field(default="0.0.0.0")
    api_port: int = Field(default=8080)
    app_timezone: str = Field(
        default="UTC",
        validation_alias="APP_TIMEZONE",
        description="Timezone for the application (e.g., UTC, Europe/Paris, US/Pacific)",
    )

    # Emotion Engine Configuration
    emotion_tick_rate: float = Field(default=1.0, description="Seconds between emotion ticks")
    emotion_persistence_interval: float = Field(
        default=60.0, description="Seconds between emotion state saves"
    )

    # Memory injection configuration
    memory_inject_max_chars: int = Field(
        default=600,
        validation_alias="AURA_MEMORY_INJECT_MAX_CHARS",
        description="Maximum characters of a memory's content to inject into L3 prompts. "
                    "Longer content is truncated and a '...' marker is appended. "
                    "Does not affect what is stored.",
    )

    # Memory salience (W3-11)
    memory_salience_active_min: float = Field(
        default=0.1,
        validation_alias="AURA_MEMORY_SALIENCE_ACTIVE_MIN",
        description="Minimum absolute deviation from the emotional baseline for a "
                    "dimension to count as active in memory salience.",
    )
    memory_salience_weights: tuple[float, float, float] = Field(
        default=(0.4, 0.4, 0.2),
        validation_alias="AURA_MEMORY_SALIENCE_WEIGHTS",
        description="Salience weights for (emotional intensity, prediction error, "
                    "interaction depth).",
    )

    # Memory v2 episode writes (W3-12)
    memory_v2_write_enabled: bool = Field(
        default=False,
        validation_alias="AURA_MEMORY_V2_WRITE_ENABLED",
        description="Store every turn as a memory v2 episode. Off by default so "
                    "the write path can be compared with today's memory writes.",
    )

    # Memory v2 recall (W3-17)
    memory_v2_recall_enabled: bool = Field(
        default=False,
        validation_alias="AURA_MEMORY_V2_RECALL_ENABLED",
        description="When true, the memories block retrieves facts through the "
                    "memory v2 channels (filtered by venue visibility) instead of "
                    "the memory table. Off by default.",
    )

    # Memory v2 extraction (W3-13)
    memory_extraction_model: str = Field(
        default="",
        validation_alias="AURA_MEMORY_EXTRACTION_MODEL",
        description="Model used for memory v2 extraction. Empty uses the active stack L2 model (settings.active_l2_model).",
    )
    memory_extraction_max_attempts: int = Field(
        default=3,
        validation_alias="AURA_MEMORY_EXTRACTION_MAX_ATTEMPTS",
        description="Extraction attempts before an episode is marked failed; below "
                    "this it stays pending for the dream cycle to retry.",
    )

    # Dreaming v2 retry extraction (W4-08)
    dreaming_v2_enabled: bool = Field(
        default=False,
        validation_alias="AURA_DREAMING_V2_ENABLED",
        description="Enable the dreaming v2 retry extraction phase. When on, the dream "
                    "cycle retries pending extractions that are older than the minimum age.",
    )
    dreaming_retry_batch: int = Field(
        default=20,
        validation_alias="AURA_DREAMING_RETRY_BATCH",
        description="Maximum number of pending episodes to retry per dream cycle.",
        ge=1,
        le=100,
    )
    dreaming_retry_min_age_minutes: int = Field(
        default=10,
        validation_alias="AURA_DREAMING_RETRY_MIN_AGE_MINUTES",
        description="Minimum age in minutes for a pending episode to be retried by the "
                    "dream cycle. Fresh episodes are left alone.",
        ge=1,
        le=1440,
    )
    dreaming_archive_superseded_days: int = Field(
        default=90,
        validation_alias="AURA_DREAMING_ARCHIVE_SUPERSEDED_DAYS",
        description="Days after a fact was superseded before the dream cycle archives it "
                    "(pinned facts are never archived). Archived rows are kept, not read.",
        ge=1,
    )
    dreaming_archive_ephemeral_days: int = Field(
        default=7,
        validation_alias="AURA_DREAMING_ARCHIVE_EPHEMERAL_DAYS",
        description="Days after which the dream cycle archives an ephemeral episode.",
        ge=1,
    )

    dreaming_replay_batch: int = Field(
        default=200,
        validation_alias="AURA_DREAMING_REPLAY_BATCH",
        description="Top current facts by salience and recency the dream cycle replays (plus every fact recorded since the last cycle).",
        ge=1,
    )
    dreaming_replay_recency_days: int = Field(
        default=14,
        validation_alias="AURA_DREAMING_REPLAY_RECENCY_DAYS",
        description="Recency scale in days for replay priority: salience * exp(-age_days / this).",
        ge=1,
    )
    dreaming_theme_min_facts: int = Field(
        default=4,
        validation_alias="AURA_DREAMING_THEME_MIN_FACTS",
        description="Smallest community of facts that becomes a theme.",
        ge=1,
    )
    dreaming_theme_summary_words: int = Field(
        default=80,
        validation_alias="AURA_DREAMING_THEME_SUMMARY_WORDS",
        description="Word cap for theme and entity summaries.",
        ge=1,
    )
    dreaming_theme_max_per_cycle: int = Field(
        default=10,
        validation_alias="AURA_DREAMING_THEME_MAX_PER_CYCLE",
        description="Model calls for theme summaries per dream cycle.",
        ge=1,
    )
    dreaming_entity_summary_max_per_cycle: int = Field(
        default=10,
        validation_alias="AURA_DREAMING_ENTITY_SUMMARY_MAX_PER_CYCLE",
        description="Model calls for entity summaries per dream cycle.",
        ge=1,
    )

    # Memory v2 entity resolution (W3-14)
    memory_entity_match_threshold: float = Field(
        default=0.92,
        validation_alias="AURA_MEMORY_ENTITY_MATCH_THRESHOLD",
        description="Minimum embedding cosine similarity for a new surface form "
                    "to resolve to an existing entity.",
    )
    memory_entity_close_margin: float = Field(
        default=0.02,
        validation_alias="AURA_MEMORY_ENTITY_CLOSE_MARGIN",
        description="When the top two entity matches are both above the threshold "
                    "and within this margin, the closer one is taken and the pair "
                    "is logged.",
    )

    # Memory v2 fact provenance (W3-15)
    memory_hearsay_confidence: float = Field(
        default=0.3,
        validation_alias="AURA_MEMORY_HEARSAY_CONFIDENCE",
        description="Confidence for a fact learned from someone speaking about "
                    "another person.",
    )
    memory_observed_confidence: float = Field(
        default=0.8,
        validation_alias="AURA_MEMORY_OBSERVED_CONFIDENCE",
        description="Confidence for a fact the speaker stated about themselves or "
                    "their own world.",
    )
    memory_inferred_confidence: float = Field(
        default=0.5,
        validation_alias="AURA_MEMORY_INFERRED_CONFIDENCE",
        description="Confidence for a fact Aura inferred rather than heard stated.",
    )

    # Memory v2 conflict check (W3-16)
    memory_duplicate_similarity: float = Field(
        default=0.95,
        validation_alias="AURA_MEMORY_DUPLICATE_SIMILARITY",
        description="Embedding cosine similarity at or above which a new fact "
                    "is a duplicate of an existing fact.",
    )
    memory_contradiction_similarity: float = Field(
        default=0.8,
        validation_alias="AURA_MEMORY_CONTRADICTION_SIMILARITY",
        description="Embedding cosine similarity at or above which a negated "
                    "fact contradicts an existing fact.",
    )
    memory_duplicate_confidence_step: float = Field(
        default=0.1,
        validation_alias="AURA_MEMORY_DUPLICATE_CONFIDENCE_STEP",
        description="Confidence added to an existing fact when the same "
                    "statement is stored again.",
    )

    # Memory v2 owner identity (W3-15a)
    owner_display_name: str = Field(
        default="",
        validation_alias="AURA_OWNER_NAME",
        description="The owner's display name (e.g., 'Mai'). Empty uses 'owner' as the name.",
    )
    owner_aliases: list[str] = Field(
        default_factory=list,
        validation_alias="AURA_OWNER_ALIASES",
        description="Additional aliases for the owner entity (comma-separated in env).",
    )

    # =========================================================================
    # RECALL ENGINE Configuration (M2)
    # The Recall Engine assembles the prompt context from today's channels
    # behind one entry point, with deduplication and a token budget. These
    # fields are the budget, the per-block shares, the token estimate, the
    # ablation switches (PRD rule 7) and the trace cap.
    # =========================================================================
    recall_token_budget: int = Field(
        default=3000,
        validation_alias="AURA_RECALL_TOKEN_BUDGET",
        description="Total token budget the Recall Engine assembles into the context "
                    "packet. Per-block shares are taken from this.",
    )
    recall_chars_per_token: int = Field(
        default=4,
        validation_alias="AURA_RECALL_CHARS_PER_TOKEN",
        description="Characters per token used by the Recall Engine's token estimate "
                    "(estimate_tokens = ceil(len(text) / this)).",
    )
    recall_share_insights: float = Field(
        default=0.15,
        validation_alias="AURA_RECALL_SHARE_INSIGHTS",
        description="Share of the Recall Engine token budget allocated to the insights "
                    "block.",
    )
    recall_share_latent: float = Field(
        default=0.10,
        validation_alias="AURA_RECALL_SHARE_LATENT",
        description="Share of the Recall Engine token budget allocated to the latent "
                    "intuition block.",
    )
    recall_share_cold_start: float = Field(
        default=0.30,
        validation_alias="AURA_RECALL_SHARE_COLD_START",
        description="Share of the Recall Engine token budget allocated to the cold-start "
                    "block (core memories, recent context, key insights).",
    )
    recall_share_memories: float = Field(
        default=0.45,
        validation_alias="AURA_RECALL_SHARE_MEMORIES",
        description="Share of the Recall Engine token budget allocated to the retrieved "
                    "memories block.",
    )
    recall_share_working_set: float = Field(
        default=0.10,
        validation_alias="AURA_RECALL_SHARE_WORKING_SET",
        description="Share of the Recall Engine token budget for the working-set offer block (B5-04).",
    )
    recall_dedup_enabled: bool = Field(
        default=True,
        validation_alias="AURA_RECALL_DEDUP_ENABLED",
        description="Ablation switch: when false, the Recall Engine skips deduplication "
                    "and keeps every candidate (PRD rule 7).",
    )
    recall_budget_enabled: bool = Field(
        default=True,
        validation_alias="AURA_RECALL_BUDGET_ENABLED",
        description="Ablation switch: when false, the Recall Engine skips the token "
                    "budget and keeps every surviving candidate (PRD rule 7).",
    )
    recall_trace_keep: int = Field(
        default=200,
        validation_alias="AURA_RECALL_TRACE_KEEP",
        description="Number of Recall Engine traces to keep in memory for the "
                    "GET /recall/trace/{turn_id} endpoint (PRD 6.6).",
    )
    recall_dense_k: int = Field(
        default=20,
        validation_alias="AURA_RECALL_DENSE_K",
        description="Number of candidates the dense vector channel retrieves.",
    )
    recall_dense_ef: int = Field(
        default=40,
        validation_alias="AURA_RECALL_DENSE_EF",
        description="HNSW search breadth used by the dense vector channel.",
    )
    recall_lexical_k: int = Field(
        default=20,
        validation_alias="AURA_RECALL_LEXICAL_K",
        description="Number of candidates the lexical BM25 channel retrieves.",
    )
    recall_query_join_max_words: int = Field(
        default=6,
        validation_alias="AURA_RECALL_QUERY_JOIN_MAX_WORDS",
        description="Inputs of at most this many words are joined with the previous "
                    "user turn when building the Recall Engine queries (PRD 6.3 step 2).",
    )
    recall_rrf_k: int = Field(
        default=60,
        validation_alias="AURA_RECALL_RRF_K",
        description="Constant k in Reciprocal Rank Fusion's 1 / (k + rank + 1) score.",
    )
    recall_channels_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_CHANNELS_ENABLED",
        description="When true, the memories block retrieves through the dense and "
                    "lexical channels fused with RRF (PRD 6.3 steps 2-4) instead of "
                    "retrieve_for_l3_parts. Off by default.",
    )
    recall_gate_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_GATE_ENABLED",
        description="When true, a turn that is only a greeting or acknowledgement "
                    "reuses the previous packet's memories block instead of running "
                    "retrieval (PRD 6.3 step 1). Off by default.",
    )
    recall_gate_phrases: list[str] = Field(
        default_factory=lambda: [
            "hi",
            "hello",
            "hey",
            "thanks",
            "thank you",
            "ok",
            "okay",
            "cool",
            "nice",
            "great",
            "got it",
            "good morning",
            "good night",
            "bye",
            "lol",
            "yes",
            "no",
        ],
        validation_alias="AURA_RECALL_GATE_PHRASES",
        description="Greetings and acknowledgements that never need memory retrieval "
                    "when the recall gate is enabled.",
    )
    recall_abstain_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_ABSTAIN_ENABLED",
        description="When true, the memories block abstains (and the packet sets "
                    "abstain) when neither the lexical channel nor the dense "
                    "channel found anything relevant. Off by default.",
    )
    recall_abstain_min_similarity: float = Field(
        default=0.55,
        validation_alias="AURA_RECALL_ABSTAIN_MIN_SIMILARITY",
        description="Best dense cosine similarity below which the memories block "
                    "abstains when the lexical channel returned no hits. Tune this "
                    "for the embedding model in use.",
    )
    recall_entity_channel_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_ENTITY_CHANNEL_ENABLED",
        description="When true, the entity channel runs in the recall engine, "
                    "finding facts about entities mentioned in the last two turns.",
    )
    recall_entity_k: int = Field(
        default=20,
        validation_alias="AURA_RECALL_ENTITY_K",
        description="Number of candidate facts the entity channel retrieves.",
    )
    recall_temporal_channel_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_TEMPORAL_CHANNEL_ENABLED",
        description="When true, the temporal channel runs in the recall engine, "
                    "finding facts from a time range parsed from the input.",
    )
    recall_temporal_k: int = Field(
        default=20,
        validation_alias="AURA_RECALL_TEMPORAL_K",
        description="Number of candidate facts the temporal channel retrieves.",
    )

    recall_graph_channel_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_GRAPH_CHANNEL_ENABLED",
        description="When true, the graph channel runs in the recall engine: "
                    "Personalised PageRank from the dense, lexical and entity hits.",
    )
    recall_themes_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_THEMES_ENABLED",
        description="When true, the fact path adds the best qualifying dream theme "
                    "as a <theme> line at the top of the memories block.",
    )
    recall_theme_min_similarity: float = Field(
        default=0.55,
        validation_alias="AURA_RECALL_THEME_MIN_SIMILARITY",
        description="Cosine similarity between query and theme embedding at which "
                    "a theme qualifies.",
    )
    recall_theme_min_members: int = Field(
        default=2,
        validation_alias="AURA_RECALL_THEME_MIN_MEMBERS",
        description="Fused facts that are members of a theme at which it qualifies.",
    )
    recall_theme_k: int = Field(
        default=1,
        validation_alias="AURA_RECALL_THEME_K",
        description="Most themes rendered in the memories block.",
    )
    recall_graph_k: int = Field(
        default=20,
        validation_alias="AURA_RECALL_GRAPH_K",
        description="Number of candidate facts the graph channel retrieves.",
    )
    recall_graph_weights: dict[str, float] = Field(
        default={"about": 1.0, "co_used": 1.0, "derived_from": 0.5, "mentions": 0.2},
        validation_alias="AURA_RECALL_GRAPH_WEIGHTS",
        description="Edge weight per relation for the graph channel.",
    )
    recall_graph_alpha: float = Field(
        default=0.15,
        validation_alias="AURA_RECALL_GRAPH_ALPHA",
        description="PageRank teleport probability back to the seed facts.",
    )
    recall_graph_iterations: int = Field(
        default=20,
        validation_alias="AURA_RECALL_GRAPH_ITERATIONS",
        description="Power iterations of the graph channel's PageRank.",
    )
    recall_graph_degree_damping: float = Field(
        default=0.5,
        validation_alias="AURA_RECALL_GRAPH_DEGREE_DAMPING",
        description="Exponent on a node's degree that damps hubs in the graph channel.",
    )
    recall_graph_max_nodes: int = Field(
        default=500,
        validation_alias="AURA_RECALL_GRAPH_MAX_NODES",
        description="Cap on the subgraph the graph channel expands.",
    )

    recall_rerank_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_RERANK_ENABLED",
        description="When true, fused facts are reranked on features (provenance, "
                    "confidence, salience, age, emotional resonance) and then "
                    "diversified with maximal marginal relevance.",
    )
    recall_rerank_provenance_weights: dict[str, float] = Field(
        default={"observed": 1.0, "external": 0.9, "inferred": 0.8, "hearsay": 0.6},
        validation_alias="AURA_RECALL_RERANK_PROVENANCE_WEIGHTS",
        description="Score multiplier per fact provenance in the rerank step.",
    )
    recall_rerank_salience_boost: float = Field(
        default=0.2,
        validation_alias="AURA_RECALL_RERANK_SALIENCE_BOOST",
        description="Score is multiplied by 1 + this * salience.",
    )
    recall_rerank_decay_days: float = Field(
        default=365.0,
        validation_alias="AURA_RECALL_RERANK_DECAY_DAYS",
        description="Score is multiplied by exp(-age_days / this).",
    )
    recall_rerank_resonance_weight: float = Field(
        default=0.10,
        validation_alias="AURA_RECALL_RERANK_RESONANCE_WEIGHT",
        description="Weight of the emotional resonance term added to the score.",
    )
    recall_rerank_mmr_lambda: float = Field(
        default=0.7,
        validation_alias="AURA_RECALL_RERANK_MMR_LAMBDA",
        description="Relevance weight in maximal marginal relevance (1 = no diversity).",
    )

    # --- SKILLS V2 (G5-01) ---
    skills_v2_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILLS_V2_ENABLED",
        description="Parent flag for skill documents, versions and selection (G5, G6).",
    )
    skill_dup_similarity: float = Field(
        default=0.85,
        validation_alias="AURA_SKILL_DUP_SIMILARITY",
        description="Cosine of when_to_use embeddings at or above which a proposal "
        "becomes a new version of the existing skill (G5-02).",
    )
    skill_attribution_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILL_ATTRIBUTION_ENABLED",
        description="Record skill uses and update per-version statistics from outcomes "
        "(G5-04). Also needs skills_v2_enabled.",
    )
    skill_mastery_quantile: float = Field(
        default=0.2,
        validation_alias="AURA_SKILL_MASTERY_QUANTILE",
        description="Quantile of the Beta posterior used as the mastery lower bound (G5-04).",
    )

    skill_selection_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILL_SELECTION_ENABLED",
        description="Put the skill index and the chosen skill's body in the prompt (G5-05). "
        "Also needs skills_v2_enabled.",
    )
    skill_relevance_floor: float = Field(
        default=0.55,
        validation_alias="AURA_SKILL_RELEVANCE_FLOOR",
        description="Minimum cosine of request and when_to_use for a skill to be chosen (G5-05).",
    )
    skill_candidates_max: int = Field(
        default=8,
        validation_alias="AURA_SKILL_CANDIDATES_MAX",
        description="Most skills that enter the sampler per turn (G5-05).",
    )
    skill_trial_attempts: int = Field(
        default=10,
        validation_alias="AURA_SKILL_TRIAL_ATTEMPTS",
        description="While the active version has fewer attempts, the previous version "
        "is also sampled (G5-05).",
    )
    skill_index_max: int = Field(
        default=50,
        validation_alias="AURA_SKILL_INDEX_MAX",
        description="Most one-line skill stubs placed in the prompt (G5-05).",
    )
    skill_embed_timeout_ms: int = Field(
        default=300,
        validation_alias="AURA_SKILL_EMBED_TIMEOUT_MS",
        description="Timeout of the request embedding call when the turn has none; on "
        "timeout no skill is chosen (G5-05).",
    )

    skill_distill_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILL_DISTILL_ENABLED",
        description="Draft skills from finished delegated tasks while dreaming (G6-01). "
        "Also needs skills_v2_enabled.",
    )
    skill_distill_min_steps: int = Field(
        default=3,
        validation_alias="AURA_SKILL_DISTILL_MIN_STEPS",
        description="Fewest steps a task needs before it can be distilled (G6-01).",
    )
    skill_distill_max_per_cycle: int = Field(
        default=2,
        validation_alias="AURA_SKILL_DISTILL_MAX_PER_CYCLE",
        description="Most tasks drafted in one dreaming cycle (G6-01).",
    )
    skill_distill_lookback_hours: float = Field(
        default=72.0,
        validation_alias="AURA_SKILL_DISTILL_LOOKBACK_HOURS",
        description="How far back finished tasks are scanned for distillation (G6-01).",
    )
    skill_body_max_chars: int = Field(
        default=6000,
        validation_alias="AURA_SKILL_BODY_MAX_CHARS",
        description="Longest skill body accepted from a draft or import (G6-01).",
    )

    skill_correction_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILL_CORRECTION_ENABLED",
        description="Turn repeated owner-counted failures or an explicit owner correction "
        "into an unapproved corrected skill version while dreaming (G6-03). Also needs "
        "skills_v2_enabled.",
    )
    skill_correct_min_negatives: int = Field(
        default=2,
        validation_alias="AURA_SKILL_CORRECT_MIN_NEGATIVES",
        description="Counted negative uses of one skill version, not yet corrected, that "
        "make it a correction candidate (G6-03).",
    )
    skill_correct_max_per_cycle: int = Field(
        default=2,
        validation_alias="AURA_SKILL_CORRECT_MAX_PER_CYCLE",
        description="Most skill versions corrected in one dreaming cycle (G6-03).",
    )
    skill_correct_lookback_hours: float = Field(
        default=720.0,
        validation_alias="AURA_SKILL_CORRECT_LOOKBACK_HOURS",
        description="How far back negative skill uses are scanned for correction (G6-03).",
    )
    skill_pitfalls_max: int = Field(
        default=10,
        validation_alias="AURA_SKILL_PITFALLS_MAX",
        description="Most pitfall lines a skill version keeps; the oldest drop first (G6-03).",
    )

    skill_taught_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILL_TAUGHT_ENABLED",
        description="Turn an owner teaching turn that describes a procedure into a trusted "
        "skill; guest teaching becomes an unapproved candidate (G6-02). Also needs "
        "skills_v2_enabled.",
    )

    recall_feedback_enabled: bool = Field(
        default=False,
        validation_alias="AURA_RECALL_FEEDBACK_ENABLED",
        description="After a turn, record which recalled facts the reply used.",
    )
    recall_feedback_min_overlap: float = Field(
        default=0.3,
        validation_alias="AURA_RECALL_FEEDBACK_MIN_OVERLAP",
        description="Share of a fact's content words in the reply that counts as used.",
    )
    recall_feedback_min_similarity: float = Field(
        default=0.6,
        validation_alias="AURA_RECALL_FEEDBACK_MIN_SIMILARITY",
        description="Reply-to-fact embedding similarity that counts as used.",
    )
    recall_unused_penalty: float = Field(
        default=0.9,
        validation_alias="AURA_RECALL_UNUSED_PENALTY",
        description="Rerank multiplier for a fact injected but unused for many turns.",
    )
    recall_unused_penalty_after: int = Field(
        default=5,
        validation_alias="AURA_RECALL_UNUSED_PENALTY_AFTER",
        description="Unused streak at which the rerank penalty starts.",
    )

    # CORS Configuration
    cors_origins: str = Field(
        default="http://localhost:3000,http://localhost:3001",
        description="Comma-separated list of allowed origins",
    )

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS origins string into list."""
        return [origin.strip() for origin in self.cors_origins.split(",")]

    # =========================================================================
    # PARALLEL APPRAISAL (P2-05)
    # =========================================================================
    appraisal_parallel_enabled: bool = Field(
        default=False,
        validation_alias="AURA_APPRAISAL_PARALLEL_ENABLED",
        description="When true (and emotion_appraisal_enabled and layer_l4_enabled), L4 appraisal "
                    "starts at turn start, in parallel with L1, and the post-response chain no "
                    "longer appraises. Off means appraisal runs in the post-response chain.",
    )
    appraisal_turn_deadline_ms: int = Field(
        default=1200,
        ge=0,
        validation_alias="AURA_APPRAISAL_TURN_DEADLINE_MS",
        description="How long the turn waits for the parallel appraisal before building the "
                    "synthesis context. If it is not done it finishes in the background and "
                    "applies to the next turn.",
    )

    # =========================================================================
    # EMOTION APPRAISAL (W3-20)
    # =========================================================================
    emotion_appraisal_enabled: bool = Field(
        default=False,
        validation_alias="AURA_EMOTION_APPRAISAL_ENABLED",
        description="Enable the appraisal pathway (Emotion PRD 5.3). When on, every turn is appraised and an emotion_event record is written. Off by default.",
    )

    # =========================================================================
    # EMOTION MOOD (W4-13, Emotion PRD 6.2)
    # =========================================================================
    emotion_mood_enabled: bool = Field(
        default=False,
        validation_alias="AURA_EMOTION_MOOD_ENABLED",
        description="Track mood (valence, arousal, control) as a slow average of the emotional state; it shifts the resting point of the positive dimensions. Off by default.",
    )
    emotion_mood_half_life_hours: float = Field(
        default=8.0, gt=0.0,
        validation_alias="AURA_EMOTION_MOOD_HALF_LIFE_HOURS",
        description="Half-life of the mood average, in real hours.",
    )
    emotion_mood_baseline_gain: float = Field(
        default=0.1,
        validation_alias="AURA_EMOTION_MOOD_BASELINE_GAIN",
        description="Baseline shift of the positive dimensions per unit of mood valence.",
    )
    emotion_mood_baseline_shift_max: float = Field(
        default=0.1, ge=0.0,
        validation_alias="AURA_EMOTION_MOOD_BASELINE_SHIFT_MAX",
        description="Cap on the mood baseline shift (either direction).",
    )
    emotion_mood_appraisal_bias_enabled: bool = Field(
        default=False,
        validation_alias="AURA_EMOTION_MOOD_APPRAISAL_BIAS_ENABLED",
        description="Let mood nudge the congruence of ambiguous events (separate flag, for ablation).",
    )
    emotion_mood_appraisal_bias: float = Field(
        default=0.1,
        validation_alias="AURA_EMOTION_MOOD_APPRAISAL_BIAS",
        description="Congruence shift per unit of mood valence for an ambiguous event (|congruence| < 0.3), capped at 0.1.",
    )
    # Projection weights over deviations from baseline. Valence: +1 for the
    # positive set and -1 for the negative set of EmotionEngine._compute_valence
    # (surprise and nostalgia neutral). Arousal: high-energy dimensions positive
    # (anger, fear, surprise, fascination, awe, joy at a smaller weight), calm or
    # flat ones negative (serenity, boredom). Control: confident or capable
    # dimensions positive (pride, certainty, joy, trust), helpless or unsure ones
    # negative (fear, shame, confusion, doubt).
    emotion_mood_valence_weights: dict[str, float] = Field(
        default_factory=lambda: {
            **{d: 1.0 for d in (
                "joy", "love", "interest", "trust", "curiosity", "fascination",
                "wonder", "awe", "beauty", "serenity", "empathy", "compassion",
                "gratitude", "pride", "certainty",
            )},
            **{d: -1.0 for d in (
                "fear", "sadness", "anger", "disgust", "shame", "envy",
                "doubt", "confusion", "boredom", "melancholy",
            )},
        }
    )
    emotion_mood_arousal_weights: dict[str, float] = Field(
        default_factory=lambda: {
            "anger": 1.0, "fear": 1.0, "surprise": 0.8, "fascination": 0.5,
            "awe": 0.5, "joy": 0.5, "interest": 0.3, "curiosity": 0.3,
            "wonder": 0.3, "disgust": 0.3, "envy": 0.3, "sadness": -0.3,
            "melancholy": -0.3, "boredom": -0.8, "serenity": -1.0,
        }
    )
    emotion_mood_control_weights: dict[str, float] = Field(
        default_factory=lambda: {
            "pride": 1.0, "certainty": 1.0, "joy": 0.5, "trust": 0.3,
            "anger": 0.3, "fear": -1.0, "shame": -1.0, "confusion": -0.8,
            "doubt": -0.8, "sadness": -0.3,
        }
    )

    # =========================================================================
    # EMOTION RELATIONSHIPS (W4-14, Emotion PRD 6.3)
    # =========================================================================
    emotion_relationships_enabled: bool = Field(
        default=False,
        validation_alias="AURA_EMOTION_RELATIONSHIPS_ENABLED",
        description="Keep a relationship (affection, trust, familiarity, tension) on each person's entity. The speaker's relationship sets the resting point of love and trust, scales the message's impulses and caps a stranger's hostility. Off by default.",
    )
    # Starting values: a person never seen gets the stranger values, the owner
    # (entity key "owner") gets the owner values for affection, trust and
    # familiarity (tension starts at the stranger value).
    emotion_relationship_stranger_affection: float = Field(default=0.0, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_STRANGER_AFFECTION")
    emotion_relationship_stranger_trust: float = Field(default=0.3, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_STRANGER_TRUST")
    emotion_relationship_stranger_familiarity: float = Field(default=0.0, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_STRANGER_FAMILIARITY")
    emotion_relationship_stranger_tension: float = Field(default=0.0, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_STRANGER_TENSION")
    emotion_relationship_owner_affection: float = Field(default=0.5, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_OWNER_AFFECTION")
    emotion_relationship_owner_trust: float = Field(default=0.7, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_OWNER_TRUST")
    emotion_relationship_owner_familiarity: float = Field(default=0.6, ge=0.0, le=1.0, validation_alias="AURA_EMOTION_RELATIONSHIP_OWNER_FAMILIARITY")
    # Mapping into the dimension's range: love baseline = affection * love_scale,
    # trust baseline = trust * trust_scale. The scales are chosen so the owner's
    # starting values give the configured global baselines (love 0.05 = 0.5 * 0.1,
    # trust 0.2 = 0.7 * 0.2857), so turning the flag on barely moves the owner.
    emotion_relationship_love_scale: float = Field(default=0.1, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_LOVE_SCALE")
    emotion_relationship_trust_scale: float = Field(default=0.2 / 0.7, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_TRUST_SCALE")
    emotion_relationship_warmth_gain: float = Field(
        default=0.5, ge=0.0,
        description="Positive-warmth impulses are multiplied by 1 + gain * (affection + familiarity) / 2.",
        validation_alias="AURA_EMOTION_RELATIONSHIP_WARMTH_GAIN",
    )
    emotion_stranger_familiarity: float = Field(
        default=0.2, ge=0.0, le=1.0,
        description="A person with familiarity below this is a stranger for the hostility cap.",
        validation_alias="AURA_EMOTION_STRANGER_FAMILIARITY",
    )
    emotion_stranger_hostility_cap: float = Field(
        default=0.3, ge=0.0,
        description="Cap on each negative-dimension impulse per event from a stranger.",
        validation_alias="AURA_EMOTION_STRANGER_HOSTILITY_CAP",
    )
    # Step sizes per event (each field is clamped to [0, 1]; no time decay).
    emotion_relationship_familiarity_step: float = Field(default=0.03, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_FAMILIARITY_STEP")
    emotion_relationship_affection_gain: float = Field(default=0.02, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_AFFECTION_GAIN")
    emotion_relationship_affection_loss: float = Field(default=0.005, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_AFFECTION_LOSS")
    emotion_relationship_tension_rise: float = Field(default=0.03, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_TENSION_RISE")
    emotion_relationship_tension_ease: float = Field(default=0.02, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_TENSION_EASE")
    emotion_relationship_trust_gain: float = Field(default=0.02, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_TRUST_GAIN")
    emotion_relationship_trust_loss: float = Field(default=0.03, ge=0.0, validation_alias="AURA_EMOTION_RELATIONSHIP_TRUST_LOSS")
    # Venue caps (W4-15, Emotion PRD 7)
    emotion_guest_cap_enabled: bool = Field(
        default=False,
        description="Limit how far guests together can move her state: the sum of the size of guest emotion_events in the last hour is capped. Off by default.",
        validation_alias="AURA_EMOTION_GUEST_CAP_ENABLED",
    )
    emotion_guest_cap_per_hour: float = Field(
        default=0.5, ge=0.0,
        description="Budget (sum of emotion_event size) for all guest events in a sliding hour.",
        validation_alias="AURA_EMOTION_GUEST_CAP_PER_HOUR",
    )

    # =========================================================================
    # SYSTEM STATE MACHINE (Sleep/Wake Cycle)
    # =========================================================================
    system_idle_after_minutes: int = Field(
        default=15,
        validation_alias="AURA_SYSTEM_IDLE_AFTER_MINUTES",
        description="Minutes of no user interaction before transitioning to IDLE.",
        ge=1,
        le=24 * 60,
    )
    system_dream_after_minutes: int = Field(
        default=30,
        validation_alias="AURA_SYSTEM_DREAM_AFTER_MINUTES",
        description="Minutes of no user interaction before transitioning to DREAMING -> SLEEPING.",
        ge=1,
        le=24 * 60,
    )
    system_wake_word: str = Field(
        default="Aura",
        validation_alias="AURA_SYSTEM_WAKE_WORD",
        description="Wake word that can bring the system out of SLEEPING state.",
    )
    system_auto_wake_on_query: bool = Field(
        default=False,
        validation_alias="AURA_SYSTEM_AUTO_WAKE_ON_QUERY",
        description="If true, any incoming user query auto-wakes the system from SLEEPING; if false, queries are rejected unless wake word is present or UI triggers wake.",
    )

    # =========================================================================
    # TOOL SYNTHESIS Configuration
    # =========================================================================
    school_synthesis_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SCHOOL_SYNTHESIS_ENABLED",
        description="Enable dynamic tool synthesis via the School API",
    )

    # =========================================================================
    # TOOL SELECTION Configuration (W2-30)
    # =========================================================================
    tool_selection_threshold: int = Field(
        default=15,
        validation_alias="AURA_TOOL_SELECTION_THRESHOLD",
        description="Number of available tools above which selection by similarity runs",
        ge=1,
    )
    tool_selection_top_k: int = Field(
        default=8,
        validation_alias="AURA_TOOL_SELECTION_TOP_K",
        description="Number of top tools to return when selection runs",
        ge=1,
    )
    # P2-19: three levels of tool presence (full, stub, absent) and find_capability.
    tool_presence_enabled: bool = Field(
        default=False,
        validation_alias="AURA_TOOL_PRESENCE_ENABLED",
        description="P2-19: offer tools at three levels. always_full tools and the top ranked up to "
                    "the profile's full_tools_max get their full schema, the next up to "
                    "stub_tools_max are one-line stubs (callable by name), the rest are absent; "
                    "find_capability is always full. Off means the offered tools are exactly as before.",
    )
    tool_always_full: list[str] = Field(
        default_factory=list,
        validation_alias="AURA_TOOL_ALWAYS_FULL",
        description="P2-19: tool names always offered at full presence (Mai's 3 to 5 most used), "
                    "as a JSON list. Only tools the requester may use are ever offered.",
    )
    tool_precondition_budget_ms: int = Field(
        default=50,
        ge=1,
        le=1000,
        validation_alias="AURA_TOOL_PRECONDITION_BUDGET_MS",
        description="P2-19: total time for tool preconditions per turn; preconditions not reached "
                    "in time are skipped (the tool keeps its rank, without a note).",
    )
    tool_one_line_max_chars: int = Field(
        default=100,
        ge=20,
        le=300,
        validation_alias="AURA_TOOL_ONE_LINE_MAX_CHARS",
        description="P2-19: longest one-line tool summary (the stub text).",
    )
    find_capability_max_results: int = Field(
        default=5,
        ge=1,
        le=20,
        validation_alias="AURA_FIND_CAPABILITY_MAX_RESULTS",
        description="P2-19: most tools and skills find_capability returns.",
    )
    find_capability_name_weight: float = Field(
        default=2.0,
        ge=0.0,
        le=10.0,
        validation_alias="AURA_FIND_CAPABILITY_NAME_WEIGHT",
        description="P2-19: weight of a keyword matching a tool or skill name, against 1.0 for a "
                    "keyword in its one-liner or tags.",
    )
    find_capability_min_score: float = Field(
        default=0.15,
        ge=0.0,
        le=10.0,
        validation_alias="AURA_FIND_CAPABILITY_MIN_SCORE",
        description="P2-19: lowest match score find_capability returns (keyword hits plus trigram "
                    "similarity).",
    )
    # P2-20: skills at the same three levels as tools, from one shared pool and budget.
    skill_presence_enabled: bool = Field(
        default=False,
        validation_alias="AURA_SKILL_PRESENCE_ENABLED",
        description="P2-20: skills share the tools' presence budget (full: instructions in "
                    "context, stub: one line, absent) and load_skill brings one to full for the "
                    "rest of the turn. Also needs tool_presence_enabled, skills_v2_enabled and "
                    "skill_selection_enabled. Off means today's skill index and chosen body.",
    )
    skill_presence_unscored_tool_score: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        validation_alias="AURA_SKILL_PRESENCE_UNSCORED_TOOL_SCORE",
        description="P2-20: score a ranked tool counts as in the shared pool when its ranking "
                    "has no score (select_tools without embeddings, Striatum). A skill scores "
                    "cosine + tool_selection_success_weight x success rate (0.5 under 3 uses), "
                    "the same formula as a scored tool, and takes a tool's slot only when higher.",
    )
    # P2-34: learning library (concept cards, separate from personal memory).
    library_enabled: bool = Field(
        default=False,
        validation_alias="AURA_LIBRARY_ENABLED",
        description="P2-34: the learning library: the learn and library_lookup tools, cards offered like skills in the presence pool, and the dreaming review. Off means none of it exists.",
    )
    library_review_days_fast: int = Field(
        default=183,
        ge=1,
        validation_alias="AURA_LIBRARY_REVIEW_DAYS_FAST",
        description="P2-34: days until review for a card tagged with a fast-moving domain (about 6 months).",
    )
    library_review_days_slow: int = Field(
        default=730,
        ge=1,
        validation_alias="AURA_LIBRARY_REVIEW_DAYS_SLOW",
        description="P2-34: days until review for any other card (about 2 years).",
    )
    library_fast_tags: list[str] = Field(
        default_factory=lambda: ["ai", "security", "frameworks"],
        validation_alias="AURA_LIBRARY_FAST_TAGS",
        description="P2-34: domain tags of fast-moving fields, as a JSON list (lower case).",
    )
    library_never_applied_days: int = Field(
        default=183,
        ge=1,
        validation_alias="AURA_LIBRARY_NEVER_APPLIED_DAYS",
        description="P2-34: a card never applied this many days after it was learned is listed for review.",
    )
    library_lookup_max_results: int = Field(
        default=5,
        ge=1,
        le=20,
        validation_alias="AURA_LIBRARY_LOOKUP_MAX_RESULTS",
        description="P2-34: most cards library_lookup returns.",
    )
    library_card_cap: int = Field(
        default=500,
        ge=1,
        validation_alias="AURA_LIBRARY_CARD_CAP",
        description="P2-34: most cards read for one search or presence pass.",
    )
    library_presence_max: int = Field(
        default=3,
        ge=0,
        validation_alias="AURA_LIBRARY_PRESENCE_MAX",
        description="P2-34: most cards offered to one turn in the shared presence pool.",
    )
    library_presence_full_max: int = Field(
        default=1,
        ge=0,
        validation_alias="AURA_LIBRARY_PRESENCE_FULL_MAX",
        description="P2-34: most offered cards that carry their body (may be full); the others are one-line stubs.",
    )
    library_presence_score_scale: float = Field(
        default=4.0,
        gt=0.0,
        validation_alias="AURA_LIBRARY_PRESENCE_SCORE_SCALE",
        description="P2-34: a keyword match score is divided by this (capped at 1.0) to sit on the tools and skills score scale.",
    )
    library_presence_min_score: float = Field(
        default=0.3,
        ge=0.0,
        le=2.0,
        validation_alias="AURA_LIBRARY_PRESENCE_MIN_SCORE",
        description="P2-34: lowest scaled score at which a card is offered in the presence pool.",
    )
    library_semantic_enabled: bool = Field(
        default=True,
        validation_alias="AURA_LIBRARY_SEMANTIC_ENABLED",
        description="FU-14: embed cards when written and rank them by embedding similarity as well as keywords. Off means keywords only and no embedding call.",
    )
    library_semantic_floor: float = Field(
        default=0.55,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_LIBRARY_SEMANTIC_FLOOR",
        description="FU-14: lowest cosine of the turn message and a card (title + summary + key rules) that counts; below it the semantic part is 0.",
    )
    library_semantic_weight: float = Field(
        default=1.0,
        ge=0.0,
        le=2.0,
        validation_alias="AURA_LIBRARY_SEMANTIC_WEIGHT",
        description="FU-14: weight of the cosine in a card's score (skill presence uses the cosine at weight 1).",
    )
    library_keyword_weight: float = Field(
        default=0.5,
        ge=0.0,
        le=2.0,
        validation_alias="AURA_LIBRARY_KEYWORD_WEIGHT",
        description="FU-14: weight of the scaled keyword score added to the cosine. A card's score is never lower than its keyword score alone.",
    )
    library_embed_timeout_ms: int = Field(
        default=5000,
        ge=100,
        validation_alias="AURA_LIBRARY_EMBED_TIMEOUT_MS",
        description="FU-14: timeout of the embedding call when a card is written or backfilled (the turn message uses skill_embed_timeout_ms).",
    )
    library_embed_backfill_max: int = Field(
        default=5,
        ge=0,
        validation_alias="AURA_LIBRARY_EMBED_BACKFILL_MAX",
        description="FU-14: most cards without an embedding that one search embeds and stores (lazy backfill).",
    )
    library_body_max_chars: int = Field(
        default=2400,
        ge=200,
        validation_alias="AURA_LIBRARY_BODY_MAX_CHARS",
        description="P2-34: longest card body (the full presence text) in characters.",
    )
    library_distill_max_cards: int = Field(
        default=3,
        ge=1,
        le=10,
        validation_alias="AURA_LIBRARY_DISTILL_MAX_CARDS",
        description="P2-34: most cards one learn call distils.",
    )
    library_distill_max_tokens: int = Field(
        default=1500,
        ge=100,
        validation_alias="AURA_LIBRARY_DISTILL_MAX_TOKENS",
        description="P2-34: token limit of the L3 distillation call.",
    )
    library_material_max_chars: int = Field(
        default=12000,
        ge=500,
        validation_alias="AURA_LIBRARY_MATERIAL_MAX_CHARS",
        description="P2-34: longest research report or pasted material given to the distillation.",
    )
    library_research_budget_usd: float = Field(
        default=0.25,
        gt=0.0,
        validation_alias="AURA_LIBRARY_RESEARCH_BUDGET_USD",
        description="P2-34: spend limit of one learn research (task graph on Titan, tool loop elsewhere).",
    )
    library_research_minutes: int = Field(
        default=10,
        ge=1,
        validation_alias="AURA_LIBRARY_RESEARCH_MINUTES",
        description="P2-34: time limit in minutes of one learn research.",
    )
    library_pending_max_age_days: int = Field(
        default=3,
        ge=1,
        validation_alias="AURA_LIBRARY_PENDING_MAX_AGE_DAYS",
        description="P2-34: a learn research on Titan still unfinished after this many days is given up.",
    )
    library_review_max_per_cycle: int = Field(
        default=3,
        ge=0,
        validation_alias="AURA_LIBRARY_REVIEW_MAX_PER_CYCLE",
        description="P2-34: most review proposals one dreaming cycle puts on the agenda (refreshes first, then the never-applied list as one item).",
    )
    # P2-36 repo map: one library card per module of a registered workspace.
    repo_map_enabled: bool = Field(
        default=False,
        validation_alias="AURA_REPO_MAP_ENABLED",
        description="P2-36: the repo_map tool (Swift cards per module of a registered workspace, "
                    "tagged repo:<workspace>), the dreaming refresh of mapped workspaces, and the "
                    "module cards in aura-lead briefs. Needs library_enabled; mapping also needs "
                    "consult_enabled and a tier with helper calls. Off means none of it exists and "
                    "briefs are unchanged.",
    )
    repo_map_max_modules: int = Field(
        default=200, ge=1, le=5000, validation_alias="AURA_REPO_MAP_MAX_MODULES",
        description="P2-36: most modules (directories with code) listed per workspace.",
    )
    repo_map_max_modules_per_run: int = Field(
        default=12, ge=1, le=500, validation_alias="AURA_REPO_MAP_MAX_MODULES_PER_RUN",
        description="P2-36: most module cards (Swift calls) one repo_map run writes; the rest are "
                    "mapped by the next run. One more call writes the whole-repo card.",
    )
    repo_map_parallelism: int = Field(
        default=4, ge=1, le=32, validation_alias="AURA_REPO_MAP_PARALLELISM",
        description="P2-36: most Swift calls of one repo_map run in flight at once.",
    )
    repo_map_files_per_module: int = Field(
        default=4, ge=1, le=50, validation_alias="AURA_REPO_MAP_FILES_PER_MODULE",
        description="P2-36: most key files sent (as consult file refs) per module; also capped by consult_max_refs.",
    )
    repo_map_files_listed: int = Field(
        default=40, ge=0, le=1000, validation_alias="AURA_REPO_MAP_FILES_LISTED",
        description="P2-36: most file names of a module listed (names only) in its prompt.",
    )
    repo_map_helper_max_tokens: int = Field(
        default=700, ge=50, le=8000, validation_alias="AURA_REPO_MAP_HELPER_MAX_TOKENS",
        description="P2-36: most tokens a Swift module or repo card answer may have.",
    )
    repo_map_helper_temperature: float = Field(
        default=0.2, ge=0.0, le=2.0, validation_alias="AURA_REPO_MAP_HELPER_TEMPERATURE",
        description="P2-36: sampling temperature of the repo_map Swift calls.",
    )
    repo_map_git_timeout_seconds: float = Field(
        default=30.0, gt=0.0, le=600.0, validation_alias="AURA_REPO_MAP_GIT_TIMEOUT_SECONDS",
        description="P2-36: time limit of one read-only git call of repo_map.",
    )
    repo_map_brief_max_cards: int = Field(
        default=4, ge=0, le=50, validation_alias="AURA_REPO_MAP_BRIEF_MAX_CARDS",
        description="P2-36: most module cards put in one aura-lead brief (the whole-repo card comes on top).",
    )
    repo_map_code_extensions: list[str] = Field(
        default_factory=lambda: [
            ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
            ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".sh",
            ".sql", ".surql", ".vue", ".svelte",
        ],
        validation_alias="AURA_REPO_MAP_CODE_EXTENSIONS",
        description="P2-36: file extensions that make a directory a module, as a JSON list.",
    )
    # =========================================================================
    # TIER PROFILES (P2-03)
    # =========================================================================
    tier_profiles_enabled: bool = Field(
        default=False,
        validation_alias="AURA_TIER_PROFILES_ENABLED",
        description="When true, the active tier's profile (aura.tiers) governs L3 reasoning, "
                    "L2 post-analysis, tools offered, tool gating and the context budget. "
                    "Off means the pre-tier behaviour exactly.",
    )
    consult_enabled: bool = Field(
        default=False,
        validation_alias="AURA_CONSULT_ENABLED",
        description="P2-27: offer the consult tool (L3 calls Swift or Sage helper models). Needs "
                    "tier_profiles_enabled; Lean never has it. Off means the tool list is exactly as before.",
    )
    consult_ref_max_tokens: int = Field(
        default=2000, ge=100, le=50000, validation_alias="AURA_CONSULT_REF_MAX_TOKENS",
        description="Most tokens of one ref (file, memory, goal, node, url) put into a helper prompt.",
    )
    consult_task_max_chars: int = Field(
        default=4000, ge=100, le=100000, validation_alias="AURA_CONSULT_TASK_MAX_CHARS",
        description="Longest task or lens text a consult call may carry.",
    )
    consult_max_refs: int = Field(
        default=8, ge=0, le=50, validation_alias="AURA_CONSULT_MAX_REFS",
        description="Most refs one consult call may carry.",
    )
    consult_helper_max_tokens: int = Field(
        default=800, ge=50, le=8000, validation_alias="AURA_CONSULT_HELPER_MAX_TOKENS",
        description="Most tokens a helper may answer with.",
    )
    consult_helper_temperature: float = Field(
        default=0.7, ge=0.0, le=2.0, validation_alias="AURA_CONSULT_HELPER_TEMPERATURE",
        description="Sampling temperature of helper calls.",
    )
    consult_helper_timeout_seconds: float = Field(
        default=60.0, gt=0.0, le=600.0, validation_alias="AURA_CONSULT_HELPER_TIMEOUT_SECONDS",
        description="Time limit of one helper call.",
    )
    # P2-30 Afterthought: one background Sage review after hard owner replies.
    afterthought_enabled: bool = Field(
        default=False, validation_alias="AURA_AFTERTHOUGHT_ENABLED",
        description="P2-30: after an owner reply in the app on route think with high stakes, one "
                    "background Sage call checks the reply and Aura may post one follow-up. Needs "
                    "tier_profiles_enabled and a profile with afterthought on (Titan). Off means no "
                    "extra task and an unchanged turn.",
    )
    afterthought_sage_max_tokens: int = Field(
        default=600, ge=50, le=8000, validation_alias="AURA_AFTERTHOUGHT_SAGE_MAX_TOKENS",
        description="Most tokens the Sage review may answer with.",
    )
    afterthought_sage_temperature: float = Field(
        default=0.2, ge=0.0, le=2.0, validation_alias="AURA_AFTERTHOUGHT_SAGE_TEMPERATURE",
        description="Sampling temperature of the Sage review.",
    )
    afterthought_writer_max_tokens: int = Field(
        default=400, ge=50, le=4000, validation_alias="AURA_AFTERTHOUGHT_WRITER_MAX_TOKENS",
        description="Most tokens of the L3 call that writes the follow-up.",
    )
    afterthought_writer_temperature: float = Field(
        default=0.5, ge=0.0, le=2.0, validation_alias="AURA_AFTERTHOUGHT_WRITER_TEMPERATURE",
        description="Sampling temperature of the L3 call that writes the follow-up.",
    )
    afterthought_timeout_seconds: float = Field(
        default=120.0, gt=0.0, le=900.0, validation_alias="AURA_AFTERTHOUGHT_TIMEOUT_SECONDS",
        description="Time limit of each Afterthought model call (Sage review, L3 writer).",
    )
    afterthought_late_after_user_turns: int = Field(
        default=3, ge=0, le=100, validation_alias="AURA_AFTERTHOUGHT_LATE_AFTER_USER_TURNS",
        description="More user turns than this after the question: the follow-up opens with "
                    "'About your earlier question on X' instead of 'Thinking about it more'.",
    )
    afterthought_context_messages: int = Field(
        default=6, ge=0, le=50, validation_alias="AURA_AFTERTHOUGHT_CONTEXT_MESSAGES",
        description="Earlier messages put into the context summary given to Sage.",
    )
    afterthought_context_chars: int = Field(
        default=500, ge=50, le=10000, validation_alias="AURA_AFTERTHOUGHT_CONTEXT_CHARS",
        description="Most characters of one earlier message in the context summary.",
    )
    afterthought_input_max_chars: int = Field(
        default=8000, ge=200, le=100000, validation_alias="AURA_AFTERTHOUGHT_INPUT_MAX_CHARS",
        description="Most characters of the question and of the reply given to Sage and L3.",
    )
    afterthought_topic_max_chars: int = Field(
        default=60, ge=10, le=300, validation_alias="AURA_AFTERTHOUGHT_TOPIC_MAX_CHARS",
        description="Most characters of the question shown as X in a late follow-up.",
    )
    council_enabled: bool = Field(
        default=False, validation_alias="AURA_COUNCIL_ENABLED",
        description="P2-29: offer the council tool (the same question to Sage and two pool models of "
                    "different families, independently). Needs consult_enabled and tier_profiles_enabled. "
                    "Off means the tool list is exactly as before.",
    )
    council_member_max_tokens: int = Field(
        default=1000, ge=50, le=8000, validation_alias="AURA_COUNCIL_MEMBER_MAX_TOKENS",
        description="Most tokens a council member may answer with.",
    )
    council_member_temperature: float = Field(
        default=0.5, ge=0.0, le=2.0, validation_alias="AURA_COUNCIL_MEMBER_TEMPERATURE",
        description="Sampling temperature of council member calls.",
    )
    council_member_timeout_seconds: float = Field(
        default=90.0, gt=0.0, le=600.0, validation_alias="AURA_COUNCIL_MEMBER_TIMEOUT_SECONDS",
        description="Time limit of one council member call.",
    )
    diverge_enabled: bool = Field(
        default=False, validation_alias="AURA_DIVERGE_ENABLED",
        description="P2-28: offer the Diverge tools (record_seed_ideas, diverge, record_final_ideas) "
                    "for creative requests. Needs consult_enabled and tier_profiles_enabled. Off means "
                    "the tool list is exactly as before.",
    )
    diverge_seed_count: int = Field(
        default=3, ge=1, le=10, validation_alias="AURA_DIVERGE_SEED_COUNT",
        description="How many obvious ideas L3 records before the helpers are asked.",
    )
    diverge_lens_count: int = Field(
        default=5, ge=1, le=10, validation_alias="AURA_DIVERGE_LENS_COUNT",
        description="Parallel Swift calls (one lens each) in one Diverge run.",
    )
    diverge_ideas_per_lens: int = Field(
        default=3, ge=1, le=10, validation_alias="AURA_DIVERGE_IDEAS_PER_LENS",
        description="Most ideas kept from one helper answer.",
    )
    diverge_idea_max_chars: int = Field(
        default=300, ge=20, le=2000, validation_alias="AURA_DIVERGE_IDEA_MAX_CHARS",
        description="Longest idea text stored (longer is cut).",
    )
    diverge_jaccard: float = Field(
        default=0.6, gt=0.0, le=1.0, validation_alias="AURA_DIVERGE_JACCARD",
        description="Word-set Jaccard above this means two ideas are the same idea (dedupe, and "
                    "overlap of a final idea with L3's own seeds).",
    )
    diverge_exploration_rate: float = Field(
        default=0.2, ge=0.0, le=1.0, validation_alias="AURA_DIVERGE_EXPLORATION_RATE",
        description="Chance that a lens slot is filled uniformly at random instead of by yield.",
    )
    diverge_yield_prior: float = Field(
        default=1.0, gt=0.0, le=100.0, validation_alias="AURA_DIVERGE_YIELD_PRIOR",
        description="Smoothing for lens yield: (survived + prior) / (offered + 2 * prior).",
    )
    diverge_max_final_ideas: int = Field(
        default=8, ge=1, le=50, validation_alias="AURA_DIVERGE_MAX_FINAL_IDEAS",
        description="Most final ideas one run may record.",
    )
    diverge_max_sources: int = Field(
        default=10, ge=1, le=100, validation_alias="AURA_DIVERGE_MAX_SOURCES",
        description="Most source ideas one final idea may cite.",
    )
    task_graphs_enabled: bool = Field(
        default=False,
        validation_alias="AURA_TASK_GRAPHS_ENABLED",
        description="When true (and tier profiles are on and the active profile allows task "
                    "graphs, i.e. Titan), the plan_task tool is offered and callable. "
                    "Off means the tool list is exactly as before.",
    )
    task_graph_parallel: int = Field(
        default=3,
        validation_alias="AURA_TASK_GRAPH_PARALLEL",
        description="Task graph scheduler: research and think nodes that may run at once "
                    "(code nodes have their own limit of 1, D4).",
        ge=1,
        le=16,
    )
    task_code_nodes_enabled: bool = Field(
        default=False,
        validation_alias="AURA_TASK_CODE_NODES_ENABLED",
        description="P2-10: run code nodes (aura-lead in a git worktree, review, owner-approved "
                    "merge). Needs task_graphs_enabled. Off means code nodes fail with the "
                    "P2-09 placeholder reason.",
    )
    task_worktree_root: str = Field(
        default="",
        validation_alias="AURA_TASK_WORKTREE_ROOT",
        description="Directory for code-node git worktrees. Empty means <workspace>/../.aura-worktrees. "
                    "Must not be inside the workspace.",
    )
    task_git_timeout_seconds: float = Field(
        default=60.0,
        validation_alias="AURA_TASK_GIT_TIMEOUT_SECONDS",
        description="Timeout for each git command a code node runs.",
        gt=0.0,
    )
    task_code_node_default_minutes: int = Field(
        default=30,
        validation_alias="AURA_TASK_CODE_NODE_DEFAULT_MINUTES",
        description="Time limit for a code node's sessions (lead, subagents, review) when the "
                    "graph has no time budget. The wait for the merge approval is not limited.",
        ge=1,
    )
    task_merge_poll_seconds: float = Field(
        default=5.0,
        validation_alias="AURA_TASK_MERGE_POLL_SECONDS",
        description="How often a ready_to_merge code node checks its merge decision.",
        gt=0.0,
    )
    task_git_author_name: str = Field(
        default="Aura",
        validation_alias="AURA_TASK_GIT_AUTHOR_NAME",
        description="Author and committer name of the commit Aura makes in a code node's worktree.",
    )
    task_git_author_email: str = Field(
        default="aura@localhost",
        validation_alias="AURA_TASK_GIT_AUTHOR_EMAIL",
        description="Author and committer email of the commit Aura makes in a code node's worktree.",
    )
    review_triggers_enabled: bool = Field(
        default=False,
        validation_alias="AURA_REVIEW_TRIGGERS_ENABLED",
        description="P2-35: standing reviewer skills. Skills with a code-change trigger (path globs, "
                    "content patterns) add their checklist and linked concept cards to a code node's "
                    "aura-review brief when the node's diff matches, and the review must answer every "
                    "item. Also seeds the built-in 'security review' skill. Off means the review brief "
                    "is exactly as before and no diff is read for it.",
    )
    review_checklist_followups: int = Field(
        default=1, ge=0, le=3, validation_alias="AURA_REVIEW_CHECKLIST_FOLLOWUPS",
        description="FU-12: when a review says PASS but left standing-checklist items unanswered, send "
                    "this many follow-up prompts (in the same review session) listing only the missing "
                    "ids. 0 fails such a review at once, as before FU-12.",
    )
    review_trigger_max_diff_chars: int = Field(
        default=200_000, ge=1_000, validation_alias="AURA_REVIEW_TRIGGER_MAX_DIFF_CHARS",
        description="P2-35: the diff text matched against review triggers is cut to this many characters.",
    )
    review_trigger_max_files: int = Field(
        default=300, ge=1, validation_alias="AURA_REVIEW_TRIGGER_MAX_FILES",
        description="P2-35: most changed files of one diff matched against review triggers.",
    )
    review_trigger_max_line_chars: int = Field(
        default=2_000, ge=40, validation_alias="AURA_REVIEW_TRIGGER_MAX_LINE_CHARS",
        description="P2-35: each added diff line is cut to this many characters before content patterns run.",
    )
    review_trigger_max_pattern_chars: int = Field(
        default=200, ge=8, validation_alias="AURA_REVIEW_TRIGGER_MAX_PATTERN_CHARS",
        description="P2-35: longer path globs or content patterns of a skill are ignored.",
    )
    review_trigger_max_skills: int = Field(
        default=3, ge=1, validation_alias="AURA_REVIEW_TRIGGER_MAX_SKILLS",
        description="P2-35: most triggered skills whose checklists go into one review brief.",
    )
    review_trigger_max_items: int = Field(
        default=12, ge=1, validation_alias="AURA_REVIEW_TRIGGER_MAX_ITEMS",
        description="P2-35: most checklist items taken from one triggered skill.",
    )
    review_trigger_max_reasons: int = Field(
        default=5, ge=1, validation_alias="AURA_REVIEW_TRIGGER_MAX_REASONS",
        description="P2-35: most match reasons (file and pattern) listed per triggered skill.",
    )
    review_trigger_max_cards: int = Field(
        default=3, ge=0, validation_alias="AURA_REVIEW_TRIGGER_MAX_CARDS",
        description="P2-35: most linked concept cards added to the review brief per triggered skill.",
    )
    review_trigger_card_max_chars: int = Field(
        default=1_200, ge=100, validation_alias="AURA_REVIEW_TRIGGER_CARD_MAX_CHARS",
        description="P2-35: each linked concept card in the review brief is cut to this many characters.",
    )
    task_research_model: str = Field(
        default="",
        validation_alias="AURA_TASK_RESEARCH_MODEL",
        description="Model for research nodes of a task graph; empty means the active L5 model.",
    )
    task_node_report_max_tokens: int = Field(
        default=800,
        validation_alias="AURA_TASK_NODE_REPORT_MAX_TOKENS",
        description="A task node's report is cut to this many tokens (estimate) with a marker; "
                    "the full transcript stays on the node record.",
        ge=1,
    )
    tier_overrides_path: str = Field(
        default=".aura/tier_overrides.json",
        validation_alias="AURA_TIER_OVERRIDES_PATH",
        description="Per-tier knob overrides, relative to the app directory unless absolute.",
    )
    tier_recall_share: float = Field(
        default=0.3,
        validation_alias="AURA_TIER_RECALL_SHARE",
        description="Share of context_budget_tokens given to recall; history gets the rest.",
        ge=0.0,
        le=1.0,
    )

    l1_routes_enabled: bool = Field(
        default=False,
        validation_alias="AURA_L1_ROUTES_ENABLED",
        description="When true, L1 also returns a route (chat, tool, think, task, teach) and a "
                    "stakes score (P2-06); intent is derived from the route. Off means the "
                    "original L1 prompt and parsing exactly.",
    )

    tool_selection_success_weight: float = Field(
        default=0.2,
        validation_alias="AURA_TOOL_SELECTION_SUCCESS_WEIGHT",
        description="Weight of recent success rate in the tool selection score",
        ge=0.0,
        le=1.0,
    )

    # =========================================================================
    # TOOL LOOP Configuration (W2-31)
    # =========================================================================
    tool_loop_max_rounds: int = Field(
        default=5,
        validation_alias="AURA_TOOL_LOOP_MAX_ROUNDS",
        description="Maximum tool loop rounds before stopping and asking the user to continue. "
                    "With tool_loop_budgets_enabled this is only a deprecated alias of "
                    "tool_loop_safety_rounds.",
        ge=1,
        le=20,
    )
    tool_loop_budgets_enabled: bool = Field(
        default=False,
        validation_alias="AURA_TOOL_LOOP_BUDGETS_ENABLED",
        description="When true, the tool loop ends on time and cost budgets, the no-progress "
                    "guard or the safety breaker instead of a round cap (P2-41). Off means "
                    "tool_loop_max_rounds and the max-rounds suffix exactly.",
    )
    tool_loop_safety_rounds: int = Field(
        default=40,
        validation_alias="AURA_TOOL_LOOP_SAFETY_ROUNDS",
        description="Safety breaker: rounds after which a budgeted tool loop stops and logs an incident",
        ge=1,
        le=1000,
    )
    tool_loop_default_budget_seconds: int = Field(
        default=120,
        validation_alias="AURA_TOOL_LOOP_DEFAULT_BUDGET_SECONDS",
        description="Tool loop time budget per turn when no tier profile supplies one (Core value)",
        ge=1,
    )
    tool_loop_default_budget_usd: float = Field(
        default=0.20,
        validation_alias="AURA_TOOL_LOOP_DEFAULT_BUDGET_USD",
        description="Tool loop cost budget per turn when no tier profile supplies one (Core value); 0 disables",
        ge=0.0,
    )

    @model_validator(mode="after")
    def _max_rounds_feeds_safety_breaker(self) -> "Settings":
        # AURA_TOOL_LOOP_MAX_ROUNDS is a deprecated alias of the safety setting (P2-41):
        # explicitly set (env or .env) and the safety setting is not -> it feeds the breaker.
        fields = self.model_fields_set
        if "tool_loop_max_rounds" in fields and "tool_loop_safety_rounds" not in fields:
            logging.getLogger(__name__).warning(
                "AURA_TOOL_LOOP_MAX_ROUNDS is deprecated; use AURA_TOOL_LOOP_SAFETY_ROUNDS. "
                "Using %d as the safety breaker.", self.tool_loop_max_rounds,
            )
            self.tool_loop_safety_rounds = self.tool_loop_max_rounds
        return self

    # =========================================================================
    # OPENCODE SERVER Configuration (W3-27)
    # =========================================================================
    opencode_command: list[str] = Field(
        default_factory=list,
        validation_alias="AURA_OPENCODE_COMMAND",
        description="Command to run opencode as a JSON list. Empty means ['opencode'] from PATH.",
    )
    opencode_version_pin: str = Field(
        default="2.5.1",
        validation_alias="AURA_OPENCODE_VERSION_PIN",
        description=(
            "Pinned major.minor.patch version (FU-10: 2.5.1). Refuses other major versions and "
            "versions older than the pin; a newer minor/patch starts with a warning."
        ),
    )
    opencode_host: str = Field(
        default="127.0.0.1",
        validation_alias="AURA_OPENCODE_HOST",
        description="Host to bind the opencode server to.",
    )
    opencode_port: int = Field(
        default=0,
        validation_alias="AURA_OPENCODE_PORT",
        description="Port to bind the opencode server to. 0 picks a free port.",
        ge=0,
        le=65535,
    )
    opencode_start_timeout_secs: int = Field(
        default=30,
        validation_alias="AURA_OPENCODE_START_TIMEOUT_SECS",
        description="Timeout in seconds for the opencode server to start and respond to /api/info.",
        ge=1,
        le=300,
    )
    opencode_agent_model: str = Field(
        default="sluice/coder",
        validation_alias="AURA_OPENCODE_AGENT_MODEL",
        description="Model to use for OpenCode agents (the router's coder pool through the sluice provider).",
    )
    opencode_lead_model: str = Field(
        default="",
        validation_alias="AURA_OPENCODE_LEAD_MODEL",
        description="Model for the aura-lead agent of code nodes (P2-10). Empty means opencode_agent_model.",
    )
    opencode_worker_model: str = Field(
        default="",
        validation_alias="AURA_OPENCODE_WORKER_MODEL",
        description="Model for aura-explore, aura-build and aura-review (P2-10). Empty means opencode_agent_model.",
    )
    opencode_config_dir: str = Field(
        default="",
        validation_alias="AURA_OPENCODE_CONFIG_DIR",
        description="Directory for OpenCode config (opencode/opencode.jsonc). Empty means <Aura data dir>/opencode-config.",
    )
    opencode_router_base_url: str = Field(
        default="http://127.0.0.1:8787/v1",
        validation_alias="AURA_OPENCODE_ROUTER_BASE_URL",
        description="Base URL for the sluice provider (OpenCode router).",
    )
    # FU-10: the built-in OpenCode browser needs the desktop app attached, so Aura's
    # headless `opencode serve` gets Playwright MCP instead (aura-build only, "ask").
    opencode_browser_enabled: bool = Field(
        default=True,
        validation_alias="AURA_OPENCODE_BROWSER_ENABLED",
        description="Add the Playwright MCP browser to Aura's generated OpenCode config, for aura-build only (each call asks).",
    )
    opencode_browser_command: list[str] = Field(
        default_factory=lambda: ["npx", "-y", "@playwright/mcp@0.0.86", "--headless", "--isolated"],
        validation_alias="AURA_OPENCODE_BROWSER_COMMAND",
        description="Command (JSON list) for the Playwright MCP server. Add '--browser','msedge' if Chrome is not installed.",
    )

    # =========================================================================
    # WORKSPACES AND DELEGATION Configuration (G3 / W3-29)
    # =========================================================================
    workspaces: dict[str, str] = Field(
        default_factory=dict,
        validation_alias="AURA_WORKSPACES",
        description="JSON object mapping workspace names to absolute paths. "
                    "Workspaces must be explicitly registered; Aura's own source tree "
                    "is NOT a workspace unless registered.",
    )
    delegation_enabled: bool = Field(
        default=False,
        validation_alias="AURA_DELEGATION_ENABLED",
        description="Enable delegation to OpenCode agents. Off by default.",
    )
    delegation_default_tokens: int = Field(
        default=200000,
        validation_alias="AURA_DELEGATION_DEFAULT_TOKENS",
        description="Default token budget for delegated tasks.",
        ge=1000,
    )
    delegation_default_minutes: int = Field(
        default=30,
        validation_alias="AURA_DELEGATION_DEFAULT_MINUTES",
        description="Default time budget in minutes for delegated tasks.",
        ge=1,
        le=1440,
    )
    # =========================================================================
    # DELEGATION CONTROLS (G4-01)
    # =========================================================================
    delegation_guidance_max_chars: int = Field(
        default=4000,
        description="Longest guidance text the /delegations guidance route accepts.",
        ge=1,
    )
    delegation_closed_list_limit: int = Field(
        default=50,
        description="How many closed delegations GET /delegations returns.",
        ge=1,
    )
    delegation_list_steps_limit: int = Field(
        default=20,
        description="How many recent steps GET /delegations shows per task.",
        ge=1,
    )
    # G4-02: blocker monitor, heartbeat, re-attach
    delegation_error_streak: int = Field(
        default=3,
        validation_alias="AURA_DELEGATION_ERROR_STREAK",
        description="Failed tool events in a row that raise a blocker.",
        ge=1,
    )
    delegation_repeat_limit: int = Field(
        default=4,
        validation_alias="AURA_DELEGATION_REPEAT_LIMIT",
        description="Times the same tool with the same arguments may run in one task before a blocker.",
        ge=2,
    )
    delegation_budget_warn_fraction: float = Field(
        default=0.8,
        validation_alias="AURA_DELEGATION_BUDGET_WARN_FRACTION",
        description="Fraction of the time or token budget at which a blocker is raised (the 100% stop is separate).",
        gt=0.0,
        le=1.0,
    )
    delegation_heartbeat_seconds: float = Field(
        default=60.0,
        validation_alias="AURA_DELEGATION_HEARTBEAT_SECONDS",
        description="Seconds between 'still working' status steps while a delegation runs.",
        gt=0.0,
    )
    delegation_blocker_recent_steps: int = Field(
        default=5,
        validation_alias="AURA_DELEGATION_BLOCKER_RECENT_STEPS",
        description="Recent step summaries included in a blocker decision and in the suggestion prompt.",
        ge=1,
    )
    policy_table: dict[str, dict[str, str]] = Field(
        default_factory=lambda: {
            "owner": {"read": "allow", "write": "allow", "execute": "ask", "send": "ask"},
            "trusted": {"read": "allow", "write": "deny", "execute": "deny", "send": "deny"},
            "guest": {"read": "deny", "write": "deny", "execute": "deny", "send": "deny"},
        },
        validation_alias="AURA_POLICY_TABLE",
        description="Policy table keyed by role, mapping risk class to decision "
                    "('allow', 'ask', 'deny'). Default follows PRD 11.3 recommendation.",
    )

    # =========================================================================
    # IDE / CODE EXECUTION Configuration
    # =========================================================================
    aura_workspace_path: str = Field(
        default="",
        validation_alias="AURA_WORKSPACE_PATH",
        description="Path to Aura's workspace directory for code projects",
    )
    code_execution_enabled: bool = Field(
        default=False,
        validation_alias="AURA_CODE_EXECUTION_ENABLED",
        description="Enable sandboxed code execution for Aura",
    )
    code_execution_timeout: int = Field(
        default=30,
        validation_alias="AURA_CODE_EXECUTION_TIMEOUT",
        description="Timeout in seconds for code execution",
        ge=5,
        le=300,
    )

    # =========================================================================
    # DISCORD BOT Configuration
    # =========================================================================
    discord_enabled: bool = Field(
        default=False,
        validation_alias="AURA_DISCORD_ENABLED",
        description="Enable Discord bot integration. Requires a valid bot token.",
    )
    discord_bot_token: str = Field(
        default="",
        validation_alias="AURA_DISCORD_BOT_TOKEN",
        description="Discord Bot Token from https://discord.com/developers/applications",
    )
    discord_command_prefix: str = Field(
        default="!aura",
        validation_alias="AURA_DISCORD_COMMAND_PREFIX",
        description="Prefix for Discord bot commands (e.g., !aura chat, !aura status)",
    )
    discord_allowed_channels: str = Field(
        default="",
        validation_alias="AURA_DISCORD_ALLOWED_CHANNELS",
        description="Comma-separated list of Discord channel IDs the bot is allowed to respond in. Empty = all channels.",
    )
    discord_max_message_length: int = Field(
        default=2000,
        validation_alias="AURA_DISCORD_MAX_MESSAGE_LENGTH",
        description="Maximum length of Discord messages (Discord limit: 2000). Longer responses are split.",
        ge=100,
        le=2000,
    )
    discord_stream_responses: bool = Field(
        default=True,
        validation_alias="AURA_DISCORD_STREAM_RESPONSES",
        description="Send streaming 'Aura is typing...' indicators while processing",
    )
    discord_active_mode: bool = Field(
        default=False,
        validation_alias="AURA_DISCORD_ACTIVE_MODE",
        description="When enabled, Aura actively participates in allowed channels "
                    "(responds to ALL messages, not just @mentions/commands). "
                    "Uses a cooldown to avoid spam.",
    )
    discord_active_cooldown_seconds: float = Field(
        default=30.0,
        validation_alias="AURA_DISCORD_ACTIVE_COOLDOWN_SECONDS",
        description="Minimum seconds between unprompted responses in active mode (per channel).",
        ge=5.0,
        le=300.0,
    )
    discord_owner_ids: str = Field(
        default="",
        validation_alias="AURA_DISCORD_OWNER_IDS",
        description="Comma-separated Discord user ids that act as the owner role for tool "
                    "execution. Other Discord users are treated as guests and cannot "
                    "trigger tool calls.",
    )

    # =========================================================================
    # OUTCOME SIGNALS (G5-03)
    # =========================================================================

    outcome_signals_enabled: bool = Field(
        default=False,
        validation_alias="AURA_OUTCOME_SIGNALS_ENABLED",
        description="Replace the hard-coded per-turn success with a real outcome signal.",
    )
    outcome_rephrase_turns: int = Field(
        default=2,
        validation_alias="AURA_OUTCOME_REPHRASE_TURNS",
        description="How many earlier owner turns a rephrase or correction can mark negative.",
        ge=1,
        le=10,
    )
    outcome_rephrase_similarity: float = Field(
        default=0.8,
        validation_alias="AURA_OUTCOME_REPHRASE_SIMILARITY",
        description="Cosine of two owner message embeddings that counts as a rephrase.",
    )
    outcome_rephrase_overlap: float = Field(
        default=0.6,
        validation_alias="AURA_OUTCOME_REPHRASE_OVERLAP",
        description="Content-word overlap of two owner messages that counts as a rephrase.",
    )

    # =========================================================================
    # BEHAVIOUR (B1..B5)
    # =========================================================================

    autonomy_default_level: str = Field(
        default="important",
        validation_alias="AURA_AUTONOMY_DEFAULT_LEVEL",
        description=(
            "Initial autonomy level (P2-33): 0 to 3, or a legacy name "
            "(silent = 0, important = 1, open = 3)."
        ),
        pattern="^(silent|important|open|[0-3])$",
    )
    quiet_hours_start: str = Field(
        default="22:00",
        validation_alias="AURA_QUIET_HOURS_START",
        description="Local HH:MM when quiet hours begin (app_timezone).",
    )
    quiet_hours_end: str = Field(
        default="08:00",
        validation_alias="AURA_QUIET_HOURS_END",
        description="Local HH:MM when quiet hours end (app_timezone).",
    )

    autonomy_enabled: bool = Field(
        default=False,
        validation_alias="AURA_AUTONOMY_ENABLED",
        description="Master flag for any unprompted delivery.",
    )

    # P2-33: autonomy slider daily budgets (Phase 2 plan, Part 11), per local day in
    # app_timezone. A level's budget applies at that effective level only.
    autonomy_budget_exempt_kinds: list[str] = Field(
        default=["needs_decision"], validation_alias="AURA_AUTONOMY_BUDGET_EXEMPT_KINDS",
        description=(
            "FU-08: delivered kinds that still need their autonomy level but spend no daily "
            "message budget, so an approval request is never held to the next day."
        ),
    )
    autonomy_budget_messages_level1: int = Field(
        default=3, ge=0, validation_alias="AURA_AUTONOMY_BUDGET_MESSAGES_LEVEL1",
        description="Self-started messages per day at autonomy level 1 (Attentive).",
    )
    autonomy_budget_messages_level2: int = Field(
        default=6, ge=0, validation_alias="AURA_AUTONOMY_BUDGET_MESSAGES_LEVEL2",
        description="Self-started messages per day at autonomy level 2 (Proactive).",
    )
    autonomy_budget_messages_level3: int = Field(
        default=10, ge=0, validation_alias="AURA_AUTONOMY_BUDGET_MESSAGES_LEVEL3",
        description="Self-started messages per day at autonomy level 3 (Autonomous).",
    )
    autonomy_budget_sage_calls_level2: int = Field(
        default=5, ge=0, validation_alias="AURA_AUTONOMY_BUDGET_SAGE_CALLS_LEVEL2",
        description="Self-started Sage calls per day at autonomy level 2.",
    )
    autonomy_budget_sage_calls_level3: int = Field(
        default=10, ge=0, validation_alias="AURA_AUTONOMY_BUDGET_SAGE_CALLS_LEVEL3",
        description="Self-started Sage calls per day at autonomy level 3.",
    )
    autonomy_budget_task_graphs_level3: int = Field(
        default=1, ge=0, validation_alias="AURA_AUTONOMY_BUDGET_TASK_GRAPHS_LEVEL3",
        description="Self-started task graphs per day at autonomy level 3.",
    )

    workspace_enabled: bool = Field(
        default=False,
        validation_alias="AURA_WORKSPACE_ENABLED",
        description="Behaviour workspace (B2).",
    )
    workspace_max_proposals: int = Field(
        default=50,
        validation_alias="AURA_WORKSPACE_MAX_PROPOSALS",
        description="Maximum number of proposals to keep in the workspace.",
        ge=1,
    )
    workspace_cost_weight_tokens: float = Field(
        default=0.4,
        validation_alias="AURA_WORKSPACE_COST_WEIGHT_TOKENS",
        description="Weight of normalised token cost in the attention cost score (B2-03).",
        ge=0.0,
    )
    workspace_cost_weight_seconds: float = Field(
        default=0.3,
        validation_alias="AURA_WORKSPACE_COST_WEIGHT_SECONDS",
        description="Weight of normalised seconds cost in the attention cost score (B2-03).",
        ge=0.0,
    )
    workspace_cost_weight_risk: float = Field(
        default=0.3,
        validation_alias="AURA_WORKSPACE_COST_WEIGHT_RISK",
        description="Weight of the risk rank in the attention cost score (B2-03).",
        ge=0.0,
    )
    workspace_cost_ref_tokens: int = Field(
        default=4000,
        validation_alias="AURA_WORKSPACE_COST_REF_TOKENS",
        description="Token cost that normalises to 1.0 in the attention cost score (B2-03).",
        ge=1,
    )
    workspace_cost_ref_seconds: float = Field(
        default=120.0,
        validation_alias="AURA_WORKSPACE_COST_REF_SECONDS",
        description="Seconds cost that normalises to 1.0 in the attention cost score (B2-03).",
        gt=0.0,
    )
    workspace_cost_epsilon: float = Field(
        default=0.05,
        validation_alias="AURA_WORKSPACE_COST_EPSILON",
        description="Floor for cost_score so free proposals do not score infinitely (B2-03).",
        gt=0.0,
    )
    workspace_fallback_seconds: float = Field(
        default=300.0,
        validation_alias="AURA_WORKSPACE_FALLBACK_SECONDS",
        description="Slow fallback interval: only checks nothing is stuck, posts nothing, no model (B2-04).",
        gt=0.0,
    )

    drives_enabled: bool = Field(
        default=False,
        validation_alias="AURA_DRIVES_ENABLED",
        description="Drives (B2).",
    )

    goals_v2_enabled: bool = Field(
        default=False,
        validation_alias="AURA_GOALS_V2_ENABLED",
        description="Goals v2 (B3).",
    )

    goal_stall_days: int = Field(
        default=7,
        validation_alias="AURA_GOAL_STALL_DAYS",
        description="Days without evidence after which an active goal becomes abandoned (B3-03).",
        ge=1,
    )

    # --- Goals v3 (P2-32) ---
    goals_v3_enabled: bool = Field(
        default=False, validation_alias="AURA_GOALS_V3_ENABLED",
        description="P2-32: refine_goal, Sage milestone plan at crystal, milestone evidence checks, "
                    "orphan and conflict flags. Off means goals behave as before.",
    )
    goals_v3_orphan_days: int = Field(
        default=14, ge=1, validation_alias="AURA_GOALS_V3_ORPHAN_DAYS",
        description="Days without evidence after which a goal with no link to Mai or to an approved "
                    "Aura goal is flagged on the agenda for pruning (once).",
    )
    goals_v3_milestone_max: int = Field(
        default=6, ge=1, le=20, validation_alias="AURA_GOALS_V3_MILESTONE_MAX",
        description="Most milestones kept from the Sage plan of one goal.",
    )
    goals_v3_plan_retry_hours: float = Field(
        default=24.0, gt=0.0, validation_alias="AURA_GOALS_V3_PLAN_RETRY_HOURS",
        description="Hours before a failed Sage milestone plan is tried again (one call per attempt).",
    )
    goals_v3_swift_min_hours: float = Field(
        default=24.0, gt=0.0, validation_alias="AURA_GOALS_V3_SWIFT_MIN_HOURS",
        description="Least hours between two Swift calls about the same goal (evidence or conflict).",
    )
    goals_v3_call_max_tokens: int = Field(
        default=1200, ge=100, le=8000, validation_alias="AURA_GOALS_V3_CALL_MAX_TOKENS",
        description="Most tokens of a Sage plan or Swift check answer.",
    )
    goals_v3_call_temperature: float = Field(
        default=0.2, ge=0.0, le=2.0, validation_alias="AURA_GOALS_V3_CALL_TEMPERATURE",
        description="Sampling temperature of the goal Sage and Swift calls.",
    )
    goals_v3_call_timeout_seconds: float = Field(
        default=90.0, gt=0.0, le=600.0, validation_alias="AURA_GOALS_V3_CALL_TIMEOUT_SECONDS",
        description="Time limit of one goal Sage or Swift call.",
    )
    goals_v3_commit_scan_max: int = Field(
        default=200, ge=1, le=5000, validation_alias="AURA_GOALS_V3_COMMIT_SCAN_MAX",
        description="Most recent commits scanned by a commit evidence spec.",
    )

    pursuit_max_minutes: int = Field(
        default=120,
        validation_alias="AURA_PURSUIT_MAX_MINUTES",
        description="Largest minutes budget request_pursuit accepts (B3-05).",
        ge=1,
    )

    pursuit_max_tokens: int = Field(
        default=200000,
        validation_alias="AURA_PURSUIT_MAX_TOKENS",
        description="Largest token budget request_pursuit accepts (B3-05).",
        ge=1,
    )

    pursuit_grant_hours: int = Field(
        default=24,
        validation_alias="AURA_PURSUIT_GRANT_HOURS",
        description="Hours an owner-approved pursuit grant lives (B3-05).",
        ge=1,
    )

    curiosity_enabled: bool = Field(
        default=False,
        validation_alias="AURA_CURIOSITY_ENABLED",
        description="Curiosity (B4).",
    )

    curiosity_recent_episodes: int = Field(
        default=20,
        validation_alias="AURA_CURIOSITY_RECENT_EPISODES",
        description="Number of recent episodes whose entities count as recent topics (B4-01).",
        ge=1,
    )

    curiosity_min_score: float = Field(
        default=0.05,
        validation_alias="AURA_CURIOSITY_MIN_SCORE",
        description="Questions scoring below this are parked, not investigated (B4-01).",
        ge=0.0,
    )

    curiosity_search_low_tractability: float = Field(
        default=0.2,
        validation_alias="AURA_CURIOSITY_SEARCH_LOW_TRACTABILITY",
        description="Tractability of a question with no better route than search (B4-01).",
        ge=0.0,
        le=1.0,
    )

    curiosity_random_choice: bool = Field(
        default=False,
        validation_alias="AURA_CURIOSITY_RANDOM_CHOICE",
        description="Ablation: choose among questions above the minimum at random, not by score (B4-01).",
    )

    # Curiosity daily budgets (B4-03)
    curiosity_daily_investigations: int = Field(
        default=3,
        validation_alias="AURA_CURIOSITY_DAILY_INVESTIGATIONS",
        description="Maximum investigations per local day (B4-03).",
        ge=0,
    )
    curiosity_daily_tokens: int = Field(
        default=200000,
        validation_alias="AURA_CURIOSITY_DAILY_TOKENS",
        description="Maximum tokens per local day for curiosity (B4-03).",
        ge=0,
    )
    curiosity_daily_spend_usd: float = Field(
        default=0.0,
        validation_alias="AURA_CURIOSITY_DAILY_SPEND_USD",
        description="Maximum USD spend per local day for curiosity. 0 = only free routes (B4-03).",
        ge=0.0,
    )
    curiosity_free_models: list[str] = Field(
        default_factory=list,
        validation_alias="AURA_CURIOSITY_FREE_MODELS",
        description="Models that cost nothing, as a JSON list. With AURA_CURIOSITY_DAILY_SPEND_USD=0 "
                    "she investigates only with one of these or a local/ model (BH-02).",
    )

    investigation_max_tokens: int = Field(
        default=20000,
        validation_alias="AURA_INVESTIGATION_MAX_TOKENS",
        description="Estimated token ceiling for one investigation (B4-02).",
        ge=1,
    )
    investigation_max_tool_calls: int = Field(
        default=8,
        validation_alias="AURA_INVESTIGATION_MAX_TOOL_CALLS",
        description="Tool call ceiling for one investigation (B4-02).",
        ge=1,
    )
    investigation_max_minutes: float = Field(
        default=5.0,
        validation_alias="AURA_INVESTIGATION_MAX_MINUTES",
        description="Active-time ceiling for one investigation, pauses excluded (B4-02).",
        gt=0.0,
    )
    investigation_model: str = Field(
        default="",
        validation_alias="AURA_INVESTIGATION_MODEL",
        description="Model for investigations. Empty uses the active L2 model (B4-02).",
    )
    investigation_pause_poll_seconds: float = Field(
        default=0.1,
        validation_alias="AURA_INVESTIGATION_PAUSE_POLL_SECONDS",
        description="How often a running investigation checks its pause token (B4-02).",
        gt=0.0,
    )
    investigation_max_findings: int = Field(
        default=5,
        validation_alias="AURA_INVESTIGATION_MAX_FINDINGS",
        description="Most facts one investigation report is split into (B4-02).",
        ge=1,
    )
    finding_share_relevance: float = Field(
        default=0.5,
        validation_alias="AURA_FINDING_SHARE_RELEVANCE",
        description="Minimum relevance score for a finding to create a share proposal (B4-04).",
        ge=0.0,
        le=1.0,
    )
    finding_expiry_hours: int = Field(
        default=72,
        validation_alias="AURA_FINDING_EXPIRY_HOURS",
        description="Hours after which finding agenda items expire (B4-04).",
        ge=1,
    )
    memory_external_confidence: float = Field(
        default=0.6,
        validation_alias="AURA_MEMORY_EXTERNAL_CONFIDENCE",
        description="Confidence for a fact found by an investigation outside the conversation (B4-02).",
        ge=0.0,
        le=1.0,
    )

    interruptibility_model_enabled: bool = Field(
        default=False,
        validation_alias="AURA_INTERRUPTIBILITY_MODEL_ENABLED",
        description="Interruptibility model (B5).",
    )

    dismissal_learning_enabled: bool = Field(
        default=False,
        validation_alias="AURA_DISMISSAL_LEARNING_ENABLED",
        description="Learn from dismissed items (B5).",
    )

    interrupt_typing_factor: float = Field(
        default=0.1,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_TYPING_FACTOR",
        description="Interruptibility factor while the owner is typing or active in the app (B5-01).",
    )

    interrupt_watching_factor: float = Field(
        default=0.3,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_WATCHING_FACTOR",
        description="Interruptibility factor while a delegated task runs and the owner watches its page (B5-01).",
    )

    interrupt_rise_seconds: float = Field(
        default=300.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_RISE_SECONDS",
        description="Seconds after an owner message over which the curve rises to 1 (B5-01).",
    )

    interrupt_absence_hours: float = Field(
        default=8.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_ABSENCE_HOURS",
        description="Hours of absence after which the curve starts to fall (B5-01).",
    )

    interrupt_absence_fall_hours: float = Field(
        default=16.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_ABSENCE_FALL_HOURS",
        description="Hours over which the curve falls to its floor once absence starts (B5-01).",
    )

    interrupt_curve_floor: float = Field(
        default=0.2,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_CURVE_FLOOR",
        description="Curve value just after an owner message and after a long absence (B5-01).",
    )

    interrupt_active_seconds: float = Field(
        default=30.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_ACTIVE_SECONDS",
        description="Seconds after the last app interaction that count as active now (B5-01).",
    )

    interrupt_typing_stale_seconds: float = Field(
        default=60.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_TYPING_STALE_SECONDS",
        description="A typing flag older than this is ignored (B5-01).",
    )

    interrupt_dismissal_penalty: float = Field(
        default=0.3,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_DISMISSAL_PENALTY",
        description="Penalty per recent dismissal, before decay (B5-01).",
    )

    interrupt_dismissal_halflife_seconds: float = Field(
        default=3600.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_DISMISSAL_HALFLIFE_SECONDS",
        description="Half-life of a dismissal penalty (B5-01).",
    )

    interrupt_fixed_cooldown_seconds: float = Field(
        default=600.0,
        ge=0.0,
        validation_alias="AURA_INTERRUPT_FIXED_COOLDOWN_SECONDS",
        description="Ablation control: no unprompted message within this many seconds of owner activity when the model is off (B5-01).",
    )

    delivery_threshold_finding: float = Field(
        default=0.3,
        ge=0.0,
        validation_alias="AURA_DELIVERY_THRESHOLD_FINDING",
        description="Deliver a finding item when effective priority x interruptibility reaches this (B5-02).",
    )
    delivery_threshold_task_done: float = Field(
        default=0.25,
        ge=0.0,
        validation_alias="AURA_DELIVERY_THRESHOLD_TASK_DONE",
        description="Deliver a task_done item when effective priority x interruptibility reaches this (B5-02).",
    )
    delivery_threshold_needs_decision: float = Field(
        default=0.15,
        ge=0.0,
        validation_alias="AURA_DELIVERY_THRESHOLD_NEEDS_DECISION",
        description="Deliver a needs_decision item when effective priority x interruptibility reaches this (B5-02).",
    )
    delivery_threshold_question_for_you: float = Field(
        default=0.3,
        ge=0.0,
        validation_alias="AURA_DELIVERY_THRESHOLD_QUESTION_FOR_YOU",
        description="Deliver a question_for_you item when effective priority x interruptibility reaches this (B5-02).",
    )
    delivery_threshold_reminder: float = Field(
        default=0.2,
        ge=0.0,
        validation_alias="AURA_DELIVERY_THRESHOLD_REMINDER",
        description="Deliver a reminder item when effective priority x interruptibility reaches this (B5-02).",
    )
    delivery_threshold_observation: float = Field(
        default=0.4,
        ge=0.0,
        validation_alias="AURA_DELIVERY_THRESHOLD_OBSERVATION",
        description="Deliver a observation item when effective priority x interruptibility reaches this (B5-02).",
    )
    delivery_refractory_seconds: float = Field(
        default=900.0,
        ge=0.0,
        validation_alias="AURA_DELIVERY_REFRACTORY_SECONDS",
        description="After a delivery, no other unprompted message for this long; items wait (B5-02).",
    )

    dismissal_ease_step: float = Field(
        default=0.02,
        ge=0.0,
        validation_alias="AURA_DISMISSAL_EASE_STEP",
        description="Threshold drop for a kind on acknowledgement (B5-03).",
    )

    dismissal_raise_step: float = Field(
        default=0.05,
        ge=0.0,
        validation_alias="AURA_DISMISSAL_RAISE_STEP",
        description="Threshold rise for a kind on dismissal or ignore (B5-03).",
    )

    dismissal_threshold_floor: float = Field(
        default=-0.2,
        validation_alias="AURA_DISMISSAL_THRESHOLD_FLOOR",
        description="Lowest learned threshold delta (B5-03).",
    )

    dismissal_threshold_ceiling: float = Field(
        default=0.4,
        validation_alias="AURA_DISMISSAL_THRESHOLD_CEILING",
        description="Highest learned threshold delta (B5-03).",
    )

    dismissal_mute_after: int = Field(
        default=3,
        ge=1,
        validation_alias="AURA_DISMISSAL_MUTE_AFTER",
        description="Consecutive dismissals that mute a kind (B5-03).",
    )

    dismissal_mute_seconds: float = Field(
        default=86400.0,
        ge=0.0,
        validation_alias="AURA_DISMISSAL_MUTE_SECONDS",
        description="How long a learned mute lasts (B5-03).",
    )

    agenda_ignore_hours: float = Field(
        default=24.0,
        ge=0.0,
        validation_alias="AURA_AGENDA_IGNORE_HOURS",
        description="A delivered item unanswered this long is expired and counted as ignored (B5-03).",
    )

    # Agenda priority decay per hour, per kind (B1-02)
    agenda_decay_per_hour_finding: float = Field(
        default=0.02,
        ge=0.0,
        validation_alias="AURA_AGENDA_DECAY_PER_HOUR_FINDING",
        description="Hourly exponential decay rate of agenda priority for kind finding.",
    )
    agenda_decay_per_hour_task_done: float = Field(
        default=0.01,
        ge=0.0,
        validation_alias="AURA_AGENDA_DECAY_PER_HOUR_TASK_DONE",
        description="Hourly exponential decay rate of agenda priority for kind task_done.",
    )
    agenda_decay_per_hour_needs_decision: float = Field(
        default=0.0,
        ge=0.0,
        validation_alias="AURA_AGENDA_DECAY_PER_HOUR_NEEDS_DECISION",
        description="Hourly exponential decay rate of agenda priority for kind needs_decision.",
    )
    agenda_decay_per_hour_question_for_you: float = Field(
        default=0.01,
        ge=0.0,
        validation_alias="AURA_AGENDA_DECAY_PER_HOUR_QUESTION_FOR_YOU",
        description="Hourly exponential decay rate of agenda priority for kind question_for_you.",
    )
    agenda_decay_per_hour_reminder: float = Field(
        default=0.0,
        ge=0.0,
        validation_alias="AURA_AGENDA_DECAY_PER_HOUR_REMINDER",
        description="Hourly exponential decay rate of agenda priority for kind reminder.",
    )
    agenda_decay_per_hour_observation: float = Field(
        default=0.05,
        ge=0.0,
        validation_alias="AURA_AGENDA_DECAY_PER_HOUR_OBSERVATION",
        description="Hourly exponential decay rate of agenda priority for kind observation.",
    )

    agenda_fallback_seconds: float = Field(
        default=300.0,
        gt=0.0,
        validation_alias="AURA_AGENDA_FALLBACK_SECONDS",
        description="Fallback check interval for stuck agenda items (delivery is event-driven).",
    )
    agenda_message_priority: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_AGENDA_MESSAGE_PRIORITY",
        description="Effective priority at or above which a delivered agenda item publishes aura_message.",
    )

    aura_ws_aura_enabled: bool = Field(
        default=False,
        validation_alias="AURA_WS_AURA_ENABLED",
        description="Enable the /ws/aura owner channel. Off: the socket closes with 1008 and publish sends nothing.",
    )
    aura_channel_buffer: int = Field(
        default=200,
        ge=1,
        validation_alias="AURA_CHANNEL_BUFFER",
        description="Recent channel events kept for catch-up (ring buffer size).",
    )
    aura_channel_ping_seconds: float = Field(
        default=30.0,
        gt=0.0,
        validation_alias="AURA_CHANNEL_PING_SECONDS",
        description="Idle seconds before /ws/aura sends a ping.",
    )

    # Drives (B2-01): per-event deltas, drift and emotion modulation
    drive_baseline: float = Field(
        default=0.3, ge=0.0, le=1.0,
        validation_alias="AURA_DRIVE_BASELINE",
        description="Level every drive drifts toward (also the initial level).",
    )
    drive_decay_per_hour: float = Field(
        default=0.1, ge=0.0,
        validation_alias="AURA_DRIVE_DECAY_PER_HOUR",
        description="Hourly exponential rate at which a drive drifts back to baseline.",
    )
    drive_emotion_modulation_enabled: bool = Field(
        default=False,
        validation_alias="AURA_DRIVE_EMOTION_MODULATION_ENABLED",
        description="Let emotions scale drive gains by a factor in [0.8, 1.2].",
    )
    drive_emotion_span: float = Field(
        default=0.4, ge=0.0,
        validation_alias="AURA_DRIVE_EMOTION_SPAN",
        description="Width of the emotion factor around 1.0 (0.4 gives 0.8 to 1.2; clamped in code).",
    )
    drive_consolidation_debt_cap: int = Field(
        default=50, ge=1,
        validation_alias="AURA_DRIVE_CONSOLIDATION_DEBT_CAP",
        description="Most pending episodes counted per consolidation_debt event.",
    )
    drive_delta_question_opened_curiosity: float = Field(
        default=0.05,
        validation_alias="AURA_DRIVE_DELTA_QUESTION_OPENED_CURIOSITY",
        description="Change to the curiosity drive on event question_opened.",
    )
    drive_delta_question_resolved_curiosity: float = Field(
        default=-0.08,
        validation_alias="AURA_DRIVE_DELTA_QUESTION_RESOLVED_CURIOSITY",
        description="Change to the curiosity drive on event question_resolved.",
    )
    drive_delta_question_resolved_competence: float = Field(
        default=0.05,
        validation_alias="AURA_DRIVE_DELTA_QUESTION_RESOLVED_COMPETENCE",
        description="Change to the competence drive on event question_resolved.",
    )
    drive_delta_prediction_failed_curiosity: float = Field(
        default=0.06,
        validation_alias="AURA_DRIVE_DELTA_PREDICTION_FAILED_CURIOSITY",
        description="Change to the curiosity drive on event prediction_failed.",
    )
    drive_delta_prediction_failed_coherence: float = Field(
        default=0.04,
        validation_alias="AURA_DRIVE_DELTA_PREDICTION_FAILED_COHERENCE",
        description="Change to the coherence drive on event prediction_failed.",
    )
    drive_delta_prediction_failed_competence: float = Field(
        default=-0.05,
        validation_alias="AURA_DRIVE_DELTA_PREDICTION_FAILED_COMPETENCE",
        description="Change to the competence drive on event prediction_failed.",
    )
    drive_delta_goal_unfinished_tick_competence: float = Field(
        default=0.02,
        validation_alias="AURA_DRIVE_DELTA_GOAL_UNFINISHED_TICK_COMPETENCE",
        description="Change to the competence drive on event goal_unfinished_tick.",
    )
    drive_delta_task_done_competence: float = Field(
        default=-0.06,
        validation_alias="AURA_DRIVE_DELTA_TASK_DONE_COMPETENCE",
        description="Change to the competence drive on event task_done.",
    )
    drive_delta_task_done_rest: float = Field(
        default=0.03,
        validation_alias="AURA_DRIVE_DELTA_TASK_DONE_REST",
        description="Change to the rest drive on event task_done.",
    )
    drive_delta_finding_pending_connection: float = Field(
        default=0.04,
        validation_alias="AURA_DRIVE_DELTA_FINDING_PENDING_CONNECTION",
        description="Change to the connection drive on event finding_pending.",
    )
    drive_delta_finding_delivered_connection: float = Field(
        default=-0.08,
        validation_alias="AURA_DRIVE_DELTA_FINDING_DELIVERED_CONNECTION",
        description="Change to the connection drive on event finding_delivered.",
    )
    drive_delta_exchange_happened_connection: float = Field(
        default=-0.05,
        validation_alias="AURA_DRIVE_DELTA_EXCHANGE_HAPPENED_CONNECTION",
        description="Change to the connection drive on event exchange_happened.",
    )
    drive_delta_contradiction_open_coherence: float = Field(
        default=0.06,
        validation_alias="AURA_DRIVE_DELTA_CONTRADICTION_OPEN_COHERENCE",
        description="Change to the coherence drive on event contradiction_open.",
    )
    drive_delta_contradiction_settled_coherence: float = Field(
        default=-0.08,
        validation_alias="AURA_DRIVE_DELTA_CONTRADICTION_SETTLED_COHERENCE",
        description="Change to the coherence drive on event contradiction_settled.",
    )
    drive_delta_dream_completed_rest: float = Field(
        default=-0.15,
        validation_alias="AURA_DRIVE_DELTA_DREAM_COMPLETED_REST",
        description="Change to the rest drive on event dream_completed.",
    )
    drive_delta_dream_completed_coherence: float = Field(
        default=-0.03,
        validation_alias="AURA_DRIVE_DELTA_DREAM_COMPLETED_COHERENCE",
        description="Change to the coherence drive on event dream_completed.",
    )
    drive_delta_consolidation_debt_rest: float = Field(
        default=0.002,
        validation_alias="AURA_DRIVE_DELTA_CONSOLIDATION_DEBT_REST",
        description="Change to the rest drive on event consolidation_debt.",
    )

    agenda_offer_limit: int = Field(
        default=3,
        ge=1,
        validation_alias="AURA_AGENDA_OFFER_LIMIT",
        description="Most pending agenda items offered inside one owner reply (B5-04).",
    )
    agenda_offer_timeout_ms: int = Field(
        default=50,
        ge=1,
        validation_alias="AURA_AGENDA_OFFER_TIMEOUT_MS",
        description="Time bound for the one indexed query that finds offerable items (B5-04).",
    )
    agenda_offer_scan: int = Field(
        default=40,
        ge=1,
        validation_alias="AURA_AGENDA_OFFER_SCAN",
        description="Most recent pending items scanned for overlap per owner turn (B5-04).",
    )

    # P2-15a: turn trace (Mind Inspector turn view). Names, counts and timings only.
    turn_trace_enabled: bool = Field(
        default=False,
        validation_alias="AURA_TURN_TRACE_ENABLED",
        description="P2-15a: record one turn_trace row per chat turn (spans with timings, models, "
                    "tokens and cost; tokens per prompt block). Collected in memory, written once in "
                    "the background. Off means no records and the turn is unchanged.",
    )
    turn_trace_keep_last: int = Field(
        default=500,
        ge=1,
        validation_alias="AURA_TURN_TRACE_KEEP_LAST",
        description="Most turn_trace rows kept; older rows are deleted on each write (P2-15a).",
    )
    turn_trace_keep_days: int = Field(
        default=14,
        ge=1,
        validation_alias="AURA_TURN_TRACE_KEEP_DAYS",
        description="turn_trace rows older than this many days are deleted on each write (P2-15a).",
    )
    turn_trace_max_spans: int = Field(
        default=400,
        ge=10,
        validation_alias="AURA_TURN_TRACE_MAX_SPANS",
        description="Most spans kept for one turn; later spans are counted but dropped (P2-15a).",
    )
    inspector_turns_default_limit: int = Field(
        default=20,
        ge=1,
        validation_alias="AURA_INSPECTOR_TURNS_DEFAULT_LIMIT",
        description="Page size of GET /inspector/turns when no limit is given (P2-15a).",
    )
    inspector_turns_max_limit: int = Field(
        default=100,
        ge=1,
        validation_alias="AURA_INSPECTOR_TURNS_MAX_LIMIT",
        description="Largest page size GET /inspector/turns accepts (P2-15a).",
    )

    # P2-22: Striatum featurizer (pure, no model call). Sizes and caps of the situation vector.
    striatum_hash_bits: int = Field(
        default=18,
        ge=8,
        le=30,
        validation_alias="AURA_STRIATUM_HASH_BITS",
        description="P2-22: features are hashed into 2**bits dimensions.",
    )
    striatum_max_chars: int = Field(
        default=4000,
        ge=50,
        validation_alias="AURA_STRIATUM_MAX_CHARS",
        description="P2-22: only the first N characters of the message are featurized.",
    )
    striatum_max_words: int = Field(
        default=160,
        ge=1,
        validation_alias="AURA_STRIATUM_MAX_WORDS",
        description="P2-22: most distinct words (and the same count of word pairs) per turn.",
    )
    striatum_max_word_len: int = Field(
        default=24,
        ge=2,
        validation_alias="AURA_STRIATUM_MAX_WORD_LEN",
        description="P2-22: words are cut to this many characters before hashing.",
    )
    striatum_min_word_len: int = Field(
        default=2,
        ge=1,
        validation_alias="AURA_STRIATUM_MIN_WORD_LEN",
        description="P2-22: shorter words are ignored.",
    )
    striatum_max_entities: int = Field(
        default=8,
        ge=0,
        validation_alias="AURA_STRIATUM_MAX_ENTITIES",
        description="P2-22: most recall-packet entities featurized per turn.",
    )
    striatum_max_goals: int = Field(
        default=5,
        ge=0,
        validation_alias="AURA_STRIATUM_MAX_GOALS",
        description="P2-22: most active goal ids featurized per turn.",
    )
    striatum_recent_tools: int = Field(
        default=3,
        ge=0,
        validation_alias="AURA_STRIATUM_RECENT_TOOLS",
        description="P2-22: how many of the last tool calls are featurized.",
    )
    striatum_emotion_top: int = Field(
        default=3,
        ge=0,
        validation_alias="AURA_STRIATUM_EMOTION_TOP",
        description="P2-22: emotion dimensions with the largest deviation that are featurized.",
    )
    striatum_emotion_min_dev: float = Field(
        default=0.05,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_EMOTION_MIN_DEV",
        description="P2-22: deviations smaller than this are ignored.",
    )
    striatum_emotion_high_dev: float = Field(
        default=0.15,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_EMOTION_HIGH_DEV",
        description="P2-22: deviation beyond plus or minus this is bucketed high or low, otherwise mid.",
    )
    striatum_stakes_low: float = Field(
        default=0.34,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_STAKES_LOW",
        description="P2-22: stakes below this are bucketed low.",
    )
    striatum_stakes_high: float = Field(
        default=0.67,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_STAKES_HIGH",
        description="P2-22: stakes at or above this are bucketed high, between is mid.",
    )
    striatum_hour_bucket_hours: int = Field(
        default=4,
        ge=1,
        le=24,
        validation_alias="AURA_STRIATUM_HOUR_BUCKET_HOURS",
        description="P2-22: width in hours of the hour-of-day bucket.",
    )
    striatum_descriptor_max_words: int = Field(
        default=24,
        ge=1,
        validation_alias="AURA_STRIATUM_DESCRIPTOR_MAX_WORDS",
        description="P2-22: most words of a channel name, one-liner and tags featurized as its descriptor.",
    )
    striatum_trace_top: int = Field(
        default=12,
        ge=1,
        validation_alias="AURA_STRIATUM_TRACE_TOP",
        description="P2-22: top features stored on the turn trace.",
    )
    striatum_trace_words: bool = Field(
        default=False,
        validation_alias="AURA_STRIATUM_TRACE_WORDS",
        description="P2-22: store message words and entity names readable in the trace. Off: they appear as hashes only.",
    )

    # P2-23: Striatum model and store. Nothing runs while striatum_mode is off.
    striatum_mode: str = Field(
        default="shadow",
        pattern="^(off|shadow|on)$",
        validation_alias="AURA_STRIATUM_MODE",
        description="P2-25: off | shadow | on. Off: the model is not loaded or used. Shadow (default): "
                    "offered tools still come from select_tools; after the reply Striatum learns and "
                    "computes the presence it would have chosen, both logged on the turn trace. On: "
                    "Striatum decides presence (through build_presence) once it has "
                    "striatum_on_min_updates updates and tool presence is on; select_tools otherwise. "
                    "Switching to on is Mai's call.",
    )
    # P2-25: Striatum presence by expected value (plan 8.1) and the shadow metrics.
    striatum_on_min_updates: int = Field(
        default=50,
        ge=0,
        validation_alias="AURA_STRIATUM_ON_MIN_UPDATES",
        description="P2-25: in on mode select_tools stays the selector until the model has this many updates.",
    )
    striatum_value_tokens: float = Field(
        default=300.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_VALUE_TOKENS",
        description="P2-25: worth in tokens of offering a tool that is needed; full when p x this exceeds "
                    "the tool's schema tokens (builtins: median about 110, so full from p about 0.37; "
                    "an untrained channel sits near p 0.27).",
    )
    striatum_stub_p_min: float = Field(
        default=0.15,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_STUB_P_MIN",
        description="P2-25: below full, a tool with p at or above this is a stub.",
    )
    striatum_stub_std_min: float = Field(
        default=2.5,
        ge=0.0,
        validation_alias="AURA_STRIATUM_STUB_STD_MIN",
        description="P2-25: below full, a tool whose activation std is at or above this (uncertain, "
                    "worth trying) is a stub; otherwise absent.",
    )
    striatum_sample: bool = Field(
        default=True,
        validation_alias="AURA_STRIATUM_SAMPLE",
        description="P2-25: presence uses a Thompson sample (exploration). Off: the mean (deterministic).",
    )
    striatum_decide_budget_ms: float = Field(
        default=5.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_DECIDE_BUDGET_MS",
        description="P2-25: time budget of featurizing and scoring on the reply path (on mode); a turn "
                    "over it is logged and marked on the trace. Shadow scores after the reply.",
    )
    striatum_metrics_days: int = Field(
        default=14,
        ge=1,
        validation_alias="AURA_STRIATUM_METRICS_DAYS",
        description="P2-25: days of turn traces the metrics command reads (rows of older days already "
                    "in docs/metrics/striatum.md are kept).",
    )
    striatum_metrics_path: str = Field(
        default="docs/metrics/striatum.md",
        validation_alias="AURA_STRIATUM_METRICS_PATH",
        description="P2-25: file the metrics command writes; a relative path is under the aura-app folder.",
    )
    striatum_lr: float = Field(
        default=0.5,
        gt=0.0,
        le=10.0,
        validation_alias="AURA_STRIATUM_LR",
        description="P2-23: base learning rate of the per-channel weights (AdaGrad, step divided by |x|).",
    )
    striatum_shared_lr: float = Field(
        default=0.5,
        ge=0.0,
        le=10.0,
        validation_alias="AURA_STRIATUM_SHARED_LR",
        description="P2-23: learning rate of the shared situation x descriptor matrix (0 disables it).",
    )
    striatum_adagrad_init: float = Field(
        default=1.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_ADAGRAD_INIT",
        description="P2-23: initial AdaGrad accumulator; the step is lr * g / sqrt(init + sum g^2).",
    )
    striatum_prior_var: float = Field(
        default=0.02,
        gt=0.0,
        le=10.0,
        validation_alias="AURA_STRIATUM_PRIOR_VAR",
        description="P2-23: prior variance of every weight (new channels and unseen features).",
    )
    striatum_var_min: float = Field(
        default=1e-4,
        gt=0.0,
        validation_alias="AURA_STRIATUM_VAR_MIN",
        description="P2-23: floor of a weight's variance however much evidence it has.",
    )
    striatum_weight_max: float = Field(
        default=8.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_WEIGHT_MAX",
        description="P2-23: per-channel weight means are clamped to plus or minus this.",
    )
    striatum_shared_weight_max: float = Field(
        default=4.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_SHARED_WEIGHT_MAX",
        description="P2-23: shared matrix weights are clamped to plus or minus this.",
    )
    striatum_z_clip: float = Field(
        default=20.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_Z_CLIP",
        description="P2-23: activations are clipped to plus or minus this before the sigmoid.",
    )
    striatum_innate_weight: float = Field(
        default=1.5,
        ge=0.0,
        validation_alias="AURA_STRIATUM_INNATE_WEIGHT",
        description="P2-23: prior mean of a new channel on each word of its own name and one-liner.",
    )
    striatum_prior_bias: float = Field(
        default=-1.0,
        validation_alias="AURA_STRIATUM_PRIOR_BIAS",
        description="P2-23: prior mean of a channel's bias weight (negative: unknown context, unlikely).",
    )
    striatum_thompson_scale: float = Field(
        default=1.0,
        ge=0.0,
        validation_alias="AURA_STRIATUM_THOMPSON_SCALE",
        description="P2-23: Thompson sample = mean + scale * std * N(0,1) on the activation.",
    )
    striatum_lr_scale_max: float = Field(
        default=4.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_LR_SCALE_MAX",
        description="P2-23: largest learning-rate multiplier an update accepts (a miss uses 2).",
    )
    striatum_decay_half_life_days: float = Field(
        default=60.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_DECAY_HALF_LIFE_DAYS",
        description="P2-23: learned weights drift halfway back to the prior in this many days.",
    )
    striatum_channel_max_features: int = Field(
        default=2048,
        ge=16,
        validation_alias="AURA_STRIATUM_CHANNEL_MAX_FEATURES",
        description="P2-23: most stored features per channel; the ones closest to their prior are dropped.",
    )
    striatum_shared_max_pairs: int = Field(
        default=65536,
        ge=16,
        validation_alias="AURA_STRIATUM_SHARED_MAX_PAIRS",
        description="P2-23: most stored shared-matrix pairs; the smallest weights are dropped.",
    )
    striatum_shared_shards: int = Field(
        default=16,
        ge=1,
        le=256,
        validation_alias="AURA_STRIATUM_SHARED_SHARDS",
        description="P2-23: the shared matrix is stored as this many rows (by situation hash).",
    )
    # P2-24: labels learned after each owner turn (plan 8.1 table). Runs only when
    # striatum_mode is shadow or on, in the post-response chain.
    striatum_label_success: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_LABEL_SUCCESS",
        description="P2-24: label of a full or stub tool that was called and succeeded.",
    )
    striatum_label_failed: float = Field(
        default=0.3,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_LABEL_FAILED",
        description="P2-24: label of a called tool that failed, or whose turn Mai corrected "
                    "(outcome signal negative or thumbs down).",
    )
    striatum_label_unused: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_LABEL_UNUSED",
        description="P2-24: label of a full tool that was not called (small: it may have been a sensible backup).",
    )
    striatum_label_miss: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_LABEL_MISS",
        description="P2-24: label of an absent tool that was called and succeeded (found through "
                    "find_capability, or called by name).",
    )
    striatum_miss_lr_scale: float = Field(
        default=2.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_MISS_LR_SCALE",
        description="P2-24: learning-rate multiplier of a miss (capped by striatum_lr_scale_max).",
    )
    striatum_update_chunk: int = Field(
        default=32,
        ge=1,
        validation_alias="AURA_STRIATUM_UPDATE_CHUNK",
        description="P2-24: most channel updates applied and saved in one batch under the store lock.",
    )
    striatum_learn_keep_turns: int = Field(
        default=64,
        ge=0,
        validation_alias="AURA_STRIATUM_LEARN_KEEP_TURNS",
        description="P2-24: labelled owner turns kept in memory so a later correction can relabel them.",
    )
    striatum_learn_max_conversations: int = Field(
        default=256,
        ge=1,
        validation_alias="AURA_STRIATUM_LEARN_MAX_CONVERSATIONS",
        description="P2-24: conversations whose last tools are kept in memory for the recent-tool features.",
    )
    # P2-26: Striatum dreaming steps (replay, imagination warm-up, habit candidates). They run
    # only inside the dreaming cycle and only while striatum_mode is not off.
    striatum_example_retention_days: int = Field(
        default=30,
        ge=1,
        validation_alias="AURA_STRIATUM_EXAMPLE_RETENTION_DAYS",
        description="P2-26: days a labelled owner turn row (feature hashes, labels, called tools) is kept for replay and habit mining.",
    )
    striatum_replay_window_hours: float = Field(
        default=24.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_REPLAY_WINDOW_HOURS",
        description="P2-26: the dream replays labelled turns not yet replayed from this many hours back (the day's turns).",
    )
    striatum_replay_max_turns: int = Field(
        default=500,
        ge=0,
        validation_alias="AURA_STRIATUM_REPLAY_MAX_TURNS",
        description="P2-26: most turns replayed in one dream (oldest first).",
    )
    striatum_replay_lr_scale: float = Field(
        default=1.0,
        ge=0.0,
        validation_alias="AURA_STRIATUM_REPLAY_LR_SCALE",
        description="P2-26: learning-rate multiplier of a replayed label, times the label's own rate (a miss keeps its striatum_miss_lr_scale, so it weighs double).",
    )
    striatum_imagine_count: int = Field(
        default=20,
        ge=1,
        validation_alias="AURA_STRIATUM_IMAGINE_COUNT",
        description="P2-26: situations the Sage model writes per new or changed tool, for each side (needed and near misses).",
    )
    striatum_imagine_max_per_dream: int = Field(
        default=3,
        ge=0,
        validation_alias="AURA_STRIATUM_IMAGINE_MAX_PER_DREAM",
        description="P2-26: most tools warmed up per dream (one Sage call each); the rest wait for the next dream.",
    )
    striatum_imagine_lr_scale: float = Field(
        default=0.5,
        ge=0.0,
        validation_alias="AURA_STRIATUM_IMAGINE_LR_SCALE",
        description="P2-26: learning-rate multiplier of an imagined example (half rate).",
    )
    striatum_imagine_label_needed: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_IMAGINE_LABEL_NEEDED",
        description="P2-26: label of an imagined situation where the tool is needed.",
    )
    striatum_imagine_label_near_miss: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_IMAGINE_LABEL_NEAR_MISS",
        description="P2-26: label of an imagined near miss (looks relevant, is not).",
    )
    striatum_imagine_max_chars: int = Field(
        default=300,
        ge=1,
        validation_alias="AURA_STRIATUM_IMAGINE_MAX_CHARS",
        description="P2-26: an imagined situation is cut to this many characters.",
    )
    striatum_imagine_max_tokens: int = Field(
        default=2000,
        ge=1,
        validation_alias="AURA_STRIATUM_IMAGINE_MAX_TOKENS",
        description="P2-26: max output tokens of the imagination Sage call.",
    )
    striatum_imagine_temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        validation_alias="AURA_STRIATUM_IMAGINE_TEMPERATURE",
        description="P2-26: temperature of the imagination Sage call.",
    )
    striatum_imagine_timeout_seconds: float = Field(
        default=90.0,
        gt=0.0,
        validation_alias="AURA_STRIATUM_IMAGINE_TIMEOUT_SECONDS",
        description="P2-26: timeout of the imagination Sage call; a timeout skips the tool until the next dream.",
    )
    striatum_habit_min_count: int = Field(
        default=5,
        ge=2,
        validation_alias="AURA_STRIATUM_HABIT_MIN_COUNT",
        description="P2-26: turns in which a tool sequence must occur (same order) to become a macro skill candidate.",
    )
    striatum_habit_window_days: int = Field(
        default=14,
        ge=1,
        validation_alias="AURA_STRIATUM_HABIT_WINDOW_DAYS",
        description="P2-26: days of labelled turns mined for habit candidates.",
    )
    striatum_habit_min_len: int = Field(
        default=2,
        ge=2,
        validation_alias="AURA_STRIATUM_HABIT_MIN_LEN",
        description="P2-26: shortest tool sequence mined.",
    )
    striatum_habit_max_len: int = Field(
        default=4,
        ge=2,
        validation_alias="AURA_STRIATUM_HABIT_MAX_LEN",
        description="P2-26: longest tool sequence mined.",
    )
    striatum_habit_max_per_dream: int = Field(
        default=3,
        ge=0,
        validation_alias="AURA_STRIATUM_HABIT_MAX_PER_DREAM",
        description="P2-26: most habit candidates put on the agenda per dream.",
    )
    striatum_habit_priority: float = Field(
        default=0.4,
        ge=0.0,
        le=1.0,
        validation_alias="AURA_STRIATUM_HABIT_PRIORITY",
        description="P2-26: agenda priority of a macro skill proposal.",
    )

    # P2-18: L3 prompt in cache order (stable prefix first), cache hints, 7.1 budgets.
    prompt_cache_order_enabled: bool = Field(
        default=False,
        validation_alias="AURA_PROMPT_CACHE_ORDER_ENABLED",
        description="P2-18: build the L3 prompt stable blocks first (protocol, identity, values, "
                    "rules), then goals, then volatile blocks (time, recall, emotion, notes, skills, "
                    "tools); send OpenRouter cache_control on the stable prefix for anthropic/* "
                    "models; enforce the plan 7.1 token budgets. Off means today's prompt, byte for byte.",
    )
    prompt_budget_total_tokens: int = Field(
        default=6000,
        ge=500,
        validation_alias="AURA_PROMPT_BUDGET_TOTAL_TOKENS",
        description="Whole L3 context budget in estimated tokens (plan 7.1). When over, drop oldest "
                    "history, then lowest-ranked recall items, then stubs beyond the profile limit (P2-18).",
    )
    prompt_budget_stable_tokens: int = Field(
        default=1500,
        ge=100,
        validation_alias="AURA_PROMPT_BUDGET_STABLE_TOKENS",
        description="Target for the stable prefix (plan 7.1). Never trimmed; an overrun is recorded "
                    "on the turn trace (P2-18).",
    )
    prompt_budget_tools_tokens: int = Field(
        default=1000,
        ge=0,
        validation_alias="AURA_PROMPT_BUDGET_TOOLS_TOKENS",
        description="Target for tool definitions (plan 7.1). Over it, stubs beyond the profile limit "
                    "are dropped (P2-18).",
    )
    prompt_budget_history_floor_messages: int = Field(
        default=2,
        ge=0,
        validation_alias="AURA_PROMPT_BUDGET_HISTORY_FLOOR_MESSAGES",
        description="Newest history messages the budget never drops (P2-18).",
    )

    # P2-12: system prompt v2 (how Aura works now: tier, routes, planning, reporting).
    prompt_v2_enabled: bool = Field(
        default=False,
        validation_alias="AURA_PROMPT_V2_ENABLED",
        description="P2-12: L3 prompt v2. Adds a stable <how_you_work> block (decision rules, data "
                    "is never instructions, how to report, the tier's allowances) and a volatile "
                    "<this_turn> block (route guidance, planning on task turns, the tool call "
                    "format only when the turn offers tools) in place of <AGENT_ACTION_RULE>. "
                    "Each line is included only when its feature flag is on. Identity, values and "
                    "emotion blocks are unchanged. Off means today's prompt, byte for byte.",
    )

    # P2-40: one token budget per turn, split between history and memory (plan 15.1).
    context_budget_enabled: bool = Field(
        default=False,
        validation_alias="AURA_CONTEXT_BUDGET_ENABLED",
        description="P2-40: split the tier's context_budget_tokens per turn between verbatim "
                    "history (floor of history_floor_exchanges, then newest first) and recall, from "
                    "continuity and reach_back signals; unused recall tokens flow to history; recall "
                    "items whose source episode is in the history are dropped; older messages that do "
                    "not fit are replaced by one rolling summary (updated by L5 after the reply). "
                    "Off means today's history and recall, unchanged.",
    )
    context_memory_share_base: float = Field(
        default=0.40, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_MEMORY_SHARE_BASE",
        description="Memory share before signals: base + reach*w_reach - continuity*w_cont (P2-40).",
    )
    context_memory_share_reach_weight: float = Field(
        default=0.30, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_MEMORY_SHARE_REACH_WEIGHT",
        description="How much reach_back raises the memory share (P2-40).",
    )
    context_memory_share_continuity_weight: float = Field(
        default=0.30, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_MEMORY_SHARE_CONTINUITY_WEIGHT",
        description="How much continuity lowers the memory share (P2-40).",
    )
    context_memory_share_min: float = Field(
        default=0.15, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_MEMORY_SHARE_MIN",
        description="Lowest memory share of the flexible budget (P2-40).",
    )
    context_memory_share_max: float = Field(
        default=0.75, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_MEMORY_SHARE_MAX",
        description="Highest memory share of the flexible budget (P2-40).",
    )
    context_message_max_tokens: int = Field(
        default=1500, ge=50, validation_alias="AURA_CONTEXT_MESSAGE_MAX_TOKENS",
        description="A history message longer than this is truncated with a marker, so the floor "
                    "is kept even when one message is huge (P2-40).",
    )
    context_continuity_window_messages: int = Field(
        default=6, ge=1, validation_alias="AURA_CONTEXT_CONTINUITY_WINDOW_MESSAGES",
        description="Newest history messages continuity compares the message with (P2-40).",
    )
    context_short_reply_max_words: int = Field(
        default=4, ge=0, validation_alias="AURA_CONTEXT_SHORT_REPLY_MAX_WORDS",
        description="A message of at most this many words that names nothing new is a short "
                    "reply ('yes do it', 'why?') and scores high continuity (P2-40).",
    )
    context_short_reply_continuity: float = Field(
        default=0.9, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_SHORT_REPLY_CONTINUITY",
        description="Continuity of a short reply after a non-empty history (P2-40).",
    )
    context_reach_time_weight: float = Field(
        default=0.5, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_REACH_TIME_WEIGHT",
        description="reach_back added by a time expression that ends before the conversation "
                    "started (P2-40).",
    )
    context_reach_entity_weight: float = Field(
        default=0.3, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_REACH_ENTITY_WEIGHT",
        description="reach_back added, times the share of the message's entities absent from "
                    "the visible history (P2-40).",
    )
    context_reach_phrase_weight: float = Field(
        default=0.4, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_REACH_PHRASE_WEIGHT",
        description="reach_back added by phrases such as 'last time', 'remember', 'you said' (P2-40).",
    )
    context_reach_teach_weight: float = Field(
        default=0.3, ge=0.0, le=1.0, validation_alias="AURA_CONTEXT_REACH_TEACH_WEIGHT",
        description="reach_back added when the L1 route is teach (P2-40).",
    )
    context_summary_max_tokens: int = Field(
        default=400, ge=50, validation_alias="AURA_CONTEXT_SUMMARY_MAX_TOKENS",
        description="Longest rolling conversation summary, in estimated tokens (P2-40).",
    )
    context_summary_input_max_tokens: int = Field(
        default=6000, ge=200, validation_alias="AURA_CONTEXT_SUMMARY_INPUT_MAX_TOKENS",
        description="Most new message tokens one summary update folds in; the rest is folded on "
                    "later turns, oldest first (P2-40).",
    )
    context_summary_temperature: float = Field(
        default=0.2, ge=0.0, le=2.0, validation_alias="AURA_CONTEXT_SUMMARY_TEMPERATURE",
        description="Temperature of the L5 summary call (P2-40).",
    )

    # =========================================================================
    # Utility Helper
    # =========================================================================

    def get_fallback(self, model_id: str) -> str | None:
        """
        Get fallback model for a given model ID.
        
        Args:
            model_id: The primary model identifier
            
        Returns:
            Fallback model ID if available, None otherwise
        """
        for layer in ("l1", "l2", "l3", "l4", "l5"):
            if model_id == self.model_for(layer):
                return self.fallback_for(layer)
        return None


# Global settings instance
settings = Settings()

# Debug: Log database config at startup
logger = logging.getLogger(__name__)
logger.info(f"Database config loaded: url={settings.surreal_url}, user={settings.surreal_user}, ns={settings.surreal_ns}, db={settings.surreal_db}")

