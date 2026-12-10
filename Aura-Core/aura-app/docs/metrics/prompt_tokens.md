# L3 prompt tokens per section (P2-12)

Tokens are `estimate_tokens` (the same estimate the turn trace and the P2-18 budgets use).
"Before" is the prompt with `AURA_PROMPT_V2_ENABLED=false` (today's prompt), "after" with it on.
Both columns use cache order (`AURA_PROMPT_CACHE_ORDER_ENABLED=true`), so "stable" is the
P2-18 cached prefix. Target (card step 4): stable prefix at or under 1,500 tokens.

## 1. Fixture measurement (done, 2026-12-10)

Built from the fixture contexts in `tests/unit/test_prompt_v2.py` (every feature flag on,
default tier profiles, the tools each tier plausibly offers: Lean 3 full; Core 3 full + 2
stubs; Titan 4 full + 2 stubs; two recalled facts, one goal, one note, a skill index and a
rolling summary). The fixture identity narrative is one sentence, so "identity" is smaller than
on a real turn; real numbers go in section 2.

`identity` here is the protocol, system context, user profile and `<identity>` block together
(the P2-15a trace counts them as one block). `rules` is `<AGENT_ACTION_RULE>` plus
`<response_guidelines>` before, and `<response_guidelines>` only after. `guide` is the new
stable `<how_you_work>` block, `turn_guide` the new volatile `<this_turn>` block.

| Tier | Route | identity | guide | rules | stable before | stable after | turn_guide | whole prompt before | whole prompt after |
|---|---|---|---|---|---|---|---|---|---|
| Lean | chat | 288 | 414 | 301 / 147 | 589 | 849 | 59 | 990 | 1,308 |
| Lean | tool | 288 | 414 | 301 / 147 | 589 | 849 | 80 | 990 | 1,329 |
| Lean | think | 288 | 414 | 301 / 147 | 589 | 849 | 90 | 990 | 1,339 |
| Lean | task | 288 | 414 | 301 / 147 | 589 | 849 | 93 | 990 | 1,342 |
| Lean | teach | 288 | 414 | 301 / 147 | 589 | 849 | 92 | 990 | 1,341 |
| Core | chat | 288 | 437 | 301 / 147 | 589 | 871 | 59 | 1,053 | 1,394 |
| Core | tool | 288 | 437 | 301 / 147 | 589 | 871 | 95 | 1,053 | 1,429 |
| Core | think | 288 | 437 | 301 / 147 | 589 | 871 | 139 | 1,053 | 1,474 |
| Core | task | 288 | 437 | 301 / 147 | 589 | 871 | 93 | 1,053 | 1,427 |
| Core | teach | 288 | 437 | 301 / 147 | 589 | 871 | 92 | 1,053 | 1,427 |
| Titan | chat | 288 | 520 | 301 / 147 | 589 | 954 | 59 | 1,091 | 1,515 |
| Titan | tool | 288 | 520 | 301 / 147 | 589 | 954 | 95 | 1,091 | 1,551 |
| Titan | think | 288 | 520 | 301 / 147 | 589 | 954 | 139 | 1,091 | 1,595 |
| Titan | task | 288 | 520 | 301 / 147 | 589 | 954 | 155 | 1,091 | 1,611 |
| Titan | teach | 288 | 520 | 301 / 147 | 589 | 954 | 92 | 1,091 | 1,548 |

Unchanged blocks (same before and after): goals 137, time 14, emotion 25, memories 45, notes 7,
skills 19, tools 124 to 162, tool_stubs 64, history_summary 32.

Result: the stable prefix is 849 to 954 tokens after, under the 1,500 target with about 550
tokens of headroom for a real identity narrative. The guide grows with the tier (Titan lists
more allowances). On a chat turn the volatile `<this_turn>` holds only the 59-token tool call
format, against 155 tokens for the old `<AGENT_ACTION_RULE>`; with no tools offered it is absent.
`test_stable_prefix_is_under_target_on_every_tier` checks the target on the fixture.

## 2. Real turns (not yet run)

The card asks for 20 real turns per tier. That needs the app with real models (paid
OpenRouter), so it is a manual run:

1. Set `AURA_TURN_TRACE_ENABLED=true` and `AURA_PROMPT_CACHE_ORDER_ENABLED=true`, plus the
   flags you run with day to day (tier profiles, routes, ...).
2. For each tier (`AURA_MODEL_STACK_INDEX` 0, 1, 2), with `AURA_PROMPT_V2_ENABLED=false`, send
   the same 20 mixed messages (a few per route). Repeat with `AURA_PROMPT_V2_ENABLED=true`.
3. `GET /inspector/turns?limit=20` per run: each turn has `prompt_blocks` (tokens per block,
   including `guide` and `turn_guide` when v2 is on), `tier` and `route`; `prompt_budget.stable_prefix_tokens`
   holds the stable-prefix token count. Average per tier and fill the table.

| Tier | stable before (avg of 20) | stable after (avg of 20) | whole prompt before | whole prompt after | Date |
|---|---|---|---|---|---|
| Lean (0) | not yet run | not yet run | | | |
| Core (1) | not yet run | not yet run | | | |
| Titan (2) | not yet run | not yet run | | | |
