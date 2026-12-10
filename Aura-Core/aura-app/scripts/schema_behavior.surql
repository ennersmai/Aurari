-- Behaviour schema (B1-01). Idempotent.
USE NS aura DB main;

DEFINE TABLE IF NOT EXISTS autonomy_control SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS level ON autonomy_control TYPE string;
DEFINE FIELD IF NOT EXISTS muted_kinds ON autonomy_control TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS killed ON autonomy_control TYPE bool DEFAULT false;
DEFINE FIELD IF NOT EXISTS killed_at ON autonomy_control TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS updated_at ON autonomy_control TYPE datetime;

DEFINE TABLE IF NOT EXISTS autonomy_trace SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS source ON autonomy_trace TYPE string;
DEFINE FIELD IF NOT EXISTS action ON autonomy_trace TYPE string;
DEFINE FIELD IF NOT EXISTS why ON autonomy_trace TYPE string;
DEFINE FIELD IF NOT EXISTS cost ON autonomy_trace TYPE object FLEXIBLE DEFAULT {};
DEFINE FIELD IF NOT EXISTS refs ON autonomy_trace TYPE array DEFAULT [];
DEFINE FIELD IF NOT EXISTS at ON autonomy_trace TYPE datetime;
DEFINE FIELD IF NOT EXISTS allowed ON autonomy_trace TYPE bool;
DEFINE INDEX IF NOT EXISTS autonomy_trace_at ON autonomy_trace FIELDS at;

-- Agenda (B1-02)
DEFINE TABLE IF NOT EXISTS agenda_item SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS kind ON agenda_item TYPE string
    ASSERT $value IN ['finding', 'task_done', 'needs_decision', 'question_for_you', 'reminder', 'observation'];
DEFINE FIELD IF NOT EXISTS content ON agenda_item TYPE string;
DEFINE FIELD IF NOT EXISTS refs ON agenda_item TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS priority ON agenda_item TYPE float DEFAULT 0.5;
DEFINE FIELD IF NOT EXISTS venue ON agenda_item TYPE string DEFAULT 'app';
DEFINE FIELD IF NOT EXISTS created_at ON agenda_item TYPE datetime;
DEFINE FIELD IF NOT EXISTS expires_at ON agenda_item TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS state ON agenda_item TYPE string DEFAULT 'pending'
    ASSERT $value IN ['pending', 'delivered', 'acknowledged', 'dismissed', 'expired'];
DEFINE FIELD IF NOT EXISTS delivered_at ON agenda_item TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS resolved_at ON agenda_item TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS source ON agenda_item TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS due_at ON agenda_item TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS agenda_item_state ON agenda_item FIELDS state;
-- BH-03: a delivery pass claims a pending item before the gate spends budget.
-- A claim field, not a 'delivering' state: the item stays 'pending' for every
-- other reader (list, dismiss, expire, offer, learning) and a stale claim from a
-- crashed pass is simply taken over.
DEFINE FIELD IF NOT EXISTS delivery_claim ON agenda_item TYPE option<string>;
DEFINE FIELD IF NOT EXISTS delivery_claimed_at ON agenda_item TYPE option<datetime>;

-- Goals v2 (B3-01): optional fields so existing goal rows still load.
DEFINE FIELD IF NOT EXISTS criteria ON goal TYPE option<array<object>> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS abandon_reason ON goal TYPE option<string>;
DEFINE FIELD IF NOT EXISTS last_evidence_at ON goal TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS evidence ON goal TYPE option<array<object>> FLEXIBLE;

-- Goals v3 (P2-31): stage and the crystal checklist. All option<...>: the goal table has rows.
-- (The legacy `origin` string is kept; the typed lineage is `origin_link`.)
DEFINE FIELD IF NOT EXISTS stage ON goal TYPE option<string>;
DEFINE FIELD IF NOT EXISTS stage_changed ON goal TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS outcome ON goal TYPE option<string>;
DEFINE FIELD IF NOT EXISTS done_criteria ON goal TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS owner ON goal TYPE option<string>;
DEFINE FIELD IF NOT EXISTS horizon ON goal TYPE option<string>;
DEFINE FIELD IF NOT EXISTS first_action ON goal TYPE option<string>;
DEFINE FIELD IF NOT EXISTS origin_link ON goal TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS milestones ON goal TYPE option<array<object>> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS close_reason ON goal TYPE option<string>;
-- P2-32: proposals, milestone planning, flags (all option<...>: the goal table has rows)
DEFINE FIELD IF NOT EXISTS proposed ON goal TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS outcome_changed_at ON goal TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS plan_requested_at ON goal TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS swift_checked_at ON goal TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS orphan_flagged_at ON goal TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS conflict_flags ON goal TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS conflict_checked ON goal TYPE option<array<string>>;

-- Drives (B2-01): singleton drive_state:main
DEFINE TABLE IF NOT EXISTS drive_state SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS curiosity ON drive_state TYPE float DEFAULT 0.3;
DEFINE FIELD IF NOT EXISTS competence ON drive_state TYPE float DEFAULT 0.3;
DEFINE FIELD IF NOT EXISTS connection ON drive_state TYPE float DEFAULT 0.3;
DEFINE FIELD IF NOT EXISTS coherence ON drive_state TYPE float DEFAULT 0.3;
DEFINE FIELD IF NOT EXISTS rest ON drive_state TYPE float DEFAULT 0.3;
DEFINE FIELD IF NOT EXISTS updated_at ON drive_state TYPE datetime;

-- Goal evidence (B3-02): set true on a task whose tests passed (test_pass criteria).
DEFINE FIELD IF NOT EXISTS tests_passed ON task TYPE option<bool>;

-- Pursuit grants (B3-04): owner permission for autonomous work above read.
DEFINE TABLE IF NOT EXISTS pursuit_grant SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS goal_id ON pursuit_grant TYPE string;
DEFINE FIELD IF NOT EXISTS scope ON pursuit_grant TYPE string ASSERT $value IN ['write', 'execute', 'send'];
DEFINE FIELD IF NOT EXISTS budget ON pursuit_grant TYPE object DEFAULT {};
DEFINE FIELD IF NOT EXISTS budget.tokens ON pursuit_grant TYPE option<int>;
DEFINE FIELD IF NOT EXISTS budget.minutes ON pursuit_grant TYPE option<int>;
DEFINE FIELD IF NOT EXISTS budget.calls ON pursuit_grant TYPE option<int>;
DEFINE FIELD IF NOT EXISTS granted_by ON pursuit_grant TYPE string;
DEFINE FIELD IF NOT EXISTS granted_at ON pursuit_grant TYPE datetime;
DEFINE FIELD IF NOT EXISTS expires_at ON pursuit_grant TYPE datetime;
DEFINE FIELD IF NOT EXISTS revoked_at ON pursuit_grant TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS pursuit_grant_goal ON pursuit_grant FIELDS goal_id;

-- Question scoring (B4-01): option fields on the existing question table.
DEFINE FIELD IF NOT EXISTS score ON question TYPE option<float>;
DEFINE FIELD IF NOT EXISTS scored_at ON question TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS tractability ON question TYPE option<float>;
DEFINE FIELD IF NOT EXISTS parked_reason ON question TYPE option<string>;
DEFINE FIELD IF NOT EXISTS resolved_by ON question TYPE option<string>;

-- Investigations (B4-02): progress and outcome on the question; sources on external facts.
DEFINE FIELD IF NOT EXISTS investigation ON question TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS sources ON fact TYPE option<array<string>>;

-- Dismissal learning (B5-03): per-kind learned state; ignored marker on agenda items.
DEFINE TABLE IF NOT EXISTS agenda_kind_stats SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS kind ON agenda_kind_stats TYPE string;
DEFINE FIELD IF NOT EXISTS threshold_delta ON agenda_kind_stats TYPE float DEFAULT 0.0;
DEFINE FIELD IF NOT EXISTS consecutive_dismissals ON agenda_kind_stats TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS muted_until ON agenda_kind_stats TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS delivered ON agenda_kind_stats TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS acknowledged ON agenda_kind_stats TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS dismissed ON agenda_kind_stats TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS ignored ON agenda_kind_stats TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at ON agenda_kind_stats TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS ignored ON agenda_item TYPE option<bool>;

-- Curiosity daily budget (B4-03): one row per local day (YYYY-MM-DD in app_timezone).
DEFINE TABLE IF NOT EXISTS curiosity_budget SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS day ON curiosity_budget TYPE string;
DEFINE FIELD IF NOT EXISTS investigations ON curiosity_budget TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS tokens ON curiosity_budget TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS spend_usd ON curiosity_budget TYPE float DEFAULT 0.0;
DEFINE FIELD IF NOT EXISTS updated_at ON curiosity_budget TYPE datetime;
DEFINE INDEX IF NOT EXISTS curiosity_budget_day ON curiosity_budget FIELDS day UNIQUE;

-- Diverge lineage (P2-28): a creative run, its ideas (seed, candidate, final) and lens yield.
DEFINE TABLE IF NOT EXISTS creative_run SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS question ON creative_run TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON creative_run TYPE datetime;
DEFINE FIELD IF NOT EXISTS explored_at ON creative_run TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS finalized_at ON creative_run TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS final_count ON creative_run TYPE option<int>;
DEFINE FIELD IF NOT EXISTS novelty ON creative_run TYPE option<float>;
DEFINE TABLE IF NOT EXISTS creative_idea SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS run ON creative_idea TYPE string;
DEFINE FIELD IF NOT EXISTS role ON creative_idea TYPE string;
DEFINE FIELD IF NOT EXISTS text ON creative_idea TYPE string;
DEFINE FIELD IF NOT EXISTS model ON creative_idea TYPE option<string>;
DEFINE FIELD IF NOT EXISTS lens ON creative_idea TYPE option<string>;
DEFINE FIELD IF NOT EXISTS parent_ids ON creative_idea TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS duplicate_of ON creative_idea TYPE option<string>;
DEFINE FIELD IF NOT EXISTS overlaps_seed ON creative_idea TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS survived ON creative_idea TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS created_at ON creative_idea TYPE datetime;
DEFINE INDEX IF NOT EXISTS creative_idea_run ON creative_idea FIELDS run;
DEFINE TABLE IF NOT EXISTS lens_yield SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS model ON lens_yield TYPE string;
DEFINE FIELD IF NOT EXISTS lens ON lens_yield TYPE string;
DEFINE FIELD IF NOT EXISTS offered ON lens_yield TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS survived ON lens_yield TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at ON lens_yield TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS lens_yield_key ON lens_yield FIELDS model, lens UNIQUE;

-- Autonomy slider (P2-33): numeric level 0..3 on the control row (the B1-01 name row is
-- migrated on load), daily budget counters per local day, and the origin of a task.
DEFINE FIELD IF NOT EXISTS autonomy_level ON autonomy_control TYPE option<int>;
DEFINE TABLE IF NOT EXISTS autonomy_budget SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS day ON autonomy_budget TYPE string;
DEFINE FIELD IF NOT EXISTS messages ON autonomy_budget TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS sage_calls ON autonomy_budget TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS task_graphs ON autonomy_budget TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at ON autonomy_budget TYPE datetime;
DEFINE FIELD IF NOT EXISTS origin ON task TYPE option<string>;

-- Turn trace (P2-15a): one row per chat turn for the Mind Inspector. Names, counts,
-- timings, models, tokens and cost only; never prompt text, user text or tool arguments.
DEFINE TABLE IF NOT EXISTS turn_trace SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS turn_id ON turn_trace TYPE string;
DEFINE FIELD IF NOT EXISTS started_at ON turn_trace TYPE datetime;
DEFINE FIELD IF NOT EXISTS finished_at ON turn_trace TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS duration_ms ON turn_trace TYPE option<float>;
DEFINE FIELD IF NOT EXISTS outcome ON turn_trace TYPE option<string>;
DEFINE FIELD IF NOT EXISTS stream ON turn_trace TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS venue ON turn_trace TYPE option<string>;
DEFINE FIELD IF NOT EXISTS requester_role ON turn_trace TYPE option<string>;
DEFINE FIELD IF NOT EXISTS route ON turn_trace TYPE option<string>;
DEFINE FIELD IF NOT EXISTS tier ON turn_trace TYPE option<string>;
DEFINE FIELD IF NOT EXISTS prompt_blocks ON turn_trace TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS prompt_tokens ON turn_trace TYPE option<int>;
DEFINE FIELD IF NOT EXISTS user_message_share ON turn_trace TYPE option<float>;
DEFINE FIELD IF NOT EXISTS spans ON turn_trace TYPE option<array<object>> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS spans_dropped ON turn_trace TYPE option<int>;
DEFINE FIELD IF NOT EXISTS consult ON turn_trace TYPE option<array<object>> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS total_cost_usd ON turn_trace TYPE option<float>;
DEFINE FIELD IF NOT EXISTS cost_complete ON turn_trace TYPE option<bool>;
-- P2-18: cached prompt tokens over the turn's model calls; what the 7.1 budgets dropped.
DEFINE FIELD IF NOT EXISTS tokens_cached ON turn_trace TYPE option<int>;
DEFINE FIELD IF NOT EXISTS prompt_budget ON turn_trace TYPE option<object> FLEXIBLE;
DEFINE INDEX IF NOT EXISTS turn_trace_started ON turn_trace FIELDS started_at;
DEFINE INDEX IF NOT EXISTS turn_trace_turn_id ON turn_trace FIELDS turn_id UNIQUE;
-- P2-40: the split decided per turn (numbers only).
DEFINE FIELD IF NOT EXISTS context_budget ON turn_trace TYPE option<object> FLEXIBLE;
-- P2-24: Striatum top features (text kinds hashed) and the labels learned this turn.
DEFINE FIELD IF NOT EXISTS striatum ON turn_trace TYPE option<object> FLEXIBLE;

-- Rolling conversation summary (P2-40): one row per conversation key (app conversation id
-- or a Discord DM/channel venue). Older messages that no longer fit the history, folded by L5
-- after the reply; covered_hash marks the last message folded in.
DEFINE TABLE IF NOT EXISTS conversation_summary SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS conversation ON conversation_summary TYPE string;
DEFINE FIELD IF NOT EXISTS summary ON conversation_summary TYPE option<string>;
DEFINE FIELD IF NOT EXISTS covered_hash ON conversation_summary TYPE option<string>;
DEFINE FIELD IF NOT EXISTS covered_messages ON conversation_summary TYPE option<int>;
DEFINE FIELD IF NOT EXISTS tokens ON conversation_summary TYPE option<int>;
DEFINE FIELD IF NOT EXISTS model ON conversation_summary TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at ON conversation_summary TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS updated_at ON conversation_summary TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS conversation_summary_key ON conversation_summary FIELDS conversation UNIQUE;

-- Striatum (P2-23): learned tool and skill selection weights. Sparse arrays are base64 of
-- little-endian raw bytes (keys int64, values float64); see engines/striatum/store.py.
-- One row per channel; the shared situation x descriptor matrix in a few shard rows; one meta row.
DEFINE TABLE IF NOT EXISTS striatum_channel SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS channel ON striatum_channel TYPE string;
DEFINE FIELD IF NOT EXISTS keys ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS dev ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS ev ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS grad2 ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS prior ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS desc_keys ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS desc_vals ON striatum_channel TYPE option<string>;
DEFINE FIELD IF NOT EXISTS desc_names ON striatum_channel TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS n_features ON striatum_channel TYPE option<int>;
DEFINE FIELD IF NOT EXISTS n_updates ON striatum_channel TYPE option<int>;
DEFINE FIELD IF NOT EXISTS version ON striatum_channel TYPE option<int>;
DEFINE FIELD IF NOT EXISTS hash_bits ON striatum_channel TYPE option<int>;
DEFINE FIELD IF NOT EXISTS last_decay_at ON striatum_channel TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS created_at ON striatum_channel TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS updated_at ON striatum_channel TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS striatum_channel_name ON striatum_channel FIELDS channel UNIQUE;
DEFINE TABLE IF NOT EXISTS striatum_shared SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS shard ON striatum_shared TYPE int;
DEFINE FIELD IF NOT EXISTS keys ON striatum_shared TYPE option<string>;
DEFINE FIELD IF NOT EXISTS w ON striatum_shared TYPE option<string>;
DEFINE FIELD IF NOT EXISTS grad2 ON striatum_shared TYPE option<string>;
DEFINE FIELD IF NOT EXISTS n_pairs ON striatum_shared TYPE option<int>;
DEFINE FIELD IF NOT EXISTS version ON striatum_shared TYPE option<int>;
DEFINE FIELD IF NOT EXISTS updated_at ON striatum_shared TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS striatum_shared_shard ON striatum_shared FIELDS shard UNIQUE;
DEFINE TABLE IF NOT EXISTS striatum_meta SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS hash_bits ON striatum_meta TYPE option<int>;
DEFINE FIELD IF NOT EXISTS total_updates ON striatum_meta TYPE option<int>;
DEFINE FIELD IF NOT EXISTS shared_last_decay_at ON striatum_meta TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS version ON striatum_meta TYPE option<int>;
DEFINE FIELD IF NOT EXISTS updated_at ON striatum_meta TYPE option<datetime>;

-- Striatum dreaming (P2-26). striatum_example: one row per labelled owner turn (kind "turn":
-- feature hashes and values, labels, called tools; never the message text) and one row per
-- imagined situation (kind "imagined", imagined = true, deletable by channel). Turn rows are
-- replayed once by the dream and kept striatum_example_retention_days for habit mining.
DEFINE TABLE IF NOT EXISTS striatum_example SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS kind ON striatum_example TYPE string;
DEFINE FIELD IF NOT EXISTS imagined ON striatum_example TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS channel ON striatum_example TYPE option<string>;
DEFINE FIELD IF NOT EXISTS fingerprint ON striatum_example TYPE option<string>;
DEFINE FIELD IF NOT EXISTS keys ON striatum_example TYPE option<array<int>>;
DEFINE FIELD IF NOT EXISTS vals ON striatum_example TYPE option<array<float>>;
DEFINE FIELD IF NOT EXISTS labels ON striatum_example TYPE option<array<object>> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS calls ON striatum_example TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS calls_ok ON striatum_example TYPE option<array<bool>>;
DEFINE FIELD IF NOT EXISTS is_miss ON striatum_example TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS experience_id ON striatum_example TYPE option<string>;
DEFINE FIELD IF NOT EXISTS day ON striatum_example TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at ON striatum_example TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS replayed_at ON striatum_example TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS striatum_example_kind_created ON striatum_example FIELDS kind, created_at;
DEFINE INDEX IF NOT EXISTS striatum_example_channel ON striatum_example FIELDS channel;
DEFINE INDEX IF NOT EXISTS striatum_example_experience ON striatum_example FIELDS experience_id;
-- striatum_imagined: per channel, the descriptor fingerprint last warmed up (or baselined).
DEFINE TABLE IF NOT EXISTS striatum_imagined SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS channel ON striatum_imagined TYPE string;
DEFINE FIELD IF NOT EXISTS fingerprint ON striatum_imagined TYPE option<string>;
DEFINE FIELD IF NOT EXISTS state ON striatum_imagined TYPE option<string>;
DEFINE FIELD IF NOT EXISTS examples ON striatum_imagined TYPE option<int>;
DEFINE FIELD IF NOT EXISTS updated_at ON striatum_imagined TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS striatum_imagined_channel ON striatum_imagined FIELDS channel UNIQUE;
-- striatum_habit: tool sequences proposed as macro skills on the agenda (each at most once).
DEFINE TABLE IF NOT EXISTS striatum_habit SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS sequence ON striatum_habit TYPE array<string>;
DEFINE FIELD IF NOT EXISTS count ON striatum_habit TYPE option<int>;
DEFINE FIELD IF NOT EXISTS agenda_item ON striatum_habit TYPE option<string>;
DEFINE FIELD IF NOT EXISTS proposed_at ON striatum_habit TYPE option<datetime>;

-- Learning library (P2-34). Concept cards are separate from personal memory: never in the
-- memory tables. title_key is the lower-cased title (one card per title; a re-learn refreshes it).
DEFINE TABLE IF NOT EXISTS concept_card SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS title ON concept_card TYPE string;
DEFINE FIELD IF NOT EXISTS title_key ON concept_card TYPE string;
DEFINE FIELD IF NOT EXISTS domain_tags ON concept_card TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS summary ON concept_card TYPE option<string>;
DEFINE FIELD IF NOT EXISTS key_rules ON concept_card TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS examples ON concept_card TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS pitfalls ON concept_card TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS sources ON concept_card TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS learned_at ON concept_card TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS review_by ON concept_card TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS confidence ON concept_card TYPE option<float>;
DEFINE FIELD IF NOT EXISTS applied_count ON concept_card TYPE option<int>;
DEFINE FIELD IF NOT EXISTS last_applied_at ON concept_card TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS refresh_proposed_at ON concept_card TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS unused_listed_at ON concept_card TYPE option<datetime>;
-- FU-14: embedding of title + summary + key rules, written with the card (backfilled lazily).
DEFINE FIELD IF NOT EXISTS embedding ON concept_card TYPE option<array<float>>;
DEFINE INDEX IF NOT EXISTS concept_card_title ON concept_card FIELDS title_key UNIQUE;
-- library_pending: a learn research running as a task graph on Titan, distilled when it finishes.
DEFINE TABLE IF NOT EXISTS library_pending SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS graph_id ON library_pending TYPE string;
DEFINE FIELD IF NOT EXISTS topic ON library_pending TYPE string;
DEFINE FIELD IF NOT EXISTS tags ON library_pending TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS status ON library_pending TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON library_pending TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS done_at ON library_pending TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS cards ON library_pending TYPE option<array<string>>;
DEFINE INDEX IF NOT EXISTS library_pending_status ON library_pending FIELDS status;
-- repo_map_state (P2-36): per workspace module, the hash of its files at HEAD when its card was
-- written. A module whose hash is unchanged is not mapped again. module "" is the whole-repo card.
DEFINE TABLE IF NOT EXISTS repo_map_state SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS workspace ON repo_map_state TYPE string;
DEFINE FIELD IF NOT EXISTS module ON repo_map_state TYPE string;
DEFINE FIELD IF NOT EXISTS hash ON repo_map_state TYPE string;
DEFINE FIELD IF NOT EXISTS card_id ON repo_map_state TYPE option<string>;
DEFINE FIELD IF NOT EXISTS mapped_at ON repo_map_state TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS repo_map_state_key ON repo_map_state FIELDS workspace, module UNIQUE;
