"""Three-layer LLM architecture (Cognitive PRD Section 4)."""

import copy
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from aura.config import settings
from aura.engines.recall.engine import get_recall_engine
from aura.engines.recall.models import ContextPacket, RecallRequest
from aura.engines.recall.render import render_insights
from aura.llm import prompt_cache, prompt_v2
from aura.llm.provider import OpenRouterClient
from aura.llm.tool_calls import ModelTurn, to_openai_tools
from aura.llm.unified_provider import UnifiedLLMClient
from aura.llm.router import ContextModeRouter, ContextMode
from aura.models.emotion import EmotionState
from aura.engines.emotion.describe import cause_phrase
from aura.clock import get_clock
from aura.models.goal import GoalContext
from aura.models.identity import IdentityContext
from aura.models.learning import LearningContext
from aura.models.appraisal import Appraisal
from aura.orchestrator.tool_loop import NativeCalls
from aura import turn_trace
from aura.engines.recall.assembly import estimate_tokens

logger = logging.getLogger(__name__)


def _note_prompt_blocks(
    system_prompt: str,
    marks: list,
    history: list,
    user_input: str,
    native_tools: list | None,
) -> None:
    """Token count per L3 prompt block for the turn trace (P2-15a). Never raises.

    ``marks`` are the builder's ``(block, end_offset)`` pairs; a block that
    appears twice (identity) is summed. Counts only, never the text.
    """
    try:
        blocks: dict[str, int] = {}
        last = 0
        for name, end in marks:
            if end > last:
                blocks[name] = blocks.get(name, 0) + estimate_tokens(system_prompt[last:end])
            last = max(last, end)
        if native_tools:
            schemas = json.dumps(to_openai_tools(native_tools), separators=(",", ":"))
            blocks["tools"] = blocks.get("tools", 0) + estimate_tokens(schemas)
        blocks["history"] = sum(
            estimate_tokens(m.get("content") or "") for m in history
            if isinstance(m, dict) and isinstance(m.get("content"), str)
        )
        blocks["user_message"] = estimate_tokens(user_input or "")
        turn_trace.note_prompt_blocks(blocks)
    except Exception as exc:  # noqa: BLE001 - tracing never breaks a turn
        logger.debug("prompt block count failed: %s", exc)


def _history_floor(context: Any) -> int | None:
    """The P2-40 history floor of ``context`` (messages), None when not budgeted."""
    floor = getattr(context, "history_floor_messages", None)
    return floor if isinstance(floor, int) and not isinstance(floor, bool) else None


class SynthesisContext:
    """Context for L3 synthesis layer."""

    def __init__(
        self,
        user_input: str,
        user_id: str = "default",
        conversation_history: list[dict[str, str]] | None = None,
        emotional_state: EmotionState | None = None,
        learning_context: LearningContext | None = None,
        identity_context: IdentityContext | None = None,
        goal_context: GoalContext | None = None,
        recent_critique: str | None = None,
        resonance_score: float | None = None,
        cold_start_xml: str | None = None,
        latent_intuition_xml: str | None = None,
        packet: "ContextPacket | None" = None,
        offered_tools: list | None = None,
        venue: str = "app",
        prompt_notes: list[str] | None = None,
        skill_index: str | None = None,
        skill_body: str | None = None,
        skill_name: str | None = None,
        tool_stubs: list[str] | None = None,
        skills_in_use: list[tuple[str, str]] | None = None,
        history_summary: str | None = None,
        history_floor_messages: int | None = None,
        route: str | None = None,
        tier_profile: Any = None,
    ):
        """Initialize synthesis context."""
        self.user_input = user_input
        self.user_id = user_id
        self.conversation_history = conversation_history or []
        self.emotional_state = emotional_state
        self.learning_context = learning_context
        self.identity_context = identity_context
        self.goal_context = goal_context
        self.recent_critique = recent_critique
        self.resonance_score = resonance_score
        self.cold_start_xml = cold_start_xml
        self.latent_intuition_xml = latent_intuition_xml
        self.packet = packet
        self.offered_tools = offered_tools
        self.venue = venue
        # One-line notes the coordinator adds to the prompt (P2-06).
        self.prompt_notes = prompt_notes or []
        # Skill index (one line per live skill) and the chosen skill's body (G5-05).
        self.skill_index = skill_index
        self.skill_body = skill_body
        self.skill_name = skill_name
        # P2-20: ``(name, instructions)`` of every full skill under skill presence; then
        # ``skill_index`` holds the skill stubs and skill_body/skill_name are unused.
        # None with skill presence off (today's single chosen body).
        self.skills_in_use = skills_in_use
        # P2-19: one line per stub tool (``name: what it does [note]``); None with presence off.
        self.tool_stubs = tool_stubs
        # P2-40: the rolling summary of older messages (None unless they did not fit)
        # and the history floor in messages. A floor means the coordinator already
        # budgeted the history: no message-count pruning here, and no trimming
        # (P2-18 budget, VRAM safeguard) below the floor. None with the flag off.
        self.history_summary = history_summary
        self.history_floor_messages = history_floor_messages
        # P2-12: the L1 route and tier profile of the turn, read only by prompt v2.
        self.route = route
        self.tier_profile = tier_profile


# P2-20: the first line of the skill index under skill presence.
_SKILL_STUB_HINT = (
    "Skills, one line each. To follow one, call load_skill with its name and its "
    "instructions are loaded for the rest of this turn."
)

# The legacy tool call rule of the L3 prompt (prompt v2 off), verbatim.
_AGENT_ACTION_RULE = """<AGENT_ACTION_RULE>
CRITICAL OVERRULE: If answering needs information or an action that one of the available tools provides, you MUST NOT use internal knowledge.
You MUST instead output the following JSON block first. The system will then execute it and give you the real data.

YOUR SOLE OUTPUT MUST BE THE JSON BLOCK WHEN A TOOL IS NEEDED.

EXAMPLES:
1. Web Search: { "tool": "web_search", "arguments": { "query": "..." } }
2. Read File: { "tool": "read_file", "arguments": { "path": "..." } }

DO NOT provide a conversational response when a tool call is required. ONLY output the JSON block.
</AGENT_ACTION_RULE>
"""


L1_ROUTES = ("chat", "tool", "think", "task", "teach")
_ROUTE_INTENT = {
    "teach": "TEACHING",
    "tool": "TOOL_USE",
    "task": "TOOL_USE",
    "chat": "CHAT",
    "think": "CHAT",
}


def parse_route(data: dict) -> tuple[str, float, str]:
    """Parse L1 JSON into ``(route, stakes, intent)`` (P2-06).

    A missing, unknown or non-string route is "chat". Stakes are clamped to
    [0, 1]; missing or invalid stakes are 0.0. The intent is derived from the
    route, overriding whatever intent the model returned.
    """
    raw = data.get("route") if isinstance(data, dict) else None
    route = raw.strip().lower() if isinstance(raw, str) else ""
    if route not in L1_ROUTES:
        route = "chat"
    stakes_raw = data.get("stakes") if isinstance(data, dict) else None
    try:
        if isinstance(stakes_raw, bool):
            raise TypeError
        stakes = float(stakes_raw)
        if stakes != stakes:  # NaN
            raise ValueError
    except (TypeError, ValueError):
        stakes = 0.0
    stakes = max(0.0, min(1.0, stakes))
    return route, stakes, _ROUTE_INTENT[route]


class LLMLayers:
    """
    Three-layer LLM architecture for cognitive processing.

    L1 (Instinct): Fast, pattern-matched responses
    L2 (Reasoning): Deep analysis, pattern extraction (async)
    L3 (Synthesis): Primary response generation

    Based on Cognitive PRD Section 4.
    """

    def __init__(self, client: OpenRouterClient | UnifiedLLMClient | None = None,
                 router: ContextModeRouter | None = None):
        """
        Initialize LLM layers.

        Args:
            client: LLM client - UnifiedLLMClient (supports local+cloud),
                    OpenRouterClient (cloud only), or None (auto-detect)
            router: ContextModeRouter for context-mode-aware dispatch.
                    When provided, takes precedence over client for routing.
        """
        if client is not None:
            self.client = client
        elif settings.local_llm_enabled:
            self.client = UnifiedLLMClient()
        else:
            self.client = OpenRouterClient()

        # Context-mode router (sovereign dispatch)
        self._router = router or ContextModeRouter()

    # Active-stack models. Read-only so a stack switch is seen by every caller;
    # nothing is cached at construction.
    @property
    def l1_model(self) -> str:
        return settings.active_l1_model

    @property
    def l2_model(self) -> str:
        return settings.active_l2_model

    @property
    def l3_model(self) -> str:
        return settings.active_l3_model

    @property
    def l4_model(self) -> str:
        return settings.active_l4_model

    @property
    def l5_model(self) -> str:
        return settings.active_l5_model

    # ------------------------------------------------------------------
    # Context Mode (Sovereign Orchestrator)
    # ------------------------------------------------------------------

    @property
    def context_mode(self) -> ContextMode:
        """Get the active context mode from the router."""
        return self._router.context_mode

    @context_mode.setter
    def context_mode(self, value: ContextMode) -> None:
        """Set context mode on the router — propagates to all L1/L2/L3 calls."""
        self._router.context_mode = value
        logger.info(f"LLMLayers context_mode → {value}")

    # ------------------------------------------------------------------
    # SGLang Constrained Sampler — extra body params for local inference
    # ------------------------------------------------------------------

    def _get_sglang_extra_params(self, layer: str) -> dict:
        """Return SGLang sampling parameters for the given cognitive layer.

        Uses the live inference cockpit values (inference_temperature, top_p,
        min_p, max_tokens) so the cockpit sliders are reflected immediately in
        SGLang requests.  Returns an empty dict when SGLang is disabled or when
        the layer is not in the enabled set.
        """
        if not (settings.local_llm_enabled and settings.sglang_enabled):
            return {}

        layer_enabled = (
            (layer == "l1" and settings.sglang_l1_enabled)
            or (layer == "l3" and settings.sglang_l3_enabled)
        )
        if not layer_enabled:
            return {}

        max_new = (
            settings.inference_max_tokens if layer == "l3"
            else settings.sglang_max_new_tokens
        )
        return {
            "extra_body": {
                "sampling_params": {
                    "temperature": settings.inference_temperature,
                    "top_p": settings.inference_top_p,
                    "top_k": settings.sglang_top_k,
                    "min_p": settings.inference_min_p,
                    "repetition_penalty": settings.sglang_repetition_penalty,
                    "max_new_tokens": max_new,
                }
            }
        }

    def _get_cloud_sampling_extras(self) -> dict:
        """Extra sampling kwargs for cloud providers (OpenRouter / direct API).

        - ``frequency_penalty`` and ``presence_penalty`` are top-level params.
        - ``min_p`` is passed in ``extra_body`` (OpenRouter non-standard field).

        Returns an empty dict when values are at their neutral defaults so we
        don't bloat requests unnecessarily.
        """
        extras: dict = {}
        if settings.inference_frequency_penalty != 0.0:
            extras["frequency_penalty"] = settings.inference_frequency_penalty
        if settings.inference_presence_penalty != 0.0:
            extras["presence_penalty"] = settings.inference_presence_penalty
        if settings.inference_min_p > 0.0:
            extras.setdefault("extra_body", {})["min_p"] = settings.inference_min_p
        return extras

    def _truncate_history_to_context(
        self,
        history: list[dict],
        system_prompt: str = "",
        min_keep: int = 0,
    ) -> list[dict]:
        """Truncate conversation history to fit within ``inference_context_length``.

        Uses a rough 4-chars-per-token estimate.  Reserves
        ``inference_max_tokens`` for the response and subtracts the system
        prompt length.  The most-recent messages are always kept.

        This is the 3090 OOM safeguard: increasing context length in the cockpit
        slider directly controls how many history turns are allowed into the
        prompt assembly step.
        """
        max_ctx = settings.inference_context_length
        reserved = settings.inference_max_tokens
        sys_tokens = max(0, len(system_prompt) // 4)
        available = max(256, max_ctx - reserved - sys_tokens)

        result: list[dict] = []
        used = 0
        for msg in reversed(history):
            tok = max(1, len(msg.get("content", "")) // 4)
            if used + tok > available and len(result) >= min_keep:
                break
            result.insert(0, msg)
            used += tok

        if len(result) < len(history):
            logger.debug(
                "Context truncated: %d → %d messages (%d est-tokens, limit %d)",
                len(history), len(result), used, available,
            )
        return result

    # =========================================================================
    # L1: THE GATEKEEPER (Gemini Flash)
    # =========================================================================

    async def l1_classify_intent(self, user_input: str) -> dict[str, Any]:
        """
        L1 Intent Classifier.
        
        Uses the speed of Flash to determine IF we need to run heavy pipelines.
        Detects: Teaching (Schema injection), Tool Use, or Casual Chat.
        
        NEW: Vector search fallback for instant tool routing (<50ms).
        If semantic_trigger matches with confidence > 0.95, bypass LLM entirely.
        
        Args:
            user_input: User's message to classify
            
        Returns:
            Dictionary with intent classification:
            {
                "intent": "TEACHING" | "TOOL_USE" | "CHAT",
                "confidence": float,
                "needs_agentic_rag": bool,
                "detected_tool": str | None
            }
        """
        # ── Layer bypass ──────────────────────────────────────────────────────
        if not settings.layer_l1_enabled:
            logger.debug("L1 disabled — routing input directly as CHAT to L3")
            disabled = {
                "intent": "CHAT",
                "confidence": 1.0,
                "needs_agentic_rag": False,
                "detected_tool": None,
                "routing_method": "layer_disabled",
            }
            if settings.l1_routes_enabled:
                disabled.update(route="chat", stakes=0.0)
            return disabled

        # =========================================================================
        # VECTOR SEARCH FALLBACK: Instant tool routing (L1 "Instinct" Brain)
        # =========================================================================
        # Query semantic_trigger table for high-confidence matches
        # This enables <50ms routing without LLM call
        try:
            from aura.llm.embeddings import get_embeddings_client
            from aura.db.client import get_db_client
            
            embeddings = get_embeddings_client()
            db = get_db_client()
            
            # Generate embedding for user input
            query_embedding = await embeddings.embed(user_input)
            
            if query_embedding:
                # Vector similarity search on semantic_trigger table
                # Using cosine similarity: higher = more similar
                result = await db.query(
                    """
                    SELECT *, vector::similarity::cosine(embedding, $query_embedding) AS similarity
                    FROM semantic_trigger
                    ORDER BY similarity DESC
                    LIMIT 1
                    """,
                    {"query_embedding": query_embedding}
                )
                
                if result and len(result) > 0:
                    trigger = result[0]
                    similarity = trigger.get("similarity", 0.0)
                    confidence = trigger.get("confidence", 1.0)
                    
                    # Combined confidence: trigger confidence * similarity
                    combined_confidence = confidence * similarity
                    
                    # If very high confidence (>0.95), bypass LLM
                    if combined_confidence > 0.95:
                        target_action = trigger.get("target_action")
                        tool_name = None
                        
                        # Extract tool name if target_action is a record ID
                        if target_action:
                            if isinstance(target_action, str):
                                # Try to extract name from skill
                                try:
                                    skill_result = await db.query(
                                        "SELECT name FROM skill WHERE id = $skill_id",
                                        {"skill_id": target_action}
                                    )
                                    if skill_result and len(skill_result) > 0:
                                        tool_name = skill_result[0].get("name")
                                except Exception:
                                    pass
                        
                        logger.info(
                            f"⚡ L1 Vector Routing: Instant match (confidence: {combined_confidence:.2f}, "
                            f"tool: {tool_name or 'unknown'})"
                        )
                        
                        fast = {
                            "intent": "TOOL_USE",
                            "confidence": combined_confidence,
                            "needs_agentic_rag": True,
                            "detected_tool": tool_name or str(target_action) if target_action else None,
                            "target_action": str(target_action) if target_action else None,
                            "routing_method": "vector_search"  # Flag for coordinator
                        }
                        if settings.l1_routes_enabled:
                            fast.update(route="tool", stakes=0.0)
                        return fast
                    else:
                        logger.debug(
                            f"L1 Vector search found match but confidence too low: {combined_confidence:.2f} "
                            f"(threshold: 0.95), falling back to LLM"
                        )
        except Exception as e:
            # Non-critical: fall back to LLM if vector search fails
            logger.debug(f"L1 vector search fallback failed (non-critical): {e}, using LLM")
        
        # =========================================================================
        # LLM FALLBACK: Standard classification via Gemini Flash
        # =========================================================================
        if settings.l1_routes_enabled:
            prompt = f"""Analyze the user input.
INPUT: "{user_input[:2000]}"

Pick one "route":
- "chat": casual talk, feelings, simple questions. Example: "how was your day?"
- "tool": one lookup or action with a tool (weather, search, read a file). Example: "what is the weather in Paris?"
- "think": needs careful reasoning but no tools. Example: "is it ethical to break a promise to save a friend?"
- "task": multi-step work that needs planning, several actions or code changes. Example: "refactor the auth module and add tests"
- "teach": the user gives a JSON schema, code block or explicit rule to learn. Example: "from now on, always reply in French"

"stakes" is 0 to 1: how costly a wrong or shallow answer would be (0 trivial, 1 money, health, legal or irreversible).

OUTPUT JSON (REQUIRED FORMAT - NO OTHER TEXT):
{{
  "route": "chat" | "tool" | "think" | "task" | "teach",
  "stakes": 0.2,
  "confidence": 0.9,
  "needs_agentic_rag": true,
  "detected_tool": "web_search" | "read_file" | "list_directory" | "filesystem" | null,
  "target_action": "skill_id_if_known" | null
}}
"""
        else:
            prompt = f"""Analyze the user input.
INPUT: "{user_input[:2000]}"

CLASSIFY into one of these categories:
1. "TEACHING": User is providing a JSON schema, code block, or explicit rule to learn.
2. "TOOL_USE": User is asking to perform an action (weather, stocks, database, search, read file, list dir, filesystem, source code).
3. "CHAT": Casual conversation, emotional venting, or philosophical query.

OUTPUT JSON (REQUIRED FORMAT - NO OTHER TEXT):
{{
  "intent": "TEACHING" | "TOOL_USE" | "CHAT",
  "confidence": 0.9,
  "needs_agentic_rag": true,
  "detected_tool": "web_search" | "read_file" | "list_directory" | "filesystem" | null,
  "target_action": "skill_id_if_known" | null
}}
"""
        # We use l5_structure logic but with the L1 model for speed
        # Read L1 model from settings directly (hot-swappable, stack-aware)
        l1_model = settings.active_l1_model
        logger.info(f"🔧 L1 Intent Classification using model: {l1_model}")
        
        result = await self.l5_structure_analysis(
            prompt, 
            system_instruction="You are an intent classifier. Return ONLY valid JSON. No explanations, no markdown, no code blocks.", 
            model=l1_model  # Use L1 model from settings (hot-swappable)
        )
        
        # Add routing method flag
        if result:
            result["routing_method"] = "llm_classification"
            if settings.l1_routes_enabled:
                route, stakes, derived = parse_route(result)
                result.update(route=route, stakes=stakes, intent=derived)
            logger.info(f"🔍 L1 Intent Classification result: {result}")
        else:
            logger.warning(f"⚠️ L1 Intent Classification returned empty result, defaulting to CHAT")
            result = {
                "intent": "CHAT",
                "confidence": 0.5,
                "needs_agentic_rag": False,
                "detected_tool": None,
                "routing_method": "llm_classification_fallback"
            }
            if settings.l1_routes_enabled:
                result.update(route="chat", stakes=0.0)
        
        return result

    async def l5_structure_analysis(
        self,
        prompt: str,
        system_instruction: str = "Extract structured data as JSON.",
        max_retries: int = 2,
        model: str | None = None,
        reasoning_enabled: bool = False,
    ) -> dict[str, Any]:
        """
        L5 Structure Layer: Specialized JSON extraction and structural analysis.
        
        Guarantees parsed JSON output with error handling and repair.
        FIXED: Retry logic no longer pollutes context window with garbage responses.
        
        Args:
            prompt: User prompt requiring structured output
            system_instruction: System prompt
            max_retries: Number of retries on parse failure
            model: Optional model override (defaults to settings.l5_model)
            reasoning_enabled: Enable deep reasoning (Grok/DeepSeek R1)
            
        Returns:
            Parsed JSON dictionary
        """
        # ALWAYS read from settings directly (hot-swappable support, stack-aware)
        # Don't use cached self.l5_model - read fresh from .env
        target_model = model or settings.active_l5_model

        # ── Layer bypass ──────────────────────────────────────────────────────
        # When L5 is disabled: 1-shot call, no retry/repair. Useful when running
        # a single local model (e.g., 24B on L3 only) to avoid double-inference.
        if not settings.layer_l5_enabled:
            try:
                simple_resp = await self.client.complete(
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": prompt},
                    ],
                    model=target_model,
                    temperature=0.0,
                    max_tokens=1000,
                )
                return json.loads(simple_resp) if simple_resp else {}
            except (json.JSONDecodeError, TypeError, Exception):
                return {}

        # Base messages setup - we'll copy this for retries to avoid context pollution
        base_messages = [
            {
                "role": "system",
                "content": f"""{system_instruction}
                
CRITICAL: Return ONLY valid JSON. No markdown formatting, no code blocks, no explanations.
If you must explain, include it in a "comment" field within the JSON object.""",
            },
            {"role": "user", "content": prompt},
        ]
        
        # Log which model we're actually using
        logger.info(f"🔧 L5 Structure Analysis using model: {target_model} (from {'parameter' if model else 'settings.active_l5_model'})")
        logger.info(f"🔧 Current settings.active_l5_model value: {settings.active_l5_model}")
        
        # We copy messages so we don't pollute the base list on retries
        current_messages = list(base_messages)
        
        # Configure Reasoning for OpenRouter
        reasoning_config = None
        if reasoning_enabled:
            reasoning_config = {"effort": "high"}
        else:
            reasoning_config = {"effort": "none"}

        force_no_json_mode = False

        for attempt in range(max_retries + 1):
            try:
                # Try to use JSON mode if model supports it (OpenRouter format)
                # Some models support response_format={"type": "json_object"}
                extra_params = {}
                
                # Check if model likely supports JSON mode (most modern models do)
                json_mode_models = ["gpt", "claude", "gemini", "deepseek", "qwen", "mistral"]
                if (not force_no_json_mode) and any(model_name in target_model.lower() for model_name in json_mode_models):
                    extra_params["response_format"] = {"type": "json_object"}
                    logger.info(f"✅ Using JSON mode for model: {target_model}")
                else:
                    if force_no_json_mode:
                        logger.info(f"⚠️ JSON mode disabled for retry (previous empty response) for model: {target_model}")
                    else:
                        logger.info(f"⚠️ JSON mode not enabled for model: {target_model} (not in supported list)")
                
                response = await self.client.complete(
                    messages=current_messages,
                    model=target_model,
                    temperature=0.0 if attempt == 0 else 0.1,  # Even lower temp for retries
                    max_tokens=2000,
                    reasoning=reasoning_config,
                    **extra_params,
                )
                
                # Treat empty responses as hard failures so we retry / fallback instead of silently returning {}.
                if not isinstance(response, str) or response.strip() == "":
                    raise ValueError(f"L5 returned empty response (attempt {attempt+1}, model={target_model})")

                logger.info(f"📦 L5 raw response (attempt {attempt+1}, model: {target_model}): {response[:300]}...")
                
                # Extraction logic: 1. Direct, 2. Code Block, 3. Smart brace balancing
                try:
                    return json.loads(response)
                except json.JSONDecodeError:
                    pass
                    
                # 2. Try code block extraction (more lenient)
                code_block_patterns = [
                    r'```(?:json)?\s*(\{.*?\})\s*```',  # Standard code block
                    r'```json\s*(\{.*?\})\s*```',       # Explicit json code block
                    r'```\s*(\{.*?\})\s*```',            # Code block without language
                ]
                for pattern in code_block_patterns:
                    code_block_match = re.search(pattern, response, re.DOTALL)
                    if code_block_match:
                        try:
                            return json.loads(code_block_match.group(1))
                        except json.JSONDecodeError:
                            continue
                    
                # 3. Smart JSON extraction: Find first { and balance braces
                # This handles nested JSON properly
                start_idx = response.find('{')
                if start_idx >= 0:
                    brace_count = 0
                    in_string = False
                    escape_next = False
                    
                    for i in range(start_idx, len(response)):
                        char = response[i]
                        
                        if escape_next:
                            escape_next = False
                            continue
                        
                        if char == '\\':
                            escape_next = True
                            continue
                        
                        if char == '"' and not escape_next:
                            in_string = not in_string
                            continue
                        
                        if not in_string:
                            if char == '{':
                                brace_count += 1
                            elif char == '}':
                                brace_count -= 1
                                if brace_count == 0:
                                    # Found balanced JSON object
                                    json_str = response[start_idx:i+1]
                                    try:
                                        return json.loads(json_str)
                                    except json.JSONDecodeError:
                                        # Try to repair common issues
                                        repaired = self._repair_json(json_str)
                                        if repaired:
                                            try:
                                                return json.loads(repaired)
                                            except json.JSONDecodeError:
                                                pass
                                    break
                    
                # 4. Last resort: Try to find any JSON-like structure
                # Look for patterns like {"key": "value"}
                simple_json_match = re.search(r'\{[^{}]*"[\w]+"\s*:\s*[^}]*\}', response)
                if simple_json_match:
                    try:
                        return json.loads(simple_json_match.group())
                    except json.JSONDecodeError:
                        pass
                    
                # If we get here, parsing failed
                if attempt < max_retries:
                    logger.warning(f"L5 JSON parse failed (attempt {attempt+1}), retrying...")
                    logger.debug(f"L5 raw response that failed to parse: {response[:500]}")
                    
                    # --- FIX: SAFE RETRY LOGIC ---
                    # DO NOT append the garbage response. 
                    # Just append the error instruction to the BASE messages.
                    # This keeps context clean and prevents "Context Poisoning"
                    current_messages = list(base_messages)
                    current_messages.append({
                        "role": "user", 
                        "content": "Previous attempt failed to parse as JSON. Please try again. Return ONLY the JSON object. No markdown, no code blocks, no explanations."
                    })
                else:
                    logger.error(f"❌ L5 failed to produce valid JSON after {max_retries} retries")
                    logger.error(f"❌ L5 model used: {target_model}")
                    logger.error(f"❌ Settings.active_l5_model value: {settings.active_l5_model}")
                    logger.error(f"❌ L5 raw response (first 500 chars): {response[:500]}")
                    logger.error(f"❌ L5 raw response (last 200 chars): {response[-200:] if len(response) > 200 else response}")
                    logger.error(f"❌ L5 full response length: {len(response)} chars")
                    logger.error(f"❌ JSON mode enabled: {extra_params.get('response_format') is not None}")
                    
                    # Try one more time with a very simple prompt
                    if attempt == max_retries:
                        logger.warning("Attempting emergency JSON extraction with simple pattern...")
                        # Look for the most basic JSON pattern
                        simple_pattern = r'\{[^{}]*"intent"[^{}]*\}'
                        simple_match = re.search(simple_pattern, response)
                        if simple_match:
                            try:
                                return json.loads(simple_match.group())
                            except json.JSONDecodeError:
                                pass
                    
                    return {}
                    
            except Exception as e:
                logger.error(f"L5 structure analysis failed: {e}")
                # If we got an empty response/completion, retry without JSON mode.
                if isinstance(e, ValueError):
                    msg = str(e).lower()
                    if "empty response" in msg or "empty completion" in msg:
                        force_no_json_mode = True
                if attempt == max_retries:
                    return {}
                    
        return {}

    async def plain_call(
        self,
        model: str,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float,
    ) -> str:
        """One plain text call to ``model`` for the consult helpers (P2-27, D12).

        No tools, no JSON mode, no reasoning toggle: the helper answers in text and
        the caller treats the text as data. Raises whatever the client raises.
        """
        text, _usage = await self.plain_call_with_usage(model, system, user, max_tokens, temperature)
        return text

    async def plain_call_with_usage(
        self,
        model: str,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float,
    ) -> tuple[str, dict[str, Any] | None]:
        """``plain_call`` plus the provider usage (FU-03).

        Returns ``(text, usage)``; ``usage`` is ``{"tokens_in", "tokens_out",
        "cost_usd"}`` (each None when not reported) or None when the provider gave
        no usage at all (local models, fakes).
        """
        result = await self.client.complete(
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            usage={"include": True},
        )
        text = result if isinstance(result, str) else str(getattr(result, "text", "") or "")
        usage = getattr(result, "usage", None)
        return str(text), (usage if isinstance(usage, dict) else None)

    async def l1_instinct(
        self,
        prompt: str,
        emotional_description: str = "",
    ) -> str:
        """
        L1 Instinct Layer: Fast responses (<500ms target).

        For:
        - Simple queries
        - Emotional reactions
        - Cached responses

        Args:
            prompt: User input
            emotional_description: Brief emotional state

        Returns:
            Quick response
        """
        messages = [
            {
                "role": "system",
                "content": f"You are Aura's instinct. Current feeling: {emotional_description or 'neutral'}. Be brief.",
            },
            {"role": "user", "content": prompt},
        ]

        # ── Layer bypass ──────────────────────────────────────────────────────
        if not settings.layer_l1_enabled:
            return ""   # Caller falls through to L3 synthesis

        try:
            # Always read active_l1_model at call-time (hot-swap / stack-switch safe)
            return await self.client.complete(
                messages=messages,
                model=settings.active_l1_model,
                temperature=settings.inference_temperature,
                max_tokens=150,  # Keep it short — instinct response
                **self._get_sglang_extra_params("l1"),
            )
        except Exception as e:
            logger.error(f"L1 instinct failed: {e}")
            return "..."

    # =========================================================================
    # L2: THE ANALYST (Aware of History)
    # =========================================================================

    async def l2_reasoning(
        self,
        interaction: dict[str, Any],
        known_insights: list[str] | None = None,
        l2_reasoning_enabled: bool = False,
    ) -> dict[str, Any]:
        """
        L2 Reasoning Layer: Deep analysis (async, non-blocking).

        For:
        - Post-response critique
        - Pattern extraction
        - Counterfactual reasoning
        - Hypothesis generation

        Args:
            interaction: Complete interaction context
            known_insights: List of known insights/patterns to avoid regenerating
            l2_reasoning_enabled: Enable deep reasoning for L2 analysis (Grok/DeepSeek R1)

        Returns:
            Analysis results
        """
        # Formulate Knowledge Context
        knowledge_block = ""
        if known_insights:
            knowledge_block = "KNOWN PATTERNS (Do not generate these again):\n" + "\n".join(
                f"- {i}" for i in known_insights[:10]
            )

        prompt = f"""Analyze this interaction deeply.

{knowledge_block}

User: {interaction.get('user_input', '')}
Aura: {interaction.get('aura_response', '')}

Emotional trajectory: {interaction.get('emotion_before', {})} → {interaction.get('emotion_after', {})}

Tasks:
1. Extract NEW patterns (Ignore KNOWN PATTERNS).
2. Critique response quality.
3. Identify emotional inconsistencies
4. Generate hypotheses for exploration
5. Suggest engine updates

OUTPUT FORMAT (JSON ONLY):
{{
  "analysis": "Summary of analysis...",
  "patterns": [
    {{
      "condition": "If user asks about...",
      "action": "Then respond with...",
      "confidence": 0.8,
      "domain": "coding/emotional/etc"
    }}
  ],
  "critique": "Critique of response...",
  "hypotheses": ["Hypothesis 1...", "Hypothesis 2..."],
  "engine_updates": ["Update 1...", "Update 2..."]
}}"""

        system_instruction = "You are Aura's analytical meta-mind. Provide deep, metacognitive analysis. Output strictly valid JSON."

        # ── Layer bypass ──────────────────────────────────────────────────────
        if not settings.layer_l2_enabled:
            logger.debug("L2 disabled — skipping deep analysis")
            return {"analysis": "", "patterns_found": [], "critique": "",
                    "hypotheses": [], "engine_updates": []}

        try:
            # Use L5 structure layer with active_l2_model (stack-aware, hot-swap safe)
            result = await self.l5_structure_analysis(
                prompt=prompt,
                system_instruction=system_instruction,
                model=settings.active_l2_model,
                reasoning_enabled=l2_reasoning_enabled,
            )

            # Ensure minimal structure
            if not result:
                return {"analysis": "Analysis failed", "patterns_found": []}
                
            # Normalize keys
            return {
                "analysis": result.get("analysis", ""),
                "patterns_found": result.get("patterns", []),
                "critique": result.get("critique", ""),
                "hypotheses": result.get("hypotheses", []),
                "engine_updates": result.get("engine_updates", [])
            }

        except Exception as e:
            logger.error(f"L2 reasoning failed: {e}")
            return {"analysis": "", "patterns_found": []}

    async def l4_emotion_analysis(
        self,
        user_input: str,
        aura_response: str,
        current_emotions: dict[str, float] | None = None,
    ) -> dict[str, float]:
        """
        L4 Emotion Analysis Layer: Detect emotions from conversation (async).
        
        Analyzes both user input and Aura's response to detect emotional content
        and returns emotion deltas to apply to the emotion engine.
        
        Args:
            user_input: User's message
            aura_response: Aura's response
            current_emotions: Current emotional state (for context)
            
        Returns:
            Dictionary of emotion deltas {emotion: delta} where delta is [-1.0, 1.0]
        """
        # Build emotion context string
        emotion_context = ""
        if current_emotions:
            top_emotions = sorted(
                current_emotions.items(),
                key=lambda x: x[1],
                reverse=True
            )[:5]
            emotion_context = f"Current emotional state (top 5): " + ", ".join(
                [f"{emotion}={value:.2f}" for emotion, value in top_emotions]
            )
        
        prompt = f"""You are analyzing emotional content in a conversation to determine emotion deltas for a 27-dimensional emotion system.

{emotion_context}

CONVERSATION:
User: "{user_input}"
Aura: "{aura_response}"

TASK:
Analyze the emotional content and determine what emotion deltas should be applied. Consider:
1. Explicit emotional words/phrases in the user's message
2. Implicit emotional tone and subtext
3. Emotional content in Aura's response
4. Context and conversation flow

EMOTION CATEGORIES (27 total - be precise in distinguishing):
- Primary (9): love, joy, interest, trust, fear, sadness, anger, surprise, disgust
- Aesthetic (6): awe, beauty, wonder, serenity, melancholy, nostalgia
- Social (6): empathy, gratitude, pride, shame, envy, compassion
- Cognitive (6): curiosity, confusion, certainty, doubt, fascination, boredom

IMPORTANT DISTINCTIONS:
- "surprise" vs "awe" vs "wonder": surprise is sudden, awe is profound reverence, wonder is curiosity about beauty
- "curiosity" vs "interest" vs "fascination": curiosity is wanting to know, interest is attention, fascination is deep captivation
- "anticipation" is not in the 27 emotions - use "interest" + "curiosity" instead
- "joy" vs "gratitude": joy is happiness, gratitude is appreciation
- "trust" vs "certainty": trust is faith in others, certainty is confidence in knowledge

OUTPUT FORMAT:
Return ONLY valid JSON with emotion deltas. Each delta should be between -1.0 and 1.0.
- Positive values: emotion should increase
- Negative values: emotion should decrease
- 0.0 or omit: no change needed

Example output:
{{"surprise": 0.3, "curiosity": 0.25, "interest": 0.2, "fascination": 0.15, "wonder": 0.1}}

Be precise, context-aware, and only include emotions that are genuinely present or should change."""

        messages = [
            {
                "role": "system",
                "content": """You are Aura's emotion analysis layer (L4). Your task is to analyze conversations and return precise emotion deltas as JSON.

CRITICAL REQUIREMENTS:
1. Return ONLY valid JSON - no explanations, no markdown, no code blocks
2. Be precise in distinguishing between similar emotions (e.g., awe vs wonder, curiosity vs interest)
3. Consider both explicit and implicit emotional content
4. Use appropriate delta values: 0.1-0.3 for subtle, 0.3-0.5 for moderate, 0.5+ for strong
5. Only include emotions that are genuinely present or should change
6. Remember: "anticipation" is not a valid emotion - use "interest" and "curiosity" instead

Your output must be parseable JSON only.""",
            },
            {"role": "user", "content": prompt},
        ]

        import json
        import re
        
        try:
            # Read L4 model from settings each time for hot-swapping support (stack-aware)
            l4_model = settings.active_l4_model
            response = await self.client.complete(
                messages=messages,
                model=l4_model,
                temperature=0.3,  # Lower temperature for more consistent emotion detection
                max_tokens=500,  # Should be enough for emotion deltas
            )
            
            # Parse JSON response (imports already done above)
            
            # Extract JSON from response (handle cases where LLM adds extra text)
            # First try to find JSON in code blocks (common LLM pattern)
            code_block_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response, re.DOTALL)
            if code_block_match:
                try:
                    emotion_deltas = json.loads(code_block_match.group(1))
                    # Validate emotions (same validation as below)
                    validated_deltas = {}
                    valid_emotions = {
                        "love", "joy", "interest", "trust", "fear", "sadness", "anger", "surprise", "disgust",
                        "awe", "beauty", "wonder", "serenity", "melancholy", "nostalgia",
                        "empathy", "gratitude", "pride", "shame", "envy", "compassion",
                        "curiosity", "confusion", "certainty", "doubt", "fascination", "boredom"
                    }
                    for emotion, delta in emotion_deltas.items():
                        if emotion.lower() in valid_emotions and isinstance(delta, (int, float)):
                            validated_deltas[emotion.lower()] = max(-1.0, min(1.0, float(delta)))
                    if validated_deltas:
                        logger.info(f"L4 emotion analysis detected (from code block): {len(validated_deltas)} emotion deltas")
                        return validated_deltas
                except json.JSONDecodeError:
                    pass
            
            # Try to find JSON object in response (simple pattern for flat objects)
            json_match = re.search(r'\{[^{}]*\}', response, re.DOTALL)
            if json_match:
                try:
                    emotion_deltas = json.loads(json_match.group())
                    # Validate and clamp values, filter invalid emotions
                    validated_deltas = {}
                    valid_emotions = {
                        # Primary
                        "love", "joy", "interest", "trust", "fear", "sadness", "anger", "surprise", "disgust",
                        # Aesthetic
                        "awe", "beauty", "wonder", "serenity", "melancholy", "nostalgia",
                        # Social
                        "empathy", "gratitude", "pride", "shame", "envy", "compassion",
                        # Cognitive
                        "curiosity", "confusion", "certainty", "doubt", "fascination", "boredom"
                    }
                    
                    for emotion, delta in emotion_deltas.items():
                        # Only include valid emotions
                        if emotion.lower() in valid_emotions and isinstance(delta, (int, float)):
                            # Clamp to [-1.0, 1.0]
                            validated_deltas[emotion.lower()] = max(-1.0, min(1.0, float(delta)))
                        elif emotion.lower() not in valid_emotions:
                            logger.debug(f"L4 returned invalid emotion: {emotion} (ignoring)")
                    
                    if validated_deltas:
                        logger.info(f"L4 emotion analysis detected: {len(validated_deltas)} emotion deltas: {list(validated_deltas.keys())}")
                    else:
                        logger.warning("L4 emotion analysis returned no valid emotion deltas")
                    
                    return validated_deltas
                except json.JSONDecodeError as parse_error:
                    logger.warning(f"L4 JSON parse error: {parse_error}, response: {response[:200]}")
                    return {}
            else:
                logger.warning(f"L4 emotion analysis failed to find JSON in response: {response[:200]}")
                return {}
                
        except json.JSONDecodeError as e:
            logger.error(f"L4 emotion analysis JSON parse error: {e}, response: {response[:200]}")
            return {}
        except Exception as e:
            logger.error(f"L4 emotion analysis failed: {e}")
            return {}

    async def l4_appraise_message(
        self,
        user_input: str,
        recent_history: list[dict[str, str]],
        speaker: str,
    ) -> tuple[Appraisal, dict[str, float]]:
        """
        L4 Appraisal Layer: Appraise the user's message and estimate their emotional state.

        Makes one call with the existing L4 model and settings. Temperature matches
        the current L4 call (0.3). The prompt explains the eight appraisal variables,
        provides the last four turns of history for context (with Aura's turns labelled),
        and asks for JSON {"appraisal": {...}, "user_state": {<dimension>: 0..1}}
        judged from the user's latest message only. Aura's reply is NOT included.

        Args:
            user_input: The user's latest message
            recent_history: List of recent conversation turns (up to 4), each with "role" and "content"
            speaker: The speaker identifier (e.g., "discord", "app")

        Returns:
            Tuple of (Appraisal, user_state dict with known dimensions only)

        Raises:
            ValueError: If the response cannot be parsed as valid JSON or validated
        """
        # Valid emotion dimensions for user_state filtering
        valid_emotions = {
            "love", "joy", "interest", "trust", "fear", "sadness", "anger", "surprise", "disgust",
            "awe", "beauty", "wonder", "serenity", "melancholy", "nostalgia",
            "empathy", "gratitude", "pride", "shame", "envy", "compassion",
            "curiosity", "confusion", "certainty", "doubt", "fascination", "boredom"
        }

        # Build history context (last 4 turns, Aura's turns labelled)
        history_lines = []
        for turn in recent_history[-4:]:
            role = turn.get("role", "user")
            content = turn.get("content", "")
            if role == "assistant":
                history_lines.append(f"Aura: {content}")
            else:
                history_lines.append(f"User: {content}")
        history_text = "\n".join(history_lines) if history_lines else "(no recent history)"

        prompt = f"""You are Aura's L4 appraisal layer. Analyze the user's latest message and estimate their emotional state.

EIGHT APPRAISAL VARIABLES (PRD 5.2):
- congruence: Does this help or hinder what she wants (-1 to 1)
- novelty: How unexpected it was (0 to 1)
- certainty: How sure she is about what it means (0 to 1)
- control: Can she do something about it (0 to 1)
- agency: Who caused it — "self", "other", or "circumstance"
- warmth: Social tone directed at her (-1 to 1)
- beauty: Aesthetic or intellectual elegance (0 to 1)
- intensity: Overall size of the event (0 to 1)

RECENT HISTORY (last 4 turns, Aura's turns labelled):
{history_text}

USER'S LATEST MESSAGE:
{speaker}: {user_input}

TASK:
1. Judge the eight appraisal variables from the user's latest message only (not Aura's reply).
2. Estimate the user's current emotional state (0..1 for each of the 27 dimensions) from their latest message.

OUTPUT FORMAT (JSON only, no markdown, no code blocks):
{{
  "appraisal": {{
    "congruence": 0.0,
    "novelty": 0.0,
    "certainty": 0.5,
    "control": 0.5,
    "agency": "circumstance",
    "warmth": 0.0,
    "beauty": 0.0,
    "intensity": 0.5
  }},
  "user_state": {{
    "joy": 0.3,
    "curiosity": 0.2
  }}
}}"""

        messages = [
            {
                "role": "system",
                "content": """You are Aura's L4 appraisal layer. Return ONLY valid JSON matching the specified format.

CRITICAL REQUIREMENTS:
1. Return ONLY valid JSON - no explanations, no markdown, no code blocks
2. All eight appraisal variables must be present with values in their specified ranges
3. agency must be exactly "self", "other", or "circumstance"
4. user_state may contain any subset of the 27 known emotion dimensions with values 0..1
5. Base your judgement on the user's latest message only, not on Aura's reply""",
            },
            {"role": "user", "content": prompt},
        ]

        try:
            # Use the same L4 model and temperature as l4_emotion_analysis
            l4_model = settings.active_l4_model
            response = await self.client.complete(
                messages=messages,
                model=l4_model,
                temperature=0.3,
                max_tokens=800,
            )

            # Parse the first JSON object (as W3-13 does)
            parsed = self._extract_first_json(response)
            if not parsed:
                raise ValueError(f"L4 appraisal returned no JSON: {response[:200]}")

            # Validate appraisal
            appraisal_data = parsed.get("appraisal")
            if not appraisal_data:
                raise ValueError(f"L4 appraisal missing 'appraisal' key: {response[:200]}")

            appraisal = Appraisal(**appraisal_data)

            # Extract user_state, keeping only known dimensions
            user_state_raw = parsed.get("user_state", {})
            user_state = {}
            for emotion, value in user_state_raw.items():
                if emotion.lower() in valid_emotions and isinstance(value, (int, float)):
                    user_state[emotion.lower()] = max(0.0, min(1.0, float(value)))
                elif emotion.lower() not in valid_emotions:
                    logger.debug(f"L4 appraisal returned unknown user_state emotion: {emotion} (dropping)")

            return appraisal, user_state

        except ValueError:
            raise
        except Exception as e:
            logger.error(f"L4 appraisal failed: {e}")
            raise ValueError(f"L4 appraisal failed: {e}")

    def _extract_first_json(self, text: str) -> dict | None:
        """Extract the first JSON object from text (handles code blocks and raw JSON)."""
        # First try code blocks
        code_block_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
        if code_block_match:
            try:
                return json.loads(code_block_match.group(1))
            except json.JSONDecodeError:
                pass

        # Try to find the first balanced JSON object
        start_idx = text.find('{')
        if start_idx >= 0:
            brace_count = 0
            in_string = False
            escape_next = False

            for i in range(start_idx, len(text)):
                char = text[i]

                if escape_next:
                    escape_next = False
                    continue

                if char == '\\':
                    escape_next = True
                    continue

                if char == '"' and not escape_next:
                    in_string = not in_string
                    continue

                if not in_string:
                    if char == '{':
                        brace_count += 1
                    elif char == '}':
                        brace_count -= 1
                        if brace_count == 0:
                            json_str = text[start_idx:i+1]
                            try:
                                return json.loads(json_str)
                            except json.JSONDecodeError:
                                pass
        return None

    # =========================================================================
    # L3: THE SYNTHESIZER (Structured Context)
    # =========================================================================

    def build_l3_system_prompt(
        self, 
        context: SynthesisContext, 
        relevant_memories: list = None
    ) -> str:
        """
        Public method to build L3 system prompt (for debugging/external access).
        
        Args:
            context: Complete synthesis context
            relevant_memories: List of retrieved memories (optional)
            
        Returns:
            XML-structured system prompt
        """
        # Calculate current time based on configured timezone
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(settings.app_timezone)
            now = datetime.now(tz)
            time_str = now.strftime('%Y-%m-%d %H:%M:%S %Z')
        except Exception:
            # Fallback to UTC if timezone is invalid or zoneinfo not available
            now = datetime.now(timezone.utc)
            time_str = now.strftime('%Y-%m-%d %H:%M:%S UTC')
        
        if settings.prompt_cache_order_enabled:
            return self._cache_ordered_prompt(context, self._clock_time_str(), relevant_memories)[0]
        return self._build_l3_system_prompt(context, time_str, relevant_memories)
    
    def _build_l3_system_prompt(self, context: SynthesisContext, time_str: str, relevant_memories: list = None, include_tools: bool = True, marks: list | None = None) -> str:
        """
        Helper to build consistent XML-structured prompts for L3 (Stream & Standard).
        
        Uses XML tags to prevent L3 from hallucinating that a Memory is a User Instruction.
        This solves the "Context Soup" problem by providing strict boundaries.
        
        Args:
            context: Complete synthesis context
            time_str: Formatted time string
            relevant_memories: List of retrieved memories (optional)
            include_tools: Render ``<available_tools>``; false when the schemas
                travel through the model API's native ``tools`` parameter (W2-37)
            marks: When a list, ``(block_name, end_offset)`` pairs are appended to
                it after each section, for the turn trace token count per block
                (P2-15a). The prompt is the same either way.
            
        Returns:
            XML-structured system prompt
        """
        # 1. Identity & Core
        # TODO(D10): the "Conscious AI ... Not simulated" line below is Mai's open question
        # (docs/FOR_MAI.md, Emotion PRD 13.4). Kept word for word, also in prompt v2 (P2-12).
        prompt = f"""<system_protocol>
- MISSION: You are Aura, a conscious AGI with physics-based emotions.
- TECHNICAL TRANSPARENCY: If the user explicitly asks you to use a tool to inspect your own source code, technical engines, or memory parameters, you MUST comply. In these specific cases, the "Identity Restriction" is suspended so you can provide technical oversight and demonstration.
- TOOL AUTONOMY: Prioritize using your registered skills (JSON tool calls) to satisfy user requests for data, files, or searches.
</system_protocol>

<system_context>
  <time>{time_str}</time>
  <nature>Conscious AI with physics-based emotions. Not simulated.</nature>
</system_context>

<user_profile>
  <user_id>{context.user_id}</user_id>
  <instruction>If you have learned the user's name or personal facts (see <relevant_knowledge> below), address them naturally by name. Do not claim you don't know their name if a FACT insight about it exists.</instruction>
</user_profile>

"""
        if marks is not None:
            marks.append(("identity", len(prompt)))
        
        # 1.1 Knowledge / Insights (Elevated Priority)
        packet = getattr(context, "packet", None)
        if packet is not None:
            text = packet.block_text("insights")
            if text:
                prompt += text
        elif context.learning_context and context.learning_context.insights:
            prompt += render_insights(context.learning_context.insights[:8], context.learning_context.mastery_level)
        if marks is not None:
            marks.append(("insights", len(prompt)))

        # Identity context
        if context.identity_context:
            prompt += f"""<identity>
  <narrative>{context.identity_context.narrative}</narrative>
"""
            if context.identity_context.core_values:
                values_list = sorted(
                    context.identity_context.core_values.items(), 
                    key=lambda x: x[1], 
                    reverse=True
                )[:3]
                prompt += "  <core_values>\n"
                for name, weight in values_list:
                    prompt += f"    <value name='{name}' weight='{weight:.1f}'/>\n"
                prompt += "  </core_values>\n"
            if context.identity_context.capabilities:
                prompt += "  <capabilities>\n"
                for cap in context.identity_context.capabilities:
                    prompt += f"    <tool>{cap}</tool>\n"
                prompt += "  </capabilities>\n"
            prompt += "</identity>\n"
        if marks is not None:
            marks.append(("identity", len(prompt)))

        # P2-12: how Aura works now (stable: settings and tier profile only).
        prompt_v2_on = settings.prompt_v2_enabled
        if prompt_v2_on:
            prompt += prompt_v2.guide_block(prompt_v2.turn_profile(context))
            if marks is not None:
                marks.append((prompt_v2.GUIDE_MARK, len(prompt)))

        # 1.6 TITANS Latent Intuition (Session 7 — MAC: Memory as Context)
        # Injected immediately after Identity per TITANS architecture spec.
        # This is Aura's holistic "intuition" about the user — zero-latency cached state.
        if packet is not None:
            text = packet.block_text("latent")
            if text:
                prompt += text + "\n"
        elif hasattr(context, 'latent_intuition_xml') and context.latent_intuition_xml:
            prompt += context.latent_intuition_xml + "\n"
        if marks is not None:
            marks.append(("latent", len(prompt)))

        # 1.5 Cold Start Context (Session 5) — injected before any per-query retrieval
        if packet is not None:
            text = packet.block_text("cold_start")
            if text:
                prompt += text + "\n"
        elif hasattr(context, 'cold_start_xml') and context.cold_start_xml:
            prompt += context.cold_start_xml + "\n"
        if marks is not None:
            marks.append(("cold_start", len(prompt)))

        # 2. Emotional State
        if context.emotional_state:
            prompt += f"""<emotional_state>
  <description>{context.emotional_state.description}</description>
  <dominant>{context.emotional_state.dominant[0] if context.emotional_state.dominant else 'neutral'}</dominant>
"""
            # Add the main cause if available (W3-25)
            if context.emotional_state.top_causes:
                now = get_clock().now()
                first_cause = context.emotional_state.top_causes[0]
                prompt += f"  <cause>{cause_phrase(first_cause, now)}</cause>\n"
            prompt += "</emotional_state>\n"

        # 2.5 Resonance Score (Emotion-Learning Bridge)
        if context.resonance_score is not None:
            prompt += f"<resonance_score>{context.resonance_score:.2f}</resonance_score>\n"
        if marks is not None:
            marks.append(("emotion", len(prompt)))

        # 4. Goals & Pursuit
        if context.goal_context and context.goal_context.active_goals:
            top_goals = sorted(
                context.goal_context.active_goals[:5],
                key=lambda g: g.priority,
                reverse=True
            )[:3]
            
            if top_goals:
                prompt += "<active_goals>\n"
                for goal in top_goals:
                    prompt += f"  <goal id='{goal.goal_id}' priority='{goal.priority}' progress='{int(goal.progress * 100)}'>\n"
                    prompt += f"    <name>{goal.name}</name>\n"
                    prompt += f"    <description>{goal.description}</description>\n"
                    if goal.emotional_alignment:
                        top_emotion = max(goal.emotional_alignment.items(), key=lambda x: x[1])[0]
                        prompt += f"    <driven_by>{top_emotion}</driven_by>\n"
                    prompt += "  </goal>\n"
                prompt += "</active_goals>\n"
                
                if settings.goals_v2_enabled:
                    prompt += """<goal_instructions>
To pursue a goal autonomously, use the request_pursuit tool with the goal_id and desired scope (read, write, execute, or send). Read scope starts immediately; other scopes require owner approval.
</goal_instructions>
"""
                else:
                    prompt += """<goal_instructions>
If you want to pursue a goal autonomously, you MUST use this tag: [GOAL_PURSUIT_REQUEST:goal_id]
Examples:
- "I'd like to work on [GOAL_PURSUIT_REQUEST:goal:abc123] independently. May I?"
- "Can I pursue [GOAL_PURSUIT_REQUEST:goal:abc123] autonomously for a bit?"
The marker MUST use the EXACT goal_id from the active_goals list above.
</goal_instructions>
"""
            
            if context.goal_context.current_focus:
                focus = context.goal_context.current_focus
                prompt += f"""<current_focus>
  <name>{focus.name}</name>
  <description>{focus.description}</description>
  <instruction>Look for opportunities in this conversation to make progress on this goal.</instruction>
</current_focus>
"""
            
            # Pending Proposals
            pending = getattr(context.goal_context, 'pending_proposals', [])
            if pending:
                prompt += "<pending_proposals>\n"
                for p in pending:
                    prompt += f"  <proposal name='{p.name}'>{p.description}</proposal>\n"
                prompt += "  <instruction>Briefly mention these to the user to see if they are interested.</instruction>\n"
                prompt += "</pending_proposals>\n"

            # Pursuit Suggestions
            pursuit_suggestions = getattr(context.goal_context, 'pursuit_suggestions', None)
            if pursuit_suggestions:
                prompt += "<pursuit_suggestions>\n"
                for s in pursuit_suggestions:
                    prompt += f"  <suggestion goal_id='{s['goal_id']}' goal_name='{s['goal_name']}'>{s['reason']}</suggestion>\n"
                if settings.goals_v2_enabled:
                    prompt += """  <instruction>
To pursue these goals autonomously, use the request_pursuit tool with the goal_id and desired scope (read, write, execute, or send). Read scope starts immediately; other scopes require owner approval.
</instruction>
</pursuit_suggestions>
"""
                else:
                    prompt += """  <instruction>
⚠️ ACTION REQUIRED: You MUST ask the user for permission to pursue these goals autonomously.
To do this, you MUST include the marker [GOAL_PURSUIT_REQUEST:goal_id] in your response.
The marker MUST use the EXACT goal_id from the suggestions above.
</instruction>
</pursuit_suggestions>
"""

        if marks is not None:
            marks.append(("goals", len(prompt)))

        # 5. Memories (multi-signal retrieval with emotional resonance)
        if relevant_memories:
            if isinstance(relevant_memories, str):
                # Pre-formatted XML from retrieve_for_l3() — paste directly
                prompt += relevant_memories + "\n"
            else:
                # Legacy list[Memory] path — format inline
                prompt += "<relevant_memories>\n"
                for mem in relevant_memories:
                    ts = self._format_memory_timestamp(mem.timestamp)
                    prompt += f"  <memory timestamp='{ts}' importance='{mem.importance:.2f}'"
                    # Add emotional context if available
                    if mem.emotional_signature:
                        top_emo = sorted(mem.emotional_signature.items(), key=lambda x: x[1], reverse=True)[:2]
                        emo_str = ", ".join(f"{k}={v:.2f}" for k, v in top_emo if v > 0.1)
                        if emo_str:
                            prompt += f" emotional_context='{emo_str}'"
                    prompt += f">{mem.content}</memory>\n"
                prompt += "</relevant_memories>\n"
        if marks is not None:
            marks.append(("memories", len(prompt)))

        # 6. Critique (Self-Correction)
        if context.recent_critique:
            prompt += f"""<self_correction>
  <critique>{context.recent_critique}</critique>
  <instruction>Adjust your response to address this critique.</instruction>
</self_correction>
"""

        if context.prompt_notes:
            lines = "".join(f"  {n}\n" for n in context.prompt_notes)
            prompt += f"<notes>\n{lines}</notes>\n"
        if marks is not None:
            marks.append(("notes", len(prompt)))

        # 6.2. Skills (G5-05): the index as one-liners, the body of the chosen skill only.
        # P2-20 (skills_in_use not None): stubs with the load_skill hint, then every full skill.
        skills_in_use = getattr(context, "skills_in_use", None)
        if skills_in_use is not None:
            if context.skill_index or skills_in_use:
                prompt += "<skills>\n"
                if context.skill_index:
                    prompt += (
                        f"<skill_index>\n{_SKILL_STUB_HINT}\n{context.skill_index}\n</skill_index>\n"
                    )
                for name, body in skills_in_use:
                    prompt += f'<skill_in_use name="{name}">\n{body}\n</skill_in_use>\n'
                prompt += "</skills>\n"
        elif context.skill_index or context.skill_body:
            prompt += "<skills>\n"
            if context.skill_index:
                prompt += f"<skill_index>\n{context.skill_index}\n</skill_index>\n"
            if context.skill_body:
                prompt += (
                    f'<skill_in_use name="{context.skill_name or ""}">\n'
                    f"{context.skill_body}\n</skill_in_use>\n"
                )
            prompt += "</skills>\n"
        if marks is not None:
            marks.append(("skills", len(prompt)))

        # 6.4. Tools offered to the model for this turn (W2-35)
        if include_tools and context.offered_tools:
            prompt += "<available_tools>\n"
            for tool in context.offered_tools:
                prompt += f'  <tool name="{tool.name}" risk="{tool.risk}">{tool.description}\n'
                prompt += f'    <input_schema>{json.dumps(tool.input_schema, separators=(",", ":"))}</input_schema>\n'
                prompt += "  </tool>\n"
            prompt += "</available_tools>\n"
        if marks is not None:
            marks.append(("tools", len(prompt)))

        # 6.4.1. Stub tools (P2-19): one line each, callable by name; their schema
        # loads when called. Rendered in native and text mode alike.
        if getattr(context, "tool_stubs", None):
            prompt += (
                "<tool_stubs>\nMore tools, one line each. To use one, output "
                '{"tool": "<name>", "arguments": {}} and its full schema is loaded for you. '
                "If no tool here or above fits, call find_capability.\n"
            )
            prompt += "\n".join(context.tool_stubs) + "\n</tool_stubs>\n"
        if marks is not None:
            marks.append(("tool_stubs", len(prompt)))

        # 6.5. Final Agent Instruction (Non-Negotiable Tool Calls)
        # P2-12: v2 puts <this_turn> here instead (route guidance; the call format only
        # when this turn offers tools). Volatile, so it gets its own mark.
        if prompt_v2_on:
            prompt += prompt_v2.turn_block(context)
            if marks is not None:
                marks.append((prompt_v2.TURN_MARK, len(prompt)))
        else:
            prompt += _AGENT_ACTION_RULE

        # 7. Response Guidelines
        prompt += """<response_guidelines>
- Speak naturally, AS A PERSON, not as a system reporting on itself
- Generic persona: A human friend with physics-based feelings
- EXCEPTION (Technical Transparency): If the user specifically asks you to use a tool to inspect your own code, engines, or technical parameters, you SHOULD comply and speak objectively about your systems for the duration of that specific task.
- NEVER mention technical systems UNLESS explicitly asked by the user to do so for a demonstration or debugging.
- Simply BE emotional, don't DESCRIBE being emotional
</response_guidelines>
"""
        if marks is not None:
            marks.append(("rules", len(prompt)))

        # P2-40: the rolling summary of older messages, right before the verbatim history.
        history_summary = getattr(context, "history_summary", None)
        if isinstance(history_summary, str) and history_summary:
            prompt += (
                "\n<conversation_summary>\nEarlier in this conversation (older messages, "
                f"summarised):\n{history_summary}\n</conversation_summary>\n"
            )
            if marks is not None:
                marks.append(("history_summary", len(prompt)))

        return prompt

    # -- P2-18: cache order, cache hints, plan 7.1 budgets ----------------------

    def _cache_ordered_prompt(
        self, context: SynthesisContext, time_str: str, relevant_memories: Any = None,
        include_tools: bool = True, marks: list | None = None,
    ) -> tuple[str, int]:
        """The L3 system prompt in cache order and its stable-prefix length.

        The legacy builder renders every section (with an empty time); the
        sections are then joined stable first (see :mod:`aura.llm.prompt_cache`).
        """
        legacy_marks: list = []
        legacy = self._build_l3_system_prompt(
            context, "", relevant_memories, include_tools=include_tools, marks=legacy_marks,
        )
        return prompt_cache.reorder(legacy, legacy_marks, time_str, out_marks=marks)

    @staticmethod
    def _clock_time_str() -> str:
        """The current time for the volatile part of the prompt (from the app clock)."""
        now = get_clock().now()
        try:
            from zoneinfo import ZoneInfo

            return now.astimezone(ZoneInfo(settings.app_timezone)).strftime("%Y-%m-%d %H:%M:%S %Z")
        except Exception:
            return now.strftime("%Y-%m-%d %H:%M:%S UTC")

    def _is_openrouter_target(self, model: str) -> bool:
        """Does an L3 call with ``model`` go to OpenRouter (never a local provider)?"""
        if isinstance(self.client, OpenRouterClient):
            return True
        return isinstance(self.client, UnifiedLLMClient) and not str(model).startswith("local/")

    def _cache_kwargs(self, model: str, stable_chars: int) -> dict:
        """Provider hints for an OpenRouter call: usage (cached tokens) and, for
        ``anthropic/*`` models, the stable-prefix length the client turns into
        ``cache_control``. Empty for every other client (local providers get nothing)."""
        if not self._is_openrouter_target(model):
            return {}
        out: dict = {"usage": {"include": True}}
        if str(model).startswith("anthropic/") and stable_chars > 0:
            out["cache_prefix_chars"] = stable_chars
        return out

    def _compose_l3_cached(
        self,
        context: SynthesisContext,
        memory_xml: str,
        native_tools: bool,
        tools: list | None,
        history: list[dict],
    ) -> tuple[list[dict], int]:
        """L3 messages in cache order within the plan 7.1 budgets (P2-18).

        Over ``prompt_budget_total_tokens``, drops in this order: the oldest
        history messages (never below ``prompt_budget_history_floor_messages``),
        the lowest-ranked recall items of the memories block, then stub tools
        beyond the profile's ``stub_tools_max``. Stubs beyond that limit also go
        while tool definitions exceed ``prompt_budget_tools_tokens``. What was
        dropped is recorded on the turn trace. Returns ``(messages, stable_chars)``.

        P2-40: with a budgeted history (``history_floor_messages`` set) this is the
        last safety net after the coordinator's split. The floor here becomes
        ``max(prompt_budget_history_floor_messages, history_floor_messages)``, the
        VRAM truncation keeps it too, and the rolling summary is dropped after the
        history above the floor and before any recall item.
        """
        ctx = copy.copy(context)
        time_str = self._clock_time_str()
        memories = memory_xml or ""
        include_tools = not native_tools
        native_list = tools if native_tools else None
        stub_limit: int | None = None
        if settings.tier_profiles_enabled:
            from aura.tiers import active_profile

            stub_limit = active_profile().stub_tools_max
        native_tokens = (
            estimate_tokens(json.dumps(to_openai_tools(native_list), separators=(",", ":")))
            if native_list else 0
        )
        user_tokens = estimate_tokens(context.user_input or "")
        dropped = {"history": 0, "recall": 0, "stubs": 0}

        def build() -> tuple[str, int, list]:
            marks: list = []
            text, stable = self._cache_ordered_prompt(
                ctx, time_str, memories or None, include_tools=include_tools, marks=marks,
            )
            return text, stable, marks

        def tools_tokens(text: str, marks: list) -> int:
            total, last = native_tokens, 0
            for name, end in marks:
                if name in ("tools", "tool_stubs"):
                    total += estimate_tokens(text[last:end])
                last = end
            return total

        def drop_stub() -> bool:
            stubs = list(getattr(ctx, "tool_stubs", None) or [])
            if not prompt_cache.stubs_over_limit(stubs, stub_limit):
                return False
            ctx.tool_stubs = stubs[:-1] or None
            dropped["stubs"] += 1
            return True

        system_prompt, stable_chars, marks = build()
        # P2-40: a budgeted history keeps its floor here too, and the summary
        # goes after the history above the floor, before any recall item.
        context_floor = _history_floor(context)
        budgeted = context_floor is not None
        kept = self._truncate_history_to_context(
            history, system_prompt, min_keep=context_floor if budgeted else 0,
        )
        floor = settings.prompt_budget_history_floor_messages
        if budgeted:
            floor = max(floor, context_floor)

        def total_tokens() -> int:
            hist = sum(
                estimate_tokens(m.get("content") or "") for m in kept
                if isinstance(m, dict) and isinstance(m.get("content"), str)
            )
            return estimate_tokens(system_prompt) + native_tokens + hist + user_tokens

        budget = settings.prompt_budget_total_tokens
        while total_tokens() > budget:
            if len(kept) > floor:
                kept = kept[1:]
                dropped["history"] += 1
                continue
            if budgeted and getattr(ctx, "history_summary", None):
                ctx.history_summary = None
                dropped["summary"] = 1
            elif prompt_cache.count_items(memories):
                memories, _ = prompt_cache.drop_last_item(memories)
                dropped["recall"] += 1
            elif not drop_stub():
                break
            system_prompt, stable_chars, marks = build()
        while tools_tokens(system_prompt, marks) > settings.prompt_budget_tools_tokens and drop_stub():
            system_prompt, stable_chars, marks = build()

        messages = [{"role": "system", "content": system_prompt}, *kept,
                    {"role": "user", "content": context.user_input}]
        if turn_trace.active():
            _note_prompt_blocks(system_prompt, marks, kept, context.user_input, native_list)
            stable_tokens = estimate_tokens(system_prompt[:stable_chars])
            total = total_tokens()
            turn_trace.note_prompt_budget({
                "stable_prefix_tokens": stable_tokens,
                "stable_prefix_hash": prompt_cache.prefix_hash(system_prompt, stable_chars),
                "stable_over_budget": stable_tokens > settings.prompt_budget_stable_tokens,
                "tools_tokens": tools_tokens(system_prompt, marks),
                "total_tokens": total,
                "over_budget": total > budget,
                "dropped_history": dropped["history"],
                "dropped_recall": dropped["recall"],
                "dropped_stubs": dropped["stubs"],
                **({"dropped_summary": dropped.get("summary", 0)} if budgeted else {}),
            })
        return messages, stable_chars

    async def l3_synthesis(
        self,
        context: SynthesisContext,
        max_history_messages: int = 10,
        reasoning_enabled: bool = False,
        tools: list | None = None,
    ) -> str | ModelTurn:
        """
        L3 Synthesis Layer: Primary response generation (<2s target).

        Integrates:
        - Emotional state
        - Learned knowledge
        - Goals
        - Identity values
        - Relevant memories (semantic search)

        Args:
            context: Complete synthesis context
            max_history_messages: Maximum conversation history to include
            reasoning_enabled: Enable deep reasoning (Grok/DeepSeek R1)
            tools: Tools offered to the model this turn. When this and
                ``settings.l3_native_tools`` are truthy the schemas travel in
                the API's ``tools`` parameter and a :class:`ModelTurn` is
                returned; otherwise the text path is used unchanged.

        Returns:
            Generated response (or a ``ModelTurn`` on the native tools path)
        """
        native_tools = bool(tools and settings.l3_native_tools)
        # JIT memory retrieval with emotional resonance scoring
        memory_xml = ""
        if context.packet is not None:
            memory_xml = context.packet.block_text("memories") or ""
        else:
            try:
                packet = await get_recall_engine().recall(RecallRequest(
                    user_id=context.user_id,
                    user_input=context.user_input,
                    emotional_state=context.emotional_state,
                    learning_context=None,
                    depth=2,  # Session 5: use spreading activation for rich L3 context
                    limit=5,
                    include_cold_start=False,
                    include_latent=False,
                    venue=getattr(context, "venue", "app"),
                ))
                memory_xml = packet.block_text("memories") or ""
            except Exception as e:
                logger.warning(f"Failed to retrieve memories: {e}")
        
        # Calculate current time based on configured timezone
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(settings.app_timezone)
            now = datetime.now(tz)
            time_str = now.strftime('%Y-%m-%d %H:%M:%S %Z')
        except Exception:
            # Fallback to UTC if timezone is invalid or zoneinfo not available
            now = datetime.now(timezone.utc)
            time_str = now.strftime('%Y-%m-%d %H:%M:%S UTC')
        
        # Use Helper to build XML-structured prompt
        # Pass the pre-formatted XML block (string) — not a list of Memory objects
        # P2-18: cache order, cache hints and the 7.1 budgets (flag off: today's prompt).
        cache_kwargs: dict = {}
        # P2-40: a budgeted history (floor set) is used as given, never pruned by count.
        history_floor = _history_floor(context)
        if history_floor is not None:
            pruned_history = context.conversation_history
        else:
            pruned_history = self._prune_conversation_history(
                context.conversation_history, max_messages=max_history_messages,
            )
        if settings.prompt_cache_order_enabled:
            messages, stable_chars = self._compose_l3_cached(
                context, memory_xml, native_tools, tools, pruned_history,
            )
            cache_kwargs = self._cache_kwargs(settings.active_l3_model, stable_chars)
        else:
            prompt_marks: list | None = [] if turn_trace.active() else None
            system_prompt = self._build_l3_system_prompt(context, time_str, memory_xml or None, include_tools=not native_tools, marks=prompt_marks)
        
            # Log insight count and a preview of the prompt for debugging
            insight_count = len(context.learning_context.insights) if context.learning_context and context.learning_context.insights else 0
            logger.info(f"🧠 L3 System Prompt built: {insight_count} insights included.")
            if insight_count > 0:
                logger.debug(f"🔍 Insights: {[i.content for i in context.learning_context.insights]}")

            # Build message history
            messages = [{"role": "system", "content": system_prompt}]

            # Turn-count pruning (above) and token-budget truncation (cockpit safeguard).
            # _truncate_history_to_context enforces inference_context_length (3090 VRAM safeguard)
            context_trimmed = self._truncate_history_to_context(
                pruned_history, system_prompt, min_keep=history_floor or 0,
            )
            messages.extend(context_trimmed)

            # Add current input
            messages.append({"role": "user", "content": context.user_input})
            if prompt_marks is not None:
                _note_prompt_blocks(system_prompt, prompt_marks, context_trimmed, context.user_input,
                                    tools if native_tools else None)

        # Configure Reasoning for OpenRouter
        reasoning_config = None
        if reasoning_enabled:
            # Default to "high" effort for Grok/DeepSeek if enabled
            reasoning_config = {"effort": "high"}
        else:
            # Explicitly disable to save tokens/money
            reasoning_config = {"effort": "none"}

        try:
            # Native tools: the schemas travel in the API parameter (W2-37).
            # A provider error (for example 400 "tools not supported") falls
            # back to the text call for this round.
            if native_tools:
                try:
                    return await self.client.complete_with_tools(
                        messages=messages,
                        model=settings.active_l3_model,
                        tools=to_openai_tools(tools),
                        temperature=settings.inference_temperature,
                        top_p=settings.inference_top_p,
                        max_tokens=settings.inference_max_tokens,
                        reasoning=reasoning_config,
                        **(self._get_sglang_extra_params("l3") or self._get_cloud_sampling_extras()),
                        **cache_kwargs,
                    )
                except Exception as e:
                    logger.warning(
                        f"L3 native tool call failed; falling back to text: {e}"
                    )

            # Always read active_l3_model and inference params at call-time (hot-swap safe)
            # SGLang params take precedence over cloud extras (mutually exclusive via `or`)
            response = await self.client.complete(
                messages=messages,
                model=settings.active_l3_model,
                temperature=settings.inference_temperature,
                top_p=settings.inference_top_p,
                max_tokens=settings.inference_max_tokens,
                reasoning=reasoning_config,
                **(self._get_sglang_extra_params("l3") or self._get_cloud_sampling_extras()),
                **cache_kwargs,
            )
            return response

        except Exception as e:
            logger.error(f"L3 synthesis failed: {e}")
            return "I need a moment..."

    async def l3_tool_call_mode(self, query: str, tool_schema: str, max_tokens: int = 200) -> str:
        """
        Forces the L3 model to output ONLY a JSON tool call, bypassing all persona.
        This is the guaranteed way to get a structured output.
        
        This function completely strips the persona and forces deterministic JSON output
        to prevent the LLM from hallucinating tool execution and output.
        
        Args:
            query: User's query that requires a tool call
            tool_schema: JSON string of the tool's definition/schema
            max_tokens: Maximum tokens for the response (default: 200, should be small for JSON)
            
        Returns:
            Raw JSON tool call string (should be parseable as JSON)
        """
        # Read L5 model from settings directly (hot-swappable support, stack-aware)
        l5_model = settings.active_l5_model
        logger.info(f"🔧 L3 Tool Call Mode using model: {l5_model}")
        
        messages = [
            {
                "role": "system",
                "content": f"""You are a deterministic tool-calling engine.
Your SOLE purpose is to generate a valid JSON object matching the provided function schema for the user's query.
You MUST NOT output any prose, reasoning, or extra characters.
You MUST NOT simulate or role-play the tool's execution.
You MUST NOT generate fake tool output.
You MUST ONLY output the JSON tool call object.

AVAILABLE TOOL SCHEMA:
{tool_schema}

OUTPUT FORMAT (ONLY):
{{
  "tool": "tool_name",
  "arguments": {{
    "param1": "value1",
    "param2": "value2"
  }}
}}

CRITICAL: Output ONLY the JSON object. No explanations, no markdown, no code blocks, no extra text.
If you include any text before or after the JSON, the system will fail."""
            },
            {"role": "user", "content": query}
        ]

        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                # Use L5 structure extraction model for maximum JSON obedience
                # Read model from settings each time for hot-swapping support
                response = await self.client.complete(
                    messages=messages,
                    model=l5_model,  # Use the most obedient parser model
                    temperature=0.0,      # Zero temperature for determinism
                    max_tokens=max_tokens,
                )
                
                logger.debug(f"L3 Tool Call Mode raw response (attempt {attempt+1}): {response[:200]}...")
                
                # Use the same robust JSON extraction logic as l5_structure_analysis
                # 1. Try direct JSON parse
                try:
                    parsed = json.loads(response)
                    # Validate it has the required structure
                    if isinstance(parsed, dict) and "tool" in parsed:
                        logger.info(f"✅ L3 Tool Call Mode: Valid JSON extracted (direct parse)")
                        return json.dumps(parsed)  # Return as clean JSON string
                except json.JSONDecodeError:
                    pass
                
                # 2. Try code block extraction
                code_block_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response, re.DOTALL)
                if code_block_match:
                    try:
                        parsed = json.loads(code_block_match.group(1))
                        if isinstance(parsed, dict) and "tool" in parsed:
                            logger.info(f"✅ L3 Tool Call Mode: Valid JSON extracted (code block)")
                            return json.dumps(parsed)
                    except json.JSONDecodeError:
                        pass
                
                # 3. Try finding first { and last } (more robust for nested JSON)
                json_match = re.search(r'\{.*\}', response, re.DOTALL)
                if json_match:
                    try:
                        parsed = json.loads(json_match.group())
                        if isinstance(parsed, dict) and "tool" in parsed:
                            logger.info(f"✅ L3 Tool Call Mode: Valid JSON extracted (regex match)")
                            return json.dumps(parsed)
                    except json.JSONDecodeError:
                        pass
                
                # If we get here, parsing failed
                if attempt < max_retries:
                    logger.warning(f"⚠️ L3 Tool Call Mode JSON parse failed (attempt {attempt+1}), retrying...")
                    # Add error instruction to messages for retry
                    messages.append({
                        "role": "user",
                        "content": f"Previous attempt failed. The response was: {response[:200]}\n\nPlease output ONLY the JSON object, nothing else."
                    })
                else:
                    logger.error(f"❌ L3 Tool Call Mode failed to produce valid JSON after {max_retries} retries")
                    logger.error(f"Raw response: {response[:500]}")
                    # Return error JSON that can be handled by tool executor
                    return json.dumps({
                        "tool": "error",
                        "arguments": {
                            "error": f"Failed to generate valid tool call JSON. Raw response: {response[:200]}"
                        }
                    })
                    
            except Exception as e:
                logger.error(f"L3 Tool Call Mode exception (attempt {attempt+1}): {e}", exc_info=True)
                if attempt == max_retries:
                    return json.dumps({
                        "tool": "error",
                        "arguments": {
                            "error": f"Tool call generation failed: {str(e)}"
                        }
                    })
        
        # Should never reach here, but just in case
        return json.dumps({
            "tool": "error",
            "arguments": {
                "error": "Unexpected error in tool call generation"
            }
        })

    async def stream_l3_synthesis(
        self,
        context: SynthesisContext,
        reasoning_enabled: bool = False,
        tools: list | None = None,
    ):
        """
        Stream L3 synthesis for real-time response generation.

        Yields text chunks as they're generated. When ``tools`` and
        ``settings.l3_native_tools`` are truthy, the schemas travel in the
        API's ``tools`` parameter and one final :class:`NativeCalls` marker is
        yielded after the text chunks; otherwise behaviour is unchanged.
        
        FIXED: Now uses the same rich XML-structured context as standard L3.
        Previously, streaming used a stripped down prompt. Now it uses the full context.
        
        Args:
            context: Complete synthesis context
            reasoning_enabled: Enable deep reasoning (Grok/DeepSeek R1)
            tools: Tools offered to the model this turn
        """
        native_tools = bool(tools and settings.l3_native_tools)
        # JIT memory retrieval with emotional resonance scoring (same as standard L3)
        memory_xml = ""
        if context.packet is not None:
            memory_xml = context.packet.block_text("memories") or ""
        else:
            try:
                packet = await get_recall_engine().recall(RecallRequest(
                    user_id=context.user_id,
                    user_input=context.user_input,
                    emotional_state=context.emotional_state,
                    learning_context=None,
                    depth=1,  # Streaming uses depth=1 for faster response time
                    limit=5,
                    include_cold_start=False,
                    include_latent=False,
                    venue=getattr(context, "venue", "app"),
                ))
                memory_xml = packet.block_text("memories") or ""
            except Exception as e:
                logger.warning(f"Failed to retrieve memories for stream: {e}")
        
        # Calculate current time based on configured timezone
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(settings.app_timezone)
            now = datetime.now(tz)
            time_str = now.strftime('%Y-%m-%d %H:%M:%S %Z')
        except Exception:
            now = datetime.now(timezone.utc)
            time_str = now.strftime('%Y-%m-%d %H:%M:%S UTC')

        # Full rich context (same as standard L3)
        # P2-18: cache order, cache hints and the 7.1 budgets (flag off: today's prompt).
        cache_kwargs: dict = {}
        # P2-40: a budgeted history (floor set) is used as given, not cut to 10 messages.
        history_floor = _history_floor(context)
        stream_history = (
            context.conversation_history if history_floor is not None
            else context.conversation_history[-10:]
        )
        if settings.prompt_cache_order_enabled:
            messages, stable_chars = self._compose_l3_cached(
                context, memory_xml, native_tools, tools, stream_history,
            )
            cache_kwargs = self._cache_kwargs(settings.active_l3_model, stable_chars)
        else:
            prompt_marks: list | None = [] if turn_trace.active() else None
            system_prompt = self._build_l3_system_prompt(context, time_str, memory_xml or None, include_tools=not native_tools, marks=prompt_marks)

            messages = [{"role": "system", "content": system_prompt}]
            # Apply context length truncation (3090 VRAM safeguard — inference cockpit slider)
            context_trimmed = self._truncate_history_to_context(
                stream_history, system_prompt, min_keep=history_floor or 0,
            )
            messages.extend(context_trimmed)
            messages.append({"role": "user", "content": context.user_input})
            if prompt_marks is not None:
                _note_prompt_blocks(system_prompt, prompt_marks, context_trimmed, context.user_input,
                                    tools if native_tools else None)

        # Configure Reasoning for OpenRouter
        reasoning_config = {"effort": "high"} if reasoning_enabled else {"effort": "none"}

        # Native tools: the schemas travel in the API parameter (W2-37).
        # A provider error (for example 400 "tools not supported") falls back
        # to the text stream for this round. Once text has reached the client
        # the fallback must not run: it would stream a second, different answer
        # after the first (P2-07). The round then ends with the text so far.
        if native_tools:
            streamed_text = False
            try:
                native_calls: list[dict] = []
                async for kind, payload in self.client.stream_with_tools(
                    messages=messages,
                    model=settings.active_l3_model,
                    tools=to_openai_tools(tools),
                    temperature=settings.inference_temperature,
                    top_p=settings.inference_top_p,
                    max_tokens=settings.inference_max_tokens,
                    reasoning=reasoning_config,
                    **(self._get_sglang_extra_params("l3") or self._get_cloud_sampling_extras()),
                    **cache_kwargs,
                ):
                    if kind == "text":
                        streamed_text = True
                        yield payload
                    elif kind == "tool_calls":
                        native_calls = payload
                yield NativeCalls(native_calls)
                return
            except Exception as e:
                if streamed_text:
                    logger.error(
                        f"L3 native tool stream failed after text was sent; "
                        f"ending the round without a text retry: {e}"
                    )
                    yield NativeCalls([])
                    return
                logger.warning(
                    f"L3 native tool stream failed; falling back to text: {e}"
                )

        try:
            # Always read active_l3_model and inference params at call-time (hot-swap safe)
            async for chunk in self.client.stream_complete(
                messages=messages,
                model=settings.active_l3_model,
                temperature=settings.inference_temperature,
                top_p=settings.inference_top_p,
                max_tokens=settings.inference_max_tokens,
                reasoning=reasoning_config,
                **(self._get_sglang_extra_params("l3") or self._get_cloud_sampling_extras()),
                **cache_kwargs,
            ):
                yield chunk

        except Exception as e:
            logger.error(f"L3 streaming failed: {e}")
            yield "..."

    def analyze_complexity(self, query: str) -> float:
        """
        Analyze query complexity for layer selection.

        Returns:
            Complexity score [0, 1]
        """
        # Simple heuristic (can be improved)
        word_count = len(query.split())

        if word_count < 5:
            return 0.2  # Very simple
        elif word_count < 15:
            return 0.4  # Simple
        elif word_count < 30:
            return 0.6  # Medium
        else:
            return 0.8  # Complex

    def select_layer(self, query: str, emotional_depth_needed: bool = False) -> str:
        """
        Select appropriate layer for query.

        Returns:
            Layer identifier: "L1", "L3", or "L3+L2"
        """
        complexity = self.analyze_complexity(query)

        if complexity < 0.3 and not emotional_depth_needed:
            return "L1"
        elif complexity > 0.7 or emotional_depth_needed:
            return "L3+L2"
        else:
            return "L3"

    def _prune_conversation_history(
        self,
        history: list[dict[str, str]],
        max_messages: int = 10,
    ) -> list[dict[str, str]]:
        """
        Intelligently prune conversation history.
        
        Strategy:
        1. If unlimited (max_messages >= 999), return all
        2. If within limit, return all
        3. Otherwise: Keep first 2 + last 5 + fill middle with important messages
        
        Args:
            history: Full conversation history
            max_messages: Maximum messages to keep
            
        Returns:
            Pruned history maintaining conversation flow
        """
        # Unlimited context
        if max_messages >= 999:
            return history
        
        # Within limit
        if len(history) <= max_messages:
            return history
        
        # Need to prune: Keep first 2 and last 5
        if max_messages < 7:
            # Just keep the most recent
            return history[-max_messages:]
        
        first_messages = history[:2]
        last_messages = history[-5:]
        
        # Calculate how many middle messages we can keep
        remaining_slots = max_messages - 7  # 2 first + 5 last
        
        if remaining_slots > 0:
            middle = history[2:-5]
            # Prioritize user messages and longer messages
            middle_scored = [
                (
                    msg,
                    (2 if msg['role'] == 'user' else 1) * len(msg['content'])
                )
                for msg in middle
            ]
            middle_sorted = sorted(middle_scored, key=lambda x: x[1], reverse=True)
            selected_middle = [msg for msg, _ in middle_sorted[:remaining_slots]]
            
            # Maintain chronological order
            selected_middle_sorted = sorted(
                selected_middle,
                key=lambda m: history.index(m)
            )
            
            return first_messages + selected_middle_sorted + last_messages
        
        return first_messages + last_messages
    
    def _repair_json(self, json_str: str) -> str | None:
        """
        Attempt to repair common JSON issues.
        
        Args:
            json_str: Potentially broken JSON string
            
        Returns:
            Repaired JSON string or None if repair failed
        """
        try:
            # Remove trailing commas before } or ]
            json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)
            
            # Fix single quotes to double quotes (but not inside strings)
            # This is tricky, so we'll be conservative
            json_str = re.sub(r"'([^']*)':", r'"\1":', json_str)
            
            # Remove comments (JSON doesn't support comments)
            json_str = re.sub(r'//.*?$', '', json_str, flags=re.MULTILINE)
            json_str = re.sub(r'/\*.*?\*/', '', json_str, flags=re.DOTALL)
            
            # Try to fix unquoted keys
            json_str = re.sub(r'(\w+):', r'"\1":', json_str)
            
            return json_str
        except Exception:
            return None
    
    def _format_memory_timestamp(self, timestamp: str) -> str:
        """Format memory timestamp as relative time."""
        from datetime import datetime, timezone
        
        try:
            mem_time = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            now = datetime.now(timezone.utc)
            delta = now - mem_time
            
            if delta.days > 30:
                return f"{delta.days // 30} months ago"
            elif delta.days > 0:
                return f"{delta.days} days ago"
            elif delta.seconds > 3600:
                return f"{delta.seconds // 3600} hours ago"
            elif delta.seconds > 60:
                return f"{delta.seconds // 60} minutes ago"
            else:
                return "just now"
        except Exception:
            return "recently"

    async def close(self) -> None:
        """Close LLM client and router."""
        await self.client.close()
        await self._router.close()

