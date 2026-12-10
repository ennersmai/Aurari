"""Recall Engine — one entry point over today's channels (M2).

This module wires today's four read-path stores into the budgeted assembly step
from :mod:`aura.engines.recall.assembly`. The engine builds :class:`Candidate`
lists from each channel, calls :func:`assemble`, wraps the result blocks into a
:class:`ContextPacket`, and keeps a capped in-memory trace of recent turns.

The engine is the M2 milestone's "one entry point wrapping today's stores ...
no new retrieval logic" (PRD section 6.1): it does not add new queries, scoring,
gating or abstention. A failure in one channel records an entry in
``channel_errors`` and the turn goes on with the other channels, mirroring the
non-critical handlers in today's coordinator.

The engine reads only through the stores it is given — never through the
database directly (PRD 6.1).
"""

from __future__ import annotations

import asyncio
import collections
import logging
import uuid
from typing import Any

from aura.clock import get_clock
from aura.config import settings
from aura.db.query_utils import to_record_id
from aura.engines.memory.v2.identity import visible_in_venue
from aura.models.memory import Memory

from .assembly import assemble, estimate_tokens, normalise_text
from .channels import (
    dense_channel,
    fact_dense_channel,
    fact_entity_channel,
    fact_graph_channel,
    fact_lexical_channel,
    fact_temporal_channel,
    lexical_channel,
    _episode_visibility,
    _rid,
)
from .fusion import rrf
from .gate import needs_recall
from .models import (
    Block,
    BlockKind,
    Candidate,
    ContextPacket,
    RecallRequest,
    RecallTrace,
    TraceItem,
)
from .query import build_queries
from .rerank import RerankCandidate, rerank
from .render import render_insights

logger = logging.getLogger(__name__)

# W3-06: how many ``(user_id, session_id)`` memories results the gate keeps for
# reuse. The card fixes this at 200 entries; the oldest is dropped first.
_GATE_CACHE_MAX = 200

# W3-07: the single line the memories block carries when the engine abstains.
_ABSTAIN_MEMORIES_LINE = (
    '<memories abstain="true">Nothing relevant to this message is stored in '
    "memory. Do not claim to remember anything about it.</memories>"
)


class RecallEngine:
    """One entry point over today's memory channels (PRD 6.1, M2).

    Construct with explicit ``memory_manager`` / ``latent_engine`` dependencies,
    or leave them ``None`` to resolve lazily on first use through the module
    singletons (``aura.engines.memory.manager.get_memory_manager`` and
    ``aura.engines.latent.engine.get_latent_engine``). The lazy lookups go
    through the module attributes at call time so tests can monkeypatch them.
    """

    def __init__(self, memory_manager: Any = None, latent_engine: Any = None):
        self._memory_manager = memory_manager
        self._latent_engine = latent_engine
        self._traces: "collections.OrderedDict[str, RecallTrace]" = (
            collections.OrderedDict()
        )
        # W3-06: last memories-channel result per ``(user_id, session_id)``, so
        # a gate-skipped turn can reuse it instead of retrieving again.
        self._gate_cache: "collections.OrderedDict[tuple[str, str | None], tuple]" = (
            collections.OrderedDict()
        )

    # ------------------------------------------------------------------
    # Lazy dependency resolution (looked up as module attributes at call time
    # so tests can monkeypatch ``aura.engines.memory.manager.get_memory_manager``
    # and ``aura.engines.latent.engine.get_latent_engine``).
    # ------------------------------------------------------------------

    async def _get_memory_manager(self) -> Any:
        if self._memory_manager is not None:
            return self._memory_manager
        # Looked up as a module attribute at call time so tests can monkeypatch
        # the module-level ``get_memory_manager`` function.
        from aura.engines.memory.manager import get_memory_manager

        self._memory_manager = get_memory_manager()
        return self._memory_manager

    def _get_latent_engine(self) -> Any:
        if self._latent_engine is not None:
            return self._latent_engine
        # Looked up as a module attribute at call time so tests can monkeypatch
        # the module-level ``get_latent_engine`` function.
        from aura.engines.latent.engine import get_latent_engine

        self._latent_engine = get_latent_engine()
        return self._latent_engine

    # ------------------------------------------------------------------
    # Recall — the one entry point
    # ------------------------------------------------------------------

    async def recall(self, request: RecallRequest) -> ContextPacket:
        """Build a :class:`ContextPacket` from today's channels.

        Each channel runs in its own ``try/except``. A failure records
        ``channel_errors[<channel>] = str(e)`` and the turn goes on with the
        other channels, mirroring the non-critical handlers today.
        """
        # Emit recall_started event for avatar state machine
        try:
            from aura.avatar import AvatarStateMachine
            from aura.main import avatar_state_machine
            if avatar_state_machine is not None:
                avatar_state_machine.recall_started()
        except Exception:
            pass  # Non-critical, don't break recall

        candidates: list[Candidate] = []
        channel_errors: dict[str, str] = {}
        # P2-40: memories dropped because their source episode is in the history.
        in_history: list[TraceItem] = []

        renderers: dict[BlockKind, Any] = {}

        # --- insights channel ----------------------------------------
        try:
            insights_candidates, insights_renderer = self._build_insights(request)
            candidates.extend(insights_candidates)
            if insights_renderer is not None:
                renderers["insights"] = insights_renderer
        except Exception as e:  # pragma: no cover — defensive, non-critical
            channel_errors["insights"] = str(e)
            logger.debug("Recall insights channel failed (non-critical): %s", e)

        # --- latent channel ------------------------------------------
        try:
            latent_candidates, latent_renderer = self._build_latent(request)
            candidates.extend(latent_candidates)
            if latent_renderer is not None:
                renderers["latent"] = latent_renderer
        except Exception as e:  # pragma: no cover — defensive, non-critical
            channel_errors["latent"] = str(e)
            logger.debug("Recall latent channel failed (non-critical): %s", e)

        # --- cold_start channel --------------------------------------
        try:
            cold_candidates, cold_renderer = await self._build_cold_start(request)
            candidates.extend(cold_candidates)
            if cold_renderer is not None:
                renderers["cold_start"] = cold_renderer
        except Exception as e:  # pragma: no cover — defensive, non-critical
            channel_errors["cold_start"] = str(e)
            logger.debug("Recall cold_start channel failed (non-critical): %s", e)

        # --- memories channel (W3-06: the gate may reuse the last result) ---
        gate: str | None = None
        memory_abstain = False
        if settings.recall_gate_enabled:
            gate = "ran" if needs_recall(request.user_input) else "skipped"
        if gate == "skipped":
            cached = self._take_cached_memories(request.user_id, request.session_id)
            if cached is not None:
                memory_candidates, memory_renderer, _cluster_data = cached[:3]
                cached_abstain = cached[3] if len(cached) > 3 else False
                # W3-07: a gate-skipped turn never abstains. A cached
                # abstention carries no memories, so it renders no block.
                if cached_abstain:
                    memory_candidates, memory_renderer = [], None
                candidates.extend(memory_candidates)
                if memory_renderer is not None:
                    renderers["memories"] = memory_renderer
        else:
            try:
                (
                    memory_candidates,
                    memory_renderer,
                    cluster_data,
                    memory_abstain,
                ) = await self._build_memories(request, channel_errors, in_history)
                candidates.extend(memory_candidates)
                if memory_renderer is not None:
                    renderers["memories"] = memory_renderer
                if gate == "ran":
                    self._store_cached_memories(
                        request.user_id,
                        request.session_id,
                        (
                            memory_candidates,
                            memory_renderer,
                            cluster_data,
                            memory_abstain,
                        ),
                    )
            except Exception as e:
                channel_errors["memories"] = str(e)
                logger.debug("Recall memories channel failed (non-critical): %s", e)

        # --- working_set channel (B5-04: optional, owner turns only) -------
        if request.working_set:
            ws_candidates = [
                Candidate(
                    block="working_set",
                    key=item_id,
                    dedup_keys=(),
                    payload=text,
                    rank=rank,
                    source="agenda.offer",
                )
                for rank, (item_id, text) in enumerate(request.working_set)
            ]
            candidates.extend(ws_candidates)

            def _ws_renderer(payloads: list[Any]) -> str:
                if not payloads:
                    return ""
                lines = "\n".join(f"- {p}" for p in payloads)
                return (
                    "<working_set>\nThings you were holding for the owner. Mention one "
                    "only if it fits the conversation; do not change the subject for it.\n"
                    f"{lines}\n</working_set>"
                )

            renderers["working_set"] = _ws_renderer

        # --- assemble ------------------------------------------------
        budget_tokens = request.token_budget or settings.recall_token_budget
        shares: dict[BlockKind, float] = {
            "insights": settings.recall_share_insights,
            "latent": settings.recall_share_latent,
            "cold_start": settings.recall_share_cold_start,
            "memories": settings.recall_share_memories,
            "working_set": settings.recall_share_working_set,
        }

        blocks, trace_items, tokens_before, tokens_after = assemble(
            candidates=candidates,
            renderers=renderers,
            budget_tokens=budget_tokens,
            shares=shares,
            dedup=settings.recall_dedup_enabled,
            budget=settings.recall_budget_enabled,
        )
        if in_history:
            trace_items = list(trace_items) + in_history

        stable_blocks: list[Block] = []
        dynamic_blocks: list[Block] = []
        for block in blocks:
            if block.kind == "cold_start":
                stable_blocks.append(block)
            else:
                dynamic_blocks.append(block)

        turn_id = uuid.uuid4().hex
        trace = RecallTrace(
            turn_id=turn_id,
            user_id=request.user_id,
            query=request.user_input,
            created_at=get_clock().now(),
            budget_tokens=budget_tokens,
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            items=trace_items,
            channel_errors=channel_errors,
            gate=gate,
        )
        self._store_trace(trace)

        # Emit recall_finished event for avatar state machine
        try:
            from aura.main import avatar_state_machine
            if avatar_state_machine is not None:
                # Check if we have strong memories (non-abstain with results)
                strong = not memory_abstain and (len(stable_blocks) > 0 or len(dynamic_blocks) > 0)
                avatar_state_machine.recall_finished(abstain=memory_abstain, strong=strong)
        except Exception:
            pass  # Non-critical, don't break recall

        return ContextPacket(
            stable_blocks=stable_blocks,
            dynamic_blocks=dynamic_blocks,
            abstain=memory_abstain,
            trace=trace,
        )

    # ------------------------------------------------------------------
    # Channel builders
    # ------------------------------------------------------------------

    def _build_insights(
        self, request: RecallRequest
    ) -> tuple[list[Candidate], Any]:
        """Insights channel: one candidate per insight in the learning context.

        The renderer is :func:`render_insights`, which does not re-cut the list
        (the caller passes it already cut to ``[:8]``). Returns ``([], None)``
        when the request has no learning context or it has no insights.
        """
        learning_context = request.learning_context
        if learning_context is None:
            return [], None
        insights = getattr(learning_context, "insights", None)
        if not insights:
            return [], None
        mastery_level = getattr(learning_context, "mastery_level", 0.0) or 0.0
        cut = list(insights)[:8]
        candidates: list[Candidate] = []
        for rank, insight in enumerate(cut):
            key = getattr(insight, "insight_id", None) or str(rank)
            content = getattr(insight, "content", "") or ""
            candidates.append(
                Candidate(
                    block="insights",
                    key=key,
                    dedup_keys=("text:" + normalise_text(content),),
                    payload=insight,
                    rank=rank,
                    source="learning.get_learning_context",
                )
            )

        def _renderer(payloads: list[Any]) -> str:
            return render_insights(payloads, mastery_level)

        return candidates, _renderer

    def _build_latent(self, request: RecallRequest) -> tuple[list[Candidate], Any]:
        """Latent channel: one candidate if the latent engine returns XML.

        ``include_latent=False`` skips the channel entirely (the latent engine
        is never called). Returns ``([], None)`` when the latent engine returns
        no XML.
        """
        if not request.include_latent:
            return [], None
        latent_engine = self._get_latent_engine()
        xml = latent_engine.get_intuition_context(request.user_id)
        if not xml:
            return [], None
        candidate = Candidate(
            block="latent",
            key="latent",
            dedup_keys=(),
            payload=xml,
            rank=0,
            source="latent.get_intuition_context",
        )

        def _renderer(payloads: list[Any]) -> str:
            if not payloads:
                return ""
            return payloads[0]

        return [candidate], _renderer

    async def _build_cold_start(
        self, request: RecallRequest
    ) -> tuple[list[Candidate], Any]:
        """Cold-start channel: core, recent and top-insight candidates.

        ``include_cold_start=False`` skips the channel entirely (the memory
        manager's ``get_cold_start_context`` is never awaited). The renderer
        rebuilds the cold-start XML via ``memory_manager._format_cold_start_xml``
        so the wrapper is still present when the lists are empty — today's
        "block present whenever the channel ran".
        """
        if not request.include_cold_start:
            return [], None
        memory_manager = await self._get_memory_manager()
        cold = await memory_manager.get_cold_start_context(request.user_id)

        core_memories = list(getattr(cold, "core_memories", []) or [])
        recent_memories = list(getattr(cold, "recent_memories", []) or [])
        top_insights = list(getattr(cold, "top_insights", []) or [])
        active_cultural_node = getattr(cold, "active_cultural_node", None)

        candidates: list[Candidate] = []
        rank = 0
        for m in core_memories:
            memory_id = getattr(m, "memory_id", None) or f"core:{rank}"
            content = getattr(m, "content", "") or ""
            candidates.append(
                Candidate(
                    block="cold_start",
                    key=memory_id,
                    dedup_keys=("mem:" + memory_id, "text:" + normalise_text(content)),
                    payload=("core", m),
                    rank=rank,
                    source="memory.get_cold_start_context",
                )
            )
            rank += 1
        for m in recent_memories:
            memory_id = getattr(m, "memory_id", None) or f"recent:{rank}"
            content = getattr(m, "content", "") or ""
            candidates.append(
                Candidate(
                    block="cold_start",
                    key=memory_id,
                    dedup_keys=("mem:" + memory_id, "text:" + normalise_text(content)),
                    payload=("recent", m),
                    rank=rank,
                    source="memory.get_cold_start_context",
                )
            )
            rank += 1
        for i, d in enumerate(top_insights):
            content = (d.get("content") if isinstance(d, dict) else "") or ""
            candidates.append(
                Candidate(
                    block="cold_start",
                    key=f"cold_insight:{i}",
                    dedup_keys=("text:" + normalise_text(content),),
                    payload=("insight", d),
                    rank=rank,
                    source="memory.get_cold_start_context",
                )
            )
            rank += 1

        def _renderer(payloads: list[Any]) -> str:
            core: list[Any] = []
            recent: list[Any] = []
            insights: list[Any] = []
            for tag, item in payloads:
                if tag == "core":
                    core.append(item)
                elif tag == "recent":
                    recent.append(item)
                elif tag == "insight":
                    insights.append(item)
            return memory_manager._format_cold_start_xml(
                core, recent, insights, active_cultural_node
            )

        return candidates, _renderer

    async def _build_memories(
        self,
        request: RecallRequest,
        channel_errors: dict[str, str] | None = None,
        in_history: list[TraceItem] | None = None,
    ) -> tuple[list[Candidate], Any, dict[str, dict], bool]:
        """Memories channel.

        With ``settings.recall_channels_enabled`` off (the default) this is
        today's path: retrieved memories via ``retrieve_for_l3_parts``, with the
        renderer calling ``memory_manager._format_memories_xml`` on the kept
        payloads (in the same order) using the cluster data gathered during
        retrieval. Returns ``([], None, {}, False)`` when no memories are found.

        With that flag on and ``settings.memory_v2_recall_enabled`` also on, the
        channels run over the memory v2 ``fact`` table instead (W3-17), filtered
        by the turn venue's visibilities and to current facts. Their hits are
        fused with RRF and abstention applies unchanged; the renderer writes one
        ``<fact age=... provenance=... confidence=...>`` line per fact.

        With only ``recall_channels_enabled`` on, the dense and lexical channels
        run over the ``memory`` table together, their hits are fused with RRF
        (PRD 6.3 steps 2-4), and the fused memories are rendered without thought
        clusters. With ``recall_abstain_enabled`` also on, no lexical hit and no
        dense hit at or above ``recall_abstain_min_similarity`` returns the
        abstention note instead (``([], renderer, {}, True)``).
        """
        memory_manager = await self._get_memory_manager()

        if settings.recall_channels_enabled and settings.memory_v2_recall_enabled:
            return await self._build_fact_memories(request, channel_errors, in_history)

        if settings.recall_channels_enabled:
            queries = build_queries(request.user_input, request.recent_turns)
            embedding = await memory_manager.embeddings.embed(queries.dense_text)

            dense_result, lexical_result = await asyncio.gather(
                dense_channel(
                    memory_manager.db,
                    embedding,
                    request.user_id,
                    request.namespace,
                ),
                lexical_channel(
                    memory_manager.db,
                    queries.lexical_text,
                    request.user_id,
                    request.namespace,
                ),
                return_exceptions=True,
            )

            channels: dict[str, list[Any]] = {}
            for name, result in (("dense", dense_result), ("lexical", lexical_result)):
                if isinstance(result, Exception):
                    if channel_errors is not None:
                        channel_errors[f"memories.{name}"] = str(result)
                    logger.debug(
                        "Recall memories %s channel failed (non-critical): %s",
                        name,
                        result,
                    )
                    channels[name] = []
                else:
                    channels[name] = result

            abstain = False
            if settings.recall_abstain_enabled:
                lexical_hits = channels["lexical"]
                dense_hits = channels["dense"]
                best_dense = max(
                    (hit.score for hit in dense_hits), default=None
                )
                abstain = not lexical_hits and (
                    best_dense is None
                    or best_dense < settings.recall_abstain_min_similarity
                )
                if abstain:

                    def _abstain_renderer(payloads: list[Any]) -> str:
                        return _ABSTAIN_MEMORIES_LINE

                    return [], _abstain_renderer, {}, True

            fused = rrf(channels)[: request.limit]
            if not fused:
                return [], None, {}, False

            rows = await memory_manager.db.query(
                "SELECT * FROM memory WHERE id IN $ids",
                {
                    "ids": [
                        # ``str(RecordID)`` wraps ids that start with a digit
                        # in ``⟨...⟩`` for SurrealQL quoting; strip that display
                        # quoting before rebuilding the typed record id.
                        to_record_id(
                            hit.memory_id.replace("⟨", "").replace("⟩", "")
                        )
                        for hit in fused
                    ]
                },
            )
            rows_by_id = {str(row["id"]): row for row in (rows or [])}

            candidates: list[Candidate] = []
            for rank, hit in enumerate(fused):
                row = rows_by_id.get(hit.memory_id)
                if row is None:
                    continue
                memory = Memory.model_validate(row)
                memory_id = getattr(memory, "memory_id", None) or hit.memory_id
                content = getattr(memory, "content", "") or ""
                candidates.append(
                    Candidate(
                        block="memories",
                        key=memory_id,
                        dedup_keys=(
                            "mem:" + memory_id,
                            "text:" + normalise_text(content),
                        ),
                        payload=memory,
                        rank=rank,
                        source="recall.channels",
                        channel_ranks=dict(hit.channel_ranks),
                        fused_score=hit.score,
                    )
                )
            if not candidates:
                return [], None, {}, False

            def _renderer(payloads: list[Any]) -> str:
                if not payloads:
                    return ""
                return memory_manager._format_memories_xml(payloads, {})

            return candidates, _renderer, {}, False

        emotional_state = request.emotional_state
        current_emotions: dict[str, float] | None = None
        if emotional_state is not None:
            vector = getattr(emotional_state, "vector", None)
            if vector is not None:
                try:
                    current_emotions = vector.model_dump()
                except Exception:
                    current_emotions = None
        memories, cluster_data = await memory_manager.retrieve_for_l3_parts(
            query=request.user_input,
            current_emotions=current_emotions,
            user_id=request.user_id,
            limit=request.limit,
            namespace=request.namespace,
            depth=request.depth,
        )
        if not memories:
            return [], None, {}, False

        candidates: list[Candidate] = []
        for rank, m in enumerate(memories):
            memory_id = getattr(m, "memory_id", None) or f"memory:{rank}"
            content = getattr(m, "content", "") or ""
            candidates.append(
                Candidate(
                    block="memories",
                    key=memory_id,
                    dedup_keys=("mem:" + memory_id, "text:" + normalise_text(content)),
                    payload=m,
                    rank=rank,
                    source="memory.retrieve_for_l3",
                )
            )

        def _renderer(payloads: list[Any]) -> str:
            if not payloads:
                return ""
            return memory_manager._format_memories_xml(payloads, cluster_data)

        return candidates, _renderer, cluster_data, False

    async def _build_fact_memories(
        self,
        request: RecallRequest,
        channel_errors: dict[str, str] | None = None,
        in_history: list[TraceItem] | None = None,
    ) -> tuple[list[Candidate], Any, dict[str, dict], bool]:
        """Memories block over memory v2 facts (W3-17).

        The dense and lexical fact channels are filtered by the visibilities
        that may be recalled in ``request.venue`` and to facts with no
        ``valid_to``. Their hits are fused with RRF and abstention applies
        exactly as on the memory-table path. The renderer writes one
        ``<fact>`` line per kept fact with its age in whole days, provenance
        and two-decimal confidence.

        When ``recall_entity_channel_enabled`` is on, the entity channel also
        runs in the same gather, finding facts about entities mentioned in the
        last two turns, and its hits are fused as channel "entity".

        When ``recall_temporal_channel_enabled`` is on and a time expression is
        parsed from the input, the temporal channel runs and its hits are fused
        as channel "temporal".

        When ``recall_graph_channel_enabled`` is on, the graph channel runs after
        the channels above, seeded by their hits, and is fused as channel "graph".

        With ``request.history_user_texts`` (P2-40), a fact derived from an
        episode whose user text is one of those messages is dropped before
        assembly and recorded in ``in_history`` with fate ``in_history``.
        """
        memory_manager = await self._get_memory_manager()
        queries = build_queries(request.user_input, request.recent_turns)
        embedding = await memory_manager.embeddings.embed(queries.dense_text)

        gather_args = [
            fact_dense_channel(
                memory_manager.db,
                embedding,
                request.venue,
            ),
            fact_lexical_channel(
                memory_manager.db,
                queries.lexical_text,
                request.venue,
            ),
        ]
        if settings.recall_entity_channel_enabled:
            gather_args.append(
                fact_entity_channel(
                    memory_manager.db,
                    queries.entity_aliases,
                    request.venue,
                )
            )
        # Temporal channel: runs when enabled and a time range was parsed
        if settings.recall_temporal_channel_enabled and queries.time_range:
            gather_args.append(
                fact_temporal_channel(
                    memory_manager.db,
                    queries.time_range,
                    request.venue,
                )
            )

        results = await asyncio.gather(*gather_args, return_exceptions=True)

        channels: dict[str, list[Any]] = {}
        channel_names = ["dense", "lexical"]
        if settings.recall_entity_channel_enabled:
            channel_names.append("entity")
        if settings.recall_temporal_channel_enabled and queries.time_range:
            channel_names.append("temporal")
        for name, result in zip(channel_names, results):
            if isinstance(result, Exception):
                if channel_errors is not None:
                    channel_errors[f"memories.{name}"] = str(result)
                logger.debug(
                    "Recall fact %s channel failed (non-critical): %s",
                    name,
                    result,
                )
                channels[name] = []
            else:
                channels[name] = result

        # Graph channel: PPR from the hits of the channels above.
        if settings.recall_graph_channel_enabled:
            seeds: dict[str, float] = {}
            for name in ("dense", "lexical", "entity"):
                for hit in channels.get(name, []):
                    seeds[hit.memory_id] = seeds.get(hit.memory_id, 0.0) + 1.0 / (
                        hit.rank + 1
                    )
            try:
                channels["graph"] = await fact_graph_channel(
                    memory_manager.db, seeds, request.venue
                )
            except Exception as exc:
                if channel_errors is not None:
                    channel_errors["memories.graph"] = str(exc)
                logger.debug("Recall fact graph channel failed (non-critical): %s", exc)
                channels["graph"] = []

        if settings.recall_abstain_enabled:
            lexical_hits = channels["lexical"]
            dense_hits = channels["dense"]
            best_dense = max((hit.score for hit in dense_hits), default=None)
            # An entity named in the input or a time expression is evidence of
            # its own; the graph channel only spreads from the other hits, so
            # it does not count.
            matched = bool(channels.get("entity") or channels.get("temporal"))
            abstain = not matched and not lexical_hits and (
                best_dense is None
                or best_dense < settings.recall_abstain_min_similarity
            )
            if abstain:

                def _abstain_renderer(payloads: list[Any]) -> str:
                    return _ABSTAIN_MEMORIES_LINE

                return [], _abstain_renderer, {}, True

        rerank_on = settings.recall_rerank_enabled
        fused = rrf(channels)
        if not rerank_on:
            fused = fused[: request.limit]
        if not fused:
            return [], None, {}, False

        # W4-04: the rerank also reads the signature of the episode a fact is
        # derived from, in the same query.
        select = (
            "SELECT *, ->derived_from->episode.emotional_signature "
            "AS episode_signatures FROM fact WHERE id IN $ids"
            if rerank_on
            else "SELECT * FROM fact WHERE id IN $ids"
        )
        rows = await memory_manager.db.query(
            select,
            {
                "ids": [
                    to_record_id(
                        hit.memory_id.replace("⟨", "").replace("⟩", "")
                    )
                    for hit in fused
                ]
            },
        )
        rows_by_id = {str(row["id"]): row for row in (rows or [])}

        if request.history_user_texts:
            fused = await self._drop_in_history(
                memory_manager.db, request.history_user_texts, fused, rows_by_id, in_history
            )
            if not fused:
                return [], None, {}, False

        if rerank_on:
            state = request.emotional_state
            hits_by_id = {hit.memory_id: hit for hit in fused}
            ranked = rerank(
                [
                    RerankCandidate(
                        id=hit.memory_id,
                        score=hit.score,
                        provenance=rows_by_id[hit.memory_id]["provenance"],
                        confidence=float(rows_by_id[hit.memory_id]["confidence"]),
                        salience=float(rows_by_id[hit.memory_id].get("salience") or 0.0),
                        recorded_at=rows_by_id[hit.memory_id]["recorded_at"],
                        valid_to=rows_by_id[hit.memory_id].get("valid_to"),
                        embedding=rows_by_id[hit.memory_id].get("embedding"),
                        signature=next(
                            (
                                sig
                                for sig in rows_by_id[hit.memory_id].get(
                                    "episode_signatures"
                                )
                                or []
                                if sig
                            ),
                            None,
                        ),
                        unused_streak=int(
                            rows_by_id[hit.memory_id].get("unused_streak") or 0
                        ),
                    )
                    for hit in fused
                    if hit.memory_id in rows_by_id
                ],
                now=get_clock().now(),
                mode=request.mode,
                has_time_range=bool(queries.time_range),
                deviation=getattr(state, "deviation", None),
                baseline=getattr(state, "baseline", None),
                limit=request.limit,
            )
            fused = [hits_by_id[c.id] for c in ranked]

        candidates: list[Candidate] = []
        for rank, hit in enumerate(fused):
            row = rows_by_id.get(hit.memory_id)
            if row is None:
                continue
            content = row.get("content", "") or ""
            fact_id = str(row["id"])
            candidates.append(
                Candidate(
                    block="memories",
                    key=fact_id,
                    dedup_keys=(
                        "fact:" + fact_id,
                        "text:" + normalise_text(content),
                    ),
                    payload=row,
                    rank=rank,
                    source="recall.facts",
                    channel_ranks=dict(hit.channel_ranks),
                    fused_score=hit.score,
                )
            )
        if not candidates:
            return [], None, {}, False

        if settings.recall_themes_enabled:
            candidates = await self._theme_candidates(
                memory_manager.db, request.venue, embedding, candidates
            ) + candidates

        def _renderer(payloads: list[Any]) -> str:
            if not payloads:
                return ""
            now = get_clock().now()
            lines = ["<memories>"]
            for fact in payloads:
                if str(fact["id"]).startswith("theme:"):
                    days = max(0, (now - (fact["updated_at"] or fact["recorded_at"])).days)
                    lines.append(
                        f'  <theme updated="{days} days ago">{fact["content"]}</theme>'
                    )
                    continue
                age_days = max(0, (now - fact["recorded_at"]).days)
                lines.append(
                    f'  <fact age="{age_days}d" '
                    f'provenance="{fact["provenance"]}" '
                    f'confidence="{float(fact["confidence"]):.2f}">'
                    f'{fact["content"]}</fact>'
                )
            lines.append("</memories>")
            return "\n".join(lines)

        return candidates, _renderer, {}, False

    @staticmethod
    async def _drop_in_history(
        db: Any,
        history_texts: list[str],
        fused: list[Any],
        rows_by_id: dict[str, Any],
        in_history: list[TraceItem] | None,
    ) -> list[Any]:
        """Hits whose fact is not derived from an episode already in the history (P2-40)."""
        texts = {normalise_text(t) for t in history_texts if t}
        ids = [to_record_id(k.replace("⟨", "").replace("⟩", "")) for k in rows_by_id]
        rows = await db.query(
            "SELECT id, ->derived_from->episode.user_text AS episode_texts FROM fact WHERE id IN $ids",
            {"ids": ids},
        )
        sources = {
            str(r["id"]): [normalise_text(t) for t in (r.get("episode_texts") or []) if isinstance(t, str)]
            for r in (rows or []) if isinstance(r, dict)
        }
        kept: list[Any] = []
        for rank, hit in enumerate(fused):
            if any(t in texts for t in sources.get(hit.memory_id, [])):
                if in_history is not None:
                    content = (rows_by_id.get(hit.memory_id) or {}).get("content", "") or ""
                    in_history.append(TraceItem(
                        block="memories", key=hit.memory_id, source="recall.facts", rank=rank,
                        tokens=estimate_tokens(content), fate="in_history",
                        channel_ranks=dict(hit.channel_ranks), fused_score=hit.score,
                    ))
                continue
            kept.append(hit)
        return kept

    async def _theme_candidates(
        self,
        db: Any,
        venue: str,
        embedding: list[float] | None,
        facts: list[Candidate],
    ) -> list[Candidate]:
        """Up to ``recall_theme_k`` themes visible in ``venue`` that qualify (W4-11).

        One query: a theme qualifies when its embedding is at least
        ``recall_theme_min_similarity`` close to the query embedding, or at
        least ``recall_theme_min_members`` of the fused ``facts`` are
        ``member_of`` it. Themes are few and have no vector index, so cosine is
        computed in the query. They rank before every fact.
        """
        rows = await db.query(
            "SELECT id, content, recorded_at, updated_at, "
            "IF embedding != NONE AND $vec != NONE "
            "THEN vector::similarity::cosine(embedding, $vec) ELSE 0 END AS similarity, "
            "array::len(array::intersect(<-member_of.in, $facts)) AS members "
            "FROM theme WHERE visibility IN $visible",
            {
                "vec": embedding or None,
                # ``str(RecordID)`` wraps ids that start with a digit in
                # ``⟨...⟩``; strip it or the id never matches a member edge.
                "facts": [
                    to_record_id(c.key.replace("⟨", "").replace("⟩", ""))
                    for c in facts
                ],
                "visible": visible_in_venue(venue),
            },
        )
        qualified = sorted(
            (
                r for r in rows or []
                if r["similarity"] >= settings.recall_theme_min_similarity
                or r["members"] >= settings.recall_theme_min_members
            ),
            key=lambda r: (-r["members"], -r["similarity"], str(r["id"])),
        )[: int(settings.recall_theme_k)]
        return [
            Candidate(
                block="memories",
                key=str(row["id"]),
                dedup_keys=(
                    "theme:" + str(row["id"]),
                    "text:" + normalise_text(row["content"]),
                ),
                payload=row,
                rank=rank - len(qualified),
                source="recall.themes",
            )
            for rank, row in enumerate(qualified)
        ]

    # ------------------------------------------------------------------
    # Gate cache (W3-06)
    # ------------------------------------------------------------------

    def _take_cached_memories(
        self, user_id: str, session_id: str | None
    ) -> tuple | None:
        """Return the last memories-channel result for the pair, if kept.

        A hit is moved to the end so that the cap drops the least recently
        used entry first.
        """
        key = (user_id, session_id)
        cached = self._gate_cache.get(key)
        if cached is None:
            return None
        self._gate_cache.move_to_end(key)
        return cached

    def _store_cached_memories(
        self, user_id: str, session_id: str | None, result: tuple
    ) -> None:
        """Keep a memories-channel result, dropping oldest entries past 200."""
        key = (user_id, session_id)
        self._gate_cache[key] = result
        self._gate_cache.move_to_end(key)
        while len(self._gate_cache) > _GATE_CACHE_MAX:
            self._gate_cache.popitem(last=False)

    # ------------------------------------------------------------------
    # Trace storage
    # ------------------------------------------------------------------

    def _store_trace(self, trace: RecallTrace) -> None:
        """Store a trace, evicting the oldest past ``recall_trace_keep``."""
        keep = settings.recall_trace_keep
        self._traces[trace.turn_id] = trace
        self._traces.move_to_end(trace.turn_id)
        while len(self._traces) > keep:
            self._traces.popitem(last=False)

    def get_trace(self, turn_id: str) -> RecallTrace | None:
        """Return the stored trace for ``turn_id``, or ``None`` if it was
        evicted or never stored."""
        return self._traces.get(turn_id)

    # ------------------------------------------------------------------
    # Recall tools (W2-22): delegate to MemoryManager for L2 internal tools
    # ------------------------------------------------------------------

    async def timeline(
        self,
        experience_id: str = "",
        steps: int = 3,
        direction: str = "forward",
        *,
        venue: str = "app",
        entity: str | None = None,
        time_range: tuple[Any, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Ordered episodes and facts the venue may read (PRD 6.4).

        With ``memory_v2_recall_enabled`` on, returns ``{"kind", "id", "at",
        "text"}`` entries, oldest first, for the ``entity`` (matched by alias)
        and/or the ``time_range``. With it off, delegates unchanged to
        ``MemoryManager.traverse_timeline`` (the ``traverse_timeline`` tool).
        """
        memory_manager = await self._get_memory_manager()
        if not settings.memory_v2_recall_enabled:
            return await memory_manager.traverse_timeline(
                experience_id=experience_id,
                steps=steps,
                direction=direction,
            )

        db = memory_manager.db
        params: dict[str, Any] = {
            "visible": visible_in_venue(venue),
            "k": int(settings.recall_temporal_k),
        }
        where: list[str] = []
        if entity is not None:
            entity_ids = await self._entity_ids(db, entity)
            if not entity_ids:
                return []
            params["eids"] = entity_ids
        if time_range is not None:
            params["start"], params["end"] = time_range
            where.append("recorded_at >= $start AND recorded_at <= $end")
        fact_where = ["visibility IN $visible", "archived != true", *where]
        episode_where = ["archived != true", *where]
        if entity is not None:
            fact_where.append("id IN (SELECT VALUE in FROM about WHERE out IN $eids)")
            episode_where.append(
                "id IN (SELECT VALUE in FROM mentions WHERE out IN $eids)"
            )
        facts = await db.query(
            "SELECT id, content, recorded_at FROM fact WHERE "
            + " AND ".join(fact_where)
            + " ORDER BY recorded_at DESC LIMIT $k",
            params,
        )
        episodes = await db.query(
            "SELECT id, user_text, venue, recorded_at FROM episode"
            + (" WHERE " + " AND ".join(episode_where) if episode_where else "")
            + " ORDER BY recorded_at DESC LIMIT $ek",
            # Episodes carry a venue, not a visibility, so they are filtered
            # below; over-fetch so other venues' episodes do not use up k.
            {**params, "ek": params["k"] * 5},
        )
        visible = set(params["visible"])
        readable_episodes = [
            r for r in episodes or [] if _episode_visibility(r["venue"]) in visible
        ][: params["k"]]
        # The newest k of each kind, shown oldest first.
        entries = [
            {"kind": "fact", "id": str(r["id"]), "at": r["recorded_at"],
             "text": r["content"]}
            for r in facts or []
        ] + [
            {"kind": "episode", "id": str(r["id"]), "at": r["recorded_at"],
             "text": r["user_text"]}
            for r in readable_episodes
        ]
        return sorted(entries, key=lambda e: e["at"])

    async def evidence(
        self,
        insight_id: str,
        *,
        venue: str = "app",
    ) -> list[dict[str, Any]]:
        """The episodes a fact was ``derived_from`` (PRD 6.4).

        With ``memory_v2_recall_enabled`` on, ``insight_id`` is a fact id; a
        fact the venue may not read has no evidence, and an episode is returned
        only when the visibility its facts get is readable in the venue. With
        it off, delegates unchanged to ``MemoryManager.fetch_supporting_evidence``.
        """
        memory_manager = await self._get_memory_manager()
        if not settings.memory_v2_recall_enabled:
            return await memory_manager.fetch_supporting_evidence(
                insight_id=insight_id
            )

        visible = visible_in_venue(venue)
        rows = await memory_manager.db.query(
            "SELECT id, user_text, venue, recorded_at FROM episode WHERE id IN "
            "(SELECT VALUE out FROM derived_from WHERE in IN "
            "(SELECT VALUE id FROM fact WHERE id = $fact AND visibility IN $visible)) "
            "ORDER BY recorded_at",
            {"fact": _rid(insight_id), "visible": visible},
        )
        return [
            row for row in rows or []
            if _episode_visibility(row["venue"]) in visible
        ]

    # ------------------------------------------------------------------
    # Recall tools over memory v2 (W4-05)
    # ------------------------------------------------------------------

    @staticmethod
    async def _entity_ids(db: Any, name: str) -> list[Any]:
        """Ids of the entities whose aliases contain the lowercased ``name``."""
        alias = " ".join(name.split()).lower()
        rows = await db.query(
            "SELECT VALUE id FROM entity WHERE aliases CONTAINS $alias",
            {"alias": alias},
        )
        return list(rows or [])

    async def recall_facts(
        self,
        query: str,
        venue: str,
        filters: dict[str, Any] | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Ranked fact rows for ``query`` through the fact path of recall.

        ``filters`` may name a ``kind`` and/or a ``provenance`` to keep.
        """
        request = RecallRequest(
            user_id="owner", user_input=query, limit=limit, venue=venue
        )
        candidates, _, _, _ = await self._build_fact_memories(request)
        rows = [c.payload for c in candidates if c.source == "recall.facts"]
        for key in ("kind", "provenance"):
            if (filters or {}).get(key):
                rows = [r for r in rows if r.get(key) == filters[key]]
        return rows

    async def what_changed(
        self, entity: str, venue: str
    ) -> list[list[dict[str, Any]]]:
        """``supersedes`` chains among readable facts about ``entity``, oldest first."""
        db = (await self._get_memory_manager()).db
        entity_ids = await self._entity_ids(db, entity)
        if not entity_ids:
            return []
        facts = await db.query(
            "SELECT id, content, recorded_at, archived FROM fact "
            "WHERE visibility IN $visible AND id IN (SELECT VALUE in FROM about WHERE out IN $eids)",
            {"visible": visible_in_venue(venue), "eids": entity_ids},
        )
        by_id = {str(f["id"]): f for f in facts or []}
        edges = await db.query(
            "SELECT in, out FROM supersedes WHERE in IN $ids AND out IN $ids",
            {"ids": [f["id"] for f in by_id.values()]},
        )
        older = {str(e["in"]): str(e["out"]) for e in edges or []}
        superseded = set(older.values())
        chains = []
        for head in (i for i in older if i not in superseded):
            chain = [head]
            while chain[-1] in older:
                chain.append(older[chain[-1]])
            chains.append([by_id[i] for i in reversed(chain)])
        return sorted(chains, key=lambda c: c[0]["recorded_at"])

    async def set_pinned(self, fact_id: str, venue: str, pinned: bool) -> bool:
        """Pin or unpin a fact the venue may read; False when there is none."""
        db = (await self._get_memory_manager()).db
        rows = await db.query(
            "UPDATE fact SET pinned = $pinned WHERE id = $fact "
            "AND visibility IN $visible RETURN id",
            {
                "pinned": pinned,
                "fact": _rid(fact_id),
                "visible": visible_in_venue(venue),
            },
        )
        return bool(rows)


# =============================================================================
# SINGLETON
# =============================================================================

_recall_engine: RecallEngine | None = None


def get_recall_engine() -> RecallEngine:
    """Get the global :class:`RecallEngine` singleton.

    Matches the pattern of :func:`aura.engines.memory.manager.get_memory_manager`.
    """
    global _recall_engine
    if _recall_engine is None:
        _recall_engine = RecallEngine()
    return _recall_engine
