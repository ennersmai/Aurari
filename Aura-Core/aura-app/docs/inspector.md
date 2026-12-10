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

Visibility: a guest's emotion event keeps its numbers but loses `ref` and `person_id`. Skill bodies, fact ids and insight text are never returned.

## Not recorded (shown as empty or as a note, never invented)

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
