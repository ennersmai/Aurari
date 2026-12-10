# Mind Inspector

Page: `/inspector` (frontend/src/pages/inspector.tsx). Routes: src/aura/api/routes/inspector.py. All read only.

| Tab | Endpoint | Reads |
|---|---|---|
| Turns | `/inspector/turns`, `/inspector/turns/{id}` | turn_trace (P2-15) |
| Constellation | `/inspector/graph` (+ fact pin, correct, forget) | memory v2 tables (P2-16) |
| Emotion | `/inspector/emotion?hours=` | emotion_state (vector, mood), emotion_event (cause, appraisal, impulses) |
| Goals and tasks | `/inspector/goals`, `/inspector/task-graphs` | goal (stage, checklist, criteria, milestones, evidence, origin_link), task_graph, task_node |
| Decisions | `/inspector/decisions` | turn_trace spans (route, tier, tool selection counts, tools used, presence events), autonomy_trace, decision |
| Skills and learning | `/inspector/learning` | skill_doc, skill_version, skill_use, skill_correction_log, insight |
| Creativity (P2-39) | `/inspector/creativity` | creative_run, creative_idea (seeds, candidates, finals), lens_yield |
| Striatum (P2-39) | `/inspector/striatum?limit=&days=` | turn_trace.striatum (presence: levels, scores, why; features), daily hit/miss/waste via `striatum/metrics.aggregate` |
| Confidence (P2-39) | `/inspector/confidence?days=` | skill_version mastery, insight, autonomy_trace rows with source `afterthought` |
| Library (P2-39) | `/inspector/library` | concept_card (applied_count, learned_at, last_applied_at, review_by) |

Visibility: a guest's emotion event keeps its numbers but loses `ref` and `person_id`. Skill bodies, fact ids and insight text are never returned.

## P2-39 views

- Creativity: a final idea is a bright node; its sources are branches labelled `model / lens`; a candidate no final cited (`survived` false) is dim. Lens yield is the cumulative `lens_yield` table; the per-day trend is derived from finalised candidates (`created_at`, `survived`), since the table itself keeps no history. Novelty per run is the stored `creative_run.novelty`.
- Striatum: the strip lists channels in `presence.scores` (top `AURA_STRIATUM_TRACE_TOP`), `presence.striatum` levels (selector levels when Striatum did not decide), called tools. Clicking a channel shows its top 5 features with signs from `presence.why`, written by `learn._presence_record` with `model.explain` (new in P2-39; turns traced before it have none and say so). Word features are stored masked (`w:#<hash>`) unless `AURA_STRIATUM_TRACE_WORDS` is on; the endpoint adds no unmasking.
- Confidence: skill mastery and insight confidence as in the Learning tab, plus Afterthought outcomes: `autonomy_trace` rows (`afterthought:posted:<kind>`, `afterthought:not_material`, `afterthought:malformed`); "corrected" is `posted:correction` over all reviews in the window.
- Library: cards grouped by domain tag (a card with several tags appears under each; no tag is `untagged`), sized by `applied_count`; a card past `review_by` has a dashed ring. Bodies are not returned.

## Not recorded (shown as empty or as a note, never invented)

- Dates of individual card applications (only `learned_at`, `last_applied_at` and the count), so the library timeline has those two points plus `review_by`.
- A history of lens yield (only the running totals) and any calibration of confidence (the Confidence tab says so).

- The reason L1 chose a route (only intent and route are stored on the `l1` span).
- The names of the tools offered on a turn (only the count, stubs and the ranking source).
- The tier profile in force beyond the tier name.
- Per-node cost of a task graph (only the graph's `spent_usd` against `budget_usd`). A gate result is the node status (`ready_to_merge`, `failed`, ...) and its report.

## Confidence and metacognition tracking that already exists

- Skill mastery: Beta posterior mean and lower bound from `skill_version.attempts/successes` (engines/learning/skill_stats.py). Shown in the Learning tab.
- Insight confidence: `insight.confidence`, `confidence_history`, `application_count` (engines/learning). Shown as count, mean and the top eight.
- Fact confidence: `fact.confidence`, updated by skill outcomes for inferred facts (skill_stats._update_fact_confidence). Shown on constellation nodes.
- Reflection engine (`engines/reflection`) and cognition patterns (`models/cognition.py`, `/cognition`) carry a `confidence` field on their findings; they have their own routes and are not repeated here.
- No separate metacognition store exists: nothing records how well calibrated those confidences are.
