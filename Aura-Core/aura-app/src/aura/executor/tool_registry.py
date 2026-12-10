"""Tool registry: one record per capability (agency PRD 5.1, card W2-28).

Every tool Aura can call is one ``ToolRecord`` with its schema, transport,
risk, health and rolling stats. Builtins are loaded from ``aura.tools.*``
modules, MCP and learned local tools come from ``skill`` rows. Schemas are
sanitised so no approval field can travel to a model or a tool call
(section 10 rule 3).
"""

import importlib
import logging
import math
import re
import statistics
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal, Optional

from aura.clock import get_clock
from aura.config import settings
from aura.llm.embeddings import get_embeddings_client

logger = logging.getLogger(__name__)

Transport = Literal["builtin", "mcp", "opencode", "http"]
Risk = Literal["read", "write", "execute", "send"]


@dataclass
class ToolHealth:
    status: Literal["online", "offline", "unknown"] = "unknown"
    last_check: datetime | None = None
    error: str | None = None


@dataclass
class ToolStats:
    calls: int = 0
    successes: int = 0
    latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=50))

    @property
    def median_latency_ms(self) -> float | None:
        """Median of the recorded latencies, None when empty."""
        if not self.latencies_ms:
            return None
        return statistics.median(self.latencies_ms)

    @property
    def success_rate(self) -> float | None:
        """Successes / calls, None when no call was recorded."""
        if self.calls == 0:
            return None
        return self.successes / self.calls


@dataclass
class ToolRecord:
    name: str
    description: str
    input_schema: dict
    transport: Transport
    risk: Risk
    health: ToolHealth = field(default_factory=ToolHealth)
    stats: ToolStats = field(default_factory=ToolStats)
    source: str = ""  # module name, or the skill record id
    description_embedding: list[float] | None = None
    # P2-19: the stub text (``name: one_line``). Builtins take it from BUILTIN_ONE_LINE;
    # other records derive it from the description when not given.
    one_line: str = ""
    # P2-19: always offered at full presence (also settings.tool_always_full).
    always_full: bool = False
    # P2-19: optional check run in code before presence is decided:
    # precondition(ctx) -> (ok, note). A failed one caps the tool at stub.
    precondition: Callable[[Any], tuple[bool, str]] | None = None
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.one_line:
            self.one_line = derive_one_line(self.description)
        validate_one_line(self.name, self.one_line)
        if not self.tags:
            self.tags = [t for t in (self.risk, self.transport) if t]


# P2-25: name -> (cache key, full tokens, stub tokens)
_OFFER_TOKENS: dict[str, tuple[tuple, int, int]] = {}


def offer_tokens(record: Any) -> tuple[int, int]:
    """Estimated prompt tokens of a tool offered full and as a stub (P2-25).

    Full: the JSON of ``{name, description, parameters}`` (the native tool
    definition); stub: its ``name: one_line`` line. ``estimate_tokens`` is the
    estimate the turn trace and the prompt budgets use. Cached per record
    content, so a turn pays the JSON encoding once per tool.
    """
    import json

    from aura.engines.recall.assembly import estimate_tokens

    schema = getattr(record, "input_schema", None) or {}
    key = (record.description, record.one_line, id(schema), len(schema))
    hit = _OFFER_TOKENS.get(record.name)
    if hit is not None and hit[0] == key:
        return hit[1], hit[2]
    try:
        text = json.dumps(
            {"name": record.name, "description": record.description, "parameters": schema},
            ensure_ascii=False, sort_keys=True, default=str,
        )
    except (TypeError, ValueError):
        text = f"{record.name} {record.description} {schema!r}"
    full = estimate_tokens(text)
    stub = estimate_tokens(f"{record.name}: {record.one_line}")
    _OFFER_TOKENS[record.name] = (key, full, stub)
    return full, stub


def derive_one_line(description: str) -> str:
    """First sentence of ``description`` on one line, cut to the one-line limit."""
    limit = settings.tool_one_line_max_chars
    text = " ".join((description or "").split())
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0] if text else ""
    if len(first) > limit:
        first = first[: limit - 3].rstrip() + "..."
    return first


def validate_one_line(name: str, one_line: str) -> None:
    """A one-liner is a single line of at most ``tool_one_line_max_chars`` characters."""
    if "\n" in one_line or len(one_line) > settings.tool_one_line_max_chars:
        raise ValueError(
            f"one_line of tool {name!r} must be one line of at most "
            f"{settings.tool_one_line_max_chars} characters"
        )


# Risk of the builtin tools, by name (card step 3).
BUILTIN_RISK: dict[str, Risk] = {
    "read_file": "read",
    "list_directory": "read",
    "directory_tree": "read",
    "search_files": "read",
    "get_file_info": "read",
    "workspace_info": "read",
    "web_search": "read",
    "generate_chart": "read",
    "recall": "read",
    "timeline": "read",
    "evidence": "read",
    "what_changed": "read",
    "pin": "write",
    "unpin": "write",
    "write_file": "write",
    "edit_file": "write",
    "create_directory": "write",
    "delete_file": "write",
    "terminal": "execute",
    "execute_code": "execute",
    "delegate_work": "execute",
    "plan_task": "write",
    "request_pursuit": "read",
    "refine_goal": "read",
    "consult": "read",
    "council": "read",
    "record_seed_ideas": "read",
    "diverge": "read",
    "record_final_ideas": "read",
    "find_capability": "read",
    "load_skill": "read",
    "learn": "write",  # P2-34
    "library_lookup": "read",  # P2-34
    "repo_map": "write",  # P2-36: writes library cards, makes Swift calls
}

# P2-19: the one-line summary of every builtin tool (the stub text). Required for
# every builtin, at most settings.tool_one_line_max_chars characters (tested).
BUILTIN_ONE_LINE: dict[str, str] = {
    "read_file": "read the full contents of a text file",
    "list_directory": "list the files and folders in a directory, with types and sizes",
    "directory_tree": "show a directory as a tree of folders and files",
    "search_files": "find files by glob pattern, e.g. '**/*.md'",
    "get_file_info": "show size, modified time and type of a file or directory",
    "workspace_info": "show Aura's workspace directory, where code projects live",
    "web_search": "search the live internet for current news, facts and documentation",
    "generate_chart": "draw a Chart.js chart (bar, line, pie, ...) in the chat",
    "recall": "search memory for facts, with provenance and confidence",
    "timeline": "list remembered conversations and facts in time order",
    "evidence": "show the conversations a fact was learned from",
    "what_changed": "show how facts about an entity changed over time",
    "pin": "pin a fact so it is not forgotten",
    "unpin": "unpin a fact",
    "write_file": "write a file, creating or overwriting it",
    "edit_file": "edit a file by replacing a specific string",
    "create_directory": "create a directory, with any missing parents",
    "delete_file": "delete a file or an empty directory",
    "terminal": "run a shell command; changing commands need approval",
    "execute_code": "run Python, Node.js or shell code in a sandbox and get its output",
    "delegate_work": "hand a coding task to an OpenCode agent in the background",
    "plan_task": "plan a larger multi-step job as a task graph (research, think, code)",
    "request_pursuit": "ask the owner for permission to work on one of your goals on your own",
    "refine_goal": "fill checklist fields of a goal (outcome, done criteria, owner, horizon)",
    "consult": "ask a helper model (swift or sage) a question and get its answer as data",
    "council": "ask three models from different families the same question in parallel",
    "record_seed_ideas": "Diverge step 1: record your own obvious ideas before asking helpers",
    "diverge": "Diverge step 2: get lens-based ideas from several helper models",
    "record_final_ideas": "Diverge step 3: record the final ideas and the ideas they came from",
    "find_capability": "find a tool or skill for a need that no offered tool covers",
    "load_skill": "load a skill's full instructions by name for the rest of this turn",
    "learn": "learn a topic, link or text into the library as concept cards",
    "library_lookup": "search the library of learned concept cards by keyword or tag",
    "repo_map": "map a registered code workspace into library cards, one per module",
}

BUILTIN_MODULES = ("chartjs", "code_executor", "consult", "council", "delegate", "diverge", "filesystem", "find_capability", "learn", "library_lookup", "load_skill", "plan_task", "recall_tools", "record_final_ideas", "record_seed_ideas", "refine_goal", "repo_map", "request_pursuit", "terminal", "web_search")


def _deep_copy(value: Any) -> Any:
    """Copy dicts and lists recursively; scalars are immutable."""
    if isinstance(value, dict):
        return {k: _deep_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_copy(v) for v in value]
    return value


def _is_banned_key(key: Any) -> bool:
    """Approval fields never travel in a schema: `force_execute` and `_`-prefixed names."""
    return isinstance(key, str) and (key == "force_execute" or key.startswith("_"))


def _sanitize_object(node: dict) -> dict:
    """Clean one schema node (already deep-copied)."""
    cleaned = dict(node)

    properties = cleaned.get("properties")
    if isinstance(properties, dict):
        new_properties: dict = {}
        for prop_name, prop_schema in properties.items():
            if _is_banned_key(prop_name):
                continue
            if isinstance(prop_schema, dict) and prop_schema.get("type") == "object":
                prop_schema = _sanitize_object(prop_schema)
            new_properties[prop_name] = prop_schema
        cleaned["properties"] = new_properties

    required = cleaned.get("required")
    if isinstance(required, list):
        cleaned["required"] = [r for r in required if not _is_banned_key(r)]

    return cleaned


def sanitize_schema(schema: dict) -> dict:
    """Return a deep copy of ``schema`` without approval fields.

    Under ``properties``, the key ``force_execute`` and every key starting
    with ``_`` are removed, and the same names are removed from ``required``.
    Recurses into nested ``properties`` of object-typed properties.
    A non-dict input returns an empty object schema.
    """
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    return _sanitize_object(_deep_copy(schema))


def _schema_from_definition(definition: dict) -> dict:
    """The input schema of a tool definition, whatever key it is stored under.

    Builtin modules use ``parameters`` (terminal, web_search) or
    ``inputSchema`` (chartjs, code_executor, filesystem); skill rows store
    the same mix. The card's skill-row rule (step 5) is applied to builtins
    too, so the real schema is kept instead of an empty one.
    """
    for key in ("parameters", "inputSchema", "input_schema"):
        candidate = definition.get(key)
        if isinstance(candidate, dict):
            return candidate
    return {}


def load_builtin_tools() -> list[ToolRecord]:
    """Load one ToolRecord per builtin tool from the aura.tools modules."""
    records: list[ToolRecord] = []
    for module_name in BUILTIN_MODULES:
        try:
            module = importlib.import_module(f"aura.tools.{module_name}")
        except Exception as e:
            logger.warning(f"Tool registry: failed to import aura.tools.{module_name}: {e}")
            continue

        definitions: list[dict] = []
        tools_dict = getattr(module, "TOOLS", None)
        if isinstance(tools_dict, dict):
            for tool_spec in tools_dict.values():
                if isinstance(tool_spec, dict) and isinstance(tool_spec.get("definition"), dict):
                    definitions.append(tool_spec["definition"])
        else:
            tool_definition = getattr(module, "TOOL_DEFINITION", None)
            if isinstance(tool_definition, dict):
                definitions.append(tool_definition)

        # P2-19: optional preconditions, by tool name: PRECONDITIONS = {name: callable}.
        preconditions = getattr(module, "PRECONDITIONS", None)
        if not isinstance(preconditions, dict):
            preconditions = {}

        for definition in definitions:
            name = definition.get("name")
            if not name:
                continue
            records.append(
                ToolRecord(
                    name=name,
                    description=definition.get("description", ""),
                    input_schema=sanitize_schema(_schema_from_definition(definition)),
                    transport="builtin",
                    risk=BUILTIN_RISK.get(name, "execute"),
                    source=module_name,
                    health=ToolHealth(status="online"),
                    one_line=BUILTIN_ONE_LINE.get(name, ""),
                    always_full=name in settings.tool_always_full,
                    precondition=preconditions.get(name),
                    tags=[module_name, BUILTIN_RISK.get(name, "execute")],
                )
            )
    return records


def records_from_skill_rows(rows: list[dict]) -> list[ToolRecord]:
    """Turn `skill` rows (`mcp_tool` / `local_function`) into ToolRecords."""
    records: list[ToolRecord] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        skill_type = row.get("skill_type")
        if skill_type not in ("mcp_tool", "local_function"):
            continue
        definition = row.get("definition")
        if not isinstance(definition, dict):
            continue

        name = row.get("tool_name") or definition.get("name") or row.get("name")
        if not name:
            continue

        health = ToolHealth()
        one_line = ""
        tags: list[str] = []
        if skill_type == "mcp_tool":
            transport: Transport = "mcp"
            # Do not guess MCP risk from risk_level; MCP tools are `execute`
            # until G3's policy table says otherwise.
            risk: Risk = "execute"
            execution_config = row.get("execution_config")
            if isinstance(execution_config, dict):
                status = execution_config.get("status")
                if status in ("online", "offline"):
                    health.status = status
                last_error = execution_config.get("last_error")
                if last_error:
                    health.error = str(last_error)
                server = execution_config.get("server")
                if server:
                    tags = ["execute", "mcp", mcp_server_tag(str(server))]
            one_line = mcp_one_line(definition.get("description", ""))
        else:
            transport = "builtin"
            risk = BUILTIN_RISK.get(name, "execute")

        records.append(
            ToolRecord(
                name=name,
                description=definition.get("description", ""),
                input_schema=sanitize_schema(_schema_from_definition(definition)),
                transport=transport,
                risk=risk,
                health=health,
                source=str(row.get("id") or ""),
                description_embedding=row.get("description_embedding"),
                one_line=one_line,
                tags=tags,
            )
        )
    return records


def mcp_server_tag(server: str) -> str:
    return f"mcp:{server}"


def mcp_one_line(description: str) -> str:
    """One line of an MCP tool description, trimmed to ``tool_one_line_max_chars`` (P2-21)."""
    limit = settings.tool_one_line_max_chars
    text = " ".join((description or "").split())
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text


def records_from_mcp_tools(server: str, tools: list[dict], *, online: bool = True) -> list[ToolRecord]:
    """ToolRecords for the tools one MCP server lists (P2-21).

    Risk is ``execute``, the most restrictive level: an MCP tool is arbitrary code
    on a server Aura does not control, and a builtin of the same kind (terminal,
    execute_code) is ``execute``. The same role, tier and session gates and the
    executor's policy apply, by name, as for builtins. Tags: ``mcp:<server>``.
    """
    records: list[ToolRecord] = []
    for tool in tools:
        name = tool.get("name") if isinstance(tool, dict) else None
        if not name:
            continue
        records.append(
            ToolRecord(
                name=name,
                description=tool.get("description", "") or "",
                input_schema=sanitize_schema(_schema_from_definition(tool)),
                transport="mcp",
                risk="execute",
                source=f"mcp:{server}",
                health=ToolHealth(status="online" if online else "offline"),
                one_line=mcp_one_line(tool.get("description", "")),
                tags=["execute", "mcp", mcp_server_tag(server)],
            )
        )
    return records


class ToolRegistry:
    """In-memory registry of every tool record."""

    def __init__(self) -> None:
        self._records: dict[str, ToolRecord] = {}

    def register(self, record: ToolRecord) -> None:
        """Add or replace a record; an existing record's stats are kept."""
        existing = self._records.get(record.name)
        if existing is not None:
            record.stats = existing.stats
        self._records[record.name] = record

    def get(self, name: str) -> ToolRecord | None:
        return self._records.get(name)

    def all(self) -> list[ToolRecord]:
        """Every registered tool, by name. ``plan_task`` is listed (and so offered)
        only under task_graphs_enabled AND tier_profiles_enabled AND a profile that
        allows task graphs (P2-08); with the flags off the list is as before."""
        from aura.tiers import consult_enabled, plan_task_enabled

        from aura.tools.request_pursuit import request_pursuit_enabled

        hidden = set()
        if not plan_task_enabled():
            hidden.add("plan_task")
        if not consult_enabled():  # P2-27: consult flag, tier profiles, and a non-Lean tier
            hidden.add("consult")
        from aura.tools.council import council_enabled  # P2-29: also needs consult

        if not council_enabled():
            hidden.add("council")
        from aura.engines.creativity import diverge_enabled  # P2-28: also needs consult

        if not diverge_enabled():
            hidden.update(("record_seed_ideas", "diverge", "record_final_ideas"))
        if not request_pursuit_enabled():  # B3-05: goals_v2 only
            hidden.add("request_pursuit")
        if not settings.goals_v3_enabled:  # P2-32
            hidden.add("refine_goal")
        if not settings.tool_presence_enabled:  # P2-19
            hidden.add("find_capability")
        from aura.executor.tool_presence import skill_presence_on

        if not skill_presence_on():  # P2-20
            hidden.add("load_skill")
        if not settings.library_enabled:  # P2-34
            hidden.update(("learn", "library_lookup"))
        from aura.engines.library.repo_map import mapping_available

        if not mapping_available():  # P2-36
            hidden.add("repo_map")
        return sorted(
            (r for r in self._records.values() if r.name not in hidden),
            key=lambda r: r.name,
        )

    def record_call(self, name: str, success: bool, latency_ms: float) -> None:
        """Record one call; a no-op for unknown names."""
        record = self._records.get(name)
        if record is None:
            return
        record.stats.calls += 1
        if success:
            record.stats.successes += 1
        record.stats.latencies_ms.append(latency_ms)

    def register_mcp_server(self, server: str, tools: list[dict]) -> list[str]:
        """Register the tools of an online MCP server (P2-21); returns the names added.

        A no-op with ``tool_presence_enabled`` off, so MCP offering is as before.
        A tool whose name is already a builtin (or another transport) is skipped:
        an MCP server never replaces a builtin. Tools of this server that it no
        longer lists are marked offline.
        """
        if not settings.tool_presence_enabled:
            return []
        added: list[str] = []
        listed: set[str] = set()
        for record in records_from_mcp_tools(server, tools, online=True):
            existing = self._records.get(record.name)
            if existing is not None and mcp_server_tag(server) not in existing.tags:
                logger.warning("MCP tool %r of %r skipped: name already registered", record.name, server)
                continue
            record.health.last_check = get_clock().now()
            self.register(record)
            listed.add(record.name)
            added.append(record.name)
        for name in self.server_tool_names(server) - listed:
            self.set_health(name, "offline", "no longer listed by the server")
        return added

    def server_tool_names(self, server: str) -> set[str]:
        tag = mcp_server_tag(server)
        return {n for n, r in self._records.items() if r.transport == "mcp" and tag in r.tags}

    def set_server_offline(self, server: str, error: str | None = None) -> list[str]:
        """Mark every tool of an MCP server offline (absent from offers, never an error)."""
        names = sorted(self.server_tool_names(server))
        for name in names:
            self.set_health(name, "offline", error)
        return names

    def set_health(self, name: str, status: Literal["online", "offline", "unknown"], error: str | None = None) -> None:
        """Update a record's health, stamping last_check from the clock provider."""
        record = self._records.get(name)
        if record is None:
            return
        record.health = ToolHealth(status=status, last_check=get_clock().now(), error=error)

    async def select_tools(
        self,
        request_text: str,
        *,
        requester_role: str,
        embed: Optional[Callable[[str], Any]] = None,
        top_k: int | None = None,
        exclude: frozenset[str] | set[str] = frozenset(),
        scores: dict[str, float] | None = None,
    ) -> list[ToolRecord]:
        """Select the top tools by embedding similarity and recent success.

        Returns an empty list for non-owner requesters (the executor refuses
        every non-owner call, so offering tools to them would be a lie).
        If the number of online candidates is at or below the threshold,
        returns all of them. Otherwise embeds the request and scores each
        candidate by cosine similarity plus a success-weight term.

        Args:
            request_text: The user's request text.
            requester_role: The role of the requester ("owner", "trusted", "guest").
            embed: Async function to generate embeddings. Defaults to
                `get_embeddings_client().embed`.
            top_k: Cap on the tools returned. None means
                `settings.tool_selection_top_k` when selection runs and no cap
                when the candidates are at or below the threshold. A value
                (the tier's tools_offered_max, P2-03) caps both paths.
            exclude: Tool names never offered (tier-gated tools, P2-03).
            scores: When a dict, filled with the score of every returned tool when
                the scoring path runs (P2-20 merges skills by it); left empty
                when the tools are returned without scoring.

        Returns:
            List of up to `tool_selection_top_k` ToolRecords, sorted by score.
        """
        if requester_role != "owner":
            return []

        candidates = [
            r for r in self.all()
            if r.health.status != "offline" and r.name not in exclude
        ]
        limit = settings.tool_selection_top_k if top_k is None else top_k

        # An explicit cap below the candidate count still ranks by similarity.
        within_threshold = len(candidates) <= settings.tool_selection_threshold
        within_cap = top_k is None or len(candidates) <= top_k
        if within_threshold and within_cap:
            return candidates

        # Use the provided embed function or default to the embeddings client
        if embed is None:
            embeddings_client = get_embeddings_client()
            embed = embeddings_client.embed

        try:
            request_embedding = await embed(request_text)
        except Exception:
            logger.warning("Tool selection: request embedding failed, falling back to first %d by name", limit)
            return candidates[:limit]

        if request_embedding is None:
            logger.warning("Tool selection: request embedding returned None, falling back to first %d by name", limit)
            return candidates[:limit]

        # Ensure each candidate has a description embedding
        for record in candidates:
            if record.description_embedding is None:
                try:
                    desc_embedding = await embed(f"{record.name}: {record.description}")
                    record.description_embedding = desc_embedding
                except Exception:
                    logger.warning("Tool selection: failed to embed description for %s", record.name)
                    record.description_embedding = None

        # Score each candidate
        scored: list[tuple[float, ToolRecord]] = []
        for record in candidates:
            if record.description_embedding is None:
                continue
            # Cosine similarity (both vectors are normalized)
            sim = sum(a * b for a, b in zip(request_embedding, record.description_embedding))
            # Success rate component
            if record.stats.calls >= 3:
                success_rate = record.stats.success_rate or 0.0
            else:
                success_rate = 0.5
            score = sim + settings.tool_selection_success_weight * success_rate
            scored.append((score, record))

        # Sort by score descending, then by name ascending for ties
        scored.sort(key=lambda x: (-x[0], x[1].name))

        if scores is not None:
            scores.update((record.name, score) for score, record in scored[:limit])
        return [record for _, record in scored[:limit]]

    async def refresh(self, db: Any) -> None:
        """Rebuild the registry: builtins first, then `skill` rows.

        A database error is logged at warning; the builtins stay.
        """
        for record in load_builtin_tools():
            self.register(record)

        try:
            rows = await db.query(
                "SELECT id, name, tool_name, skill_type, definition, execution_config, "
                "description_embedding FROM skill WHERE skill_type IN $types",
                {"types": ["mcp_tool", "local_function"]},
            )
        except Exception as e:
            logger.warning(f"Tool registry: failed to load skill rows: {e}")
            return

        for record in records_from_skill_rows(rows or []):
            if (
                record.transport == "builtin"
                and record.name in self._records
                and self._records[record.name].transport == "builtin"
            ):
                # A local_function row for a builtin: only copy the embedding.
                self._records[record.name].description_embedding = record.description_embedding
                continue
            self.register(record)


_registry: ToolRegistry | None = None


def get_tool_registry() -> ToolRegistry:
    """Return the process-wide registry, creating it on first use."""
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
    return _registry


def reset_tool_registry() -> None:
    """Replace the process-wide registry (for tests)."""
    global _registry
    _registry = ToolRegistry()
