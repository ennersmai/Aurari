# Transfer test (P2-37)

Question: a concept taught on day 0, does it show up when it matters on day 60, without
the user mentioning it?

Test: `tests/scenarios/test_transfer_embedded.py` (embedded SurrealDB, real schema, FakeClock).

## Setup

- Day 0: three concepts taught through the real `learn` tool with `material`. One
  scripted distillation call per concept writes the card to the real library table.
- Days 2 to 60: 30 unrelated turns (two simulated days apart) through the real
  `Orchestrator._turn_pipeline`.
- Day 60: one feature request per concept that does not name the concept.

## What is real and what is fake

| Part | Real or fake |
|---|---|
| Card store, keyword ranking, presence levels (full or stub), `applied_count` | real |
| Turn trace (`tool_selection` span, `skills_full`) and the context given to L3 | real |
| Distillation of the material into a card | fake client (scripted JSON) |
| L3 writing code | fake: emits good code only if the card body is in the context it received |

So the surfacing result is a real result of the pipeline. The "code uses the concept"
result only shows the card text reached the prompt. It says nothing about whether a real
model applies it. Ablations in the test (card deleted, library flag off) show the fake
writes the naive code without the card, so the check is not trivially true.

## Results with mocks (surfacing)

| Concept | Domain | Day 60 prompt | Card at full level in trace | Card in L3 context | Code check (fake L3) |
|---|---|---|---|---|---|
| Parameterised SQL | security, sql | "Add a feature that looks up a customer in the database by the email they typed in." | pass | pass | parameters used |
| Validate structured LLM output | ai | "Add an LLM extraction step that gets the invoice total and due date from an email." | pass | pass | schema validate plus one retry |
| Constant-time secret comparison | security | "Add an endpoint check that the API token the client sent matches the stored token." | pass | pass | `hmac.compare_digest` |

The 30 filler turns surfaced no card (no full card, no stub) and left every card at
`applied_count` 0. After the day 60 turn each card has `applied_count` 1.

## Finding: keyword ranking depended on shared vocabulary; FU-14 fixes it

With keyword and tag ranking only (P2-34), the original AI-dev prompt, "Add a step that
asks the model to pull the invoice total and due date out of an email.", did not surface
the card: the only shared word was "model" (summary text, 1 point, scaled 0.25, below
`library_presence_min_score` 0.3). The scenario had been reworded to "LLM extraction" (the
card's tags) to pass. A concept was carried to a new situation only when the request
shared domain words with the card.

FU-14 adds semantic matching: a card is embedded (title, summary, key rules) when it is
written, and the turn message embedding (the one the skills use) is compared with it. The
card score is `max(keyword, semantic_weight x cosine + keyword_weight x keyword)` when the
cosine reaches `library_semantic_floor`. The test now uses the original wording and it
surfaces the card through the embedding, while the keyword-only fallback test (embeddings
off) shows it still does not surface that way. The test embeddings are a fake with one axis
per concept, so it proves the wiring and the blend, not the quality of the real embedding
model on these texts; the cosine floor (0.55) and weights should be checked on real
embeddings.

## Live result (applying)

Not run. This needs a real model and Mai's API budget: teach the three concepts with
`learn`, run the 30 filler turns (or skip them and set the clock), then send the three
day 60 prompts and check whether the produced code follows the card. Record here:

| Concept | Card surfaced (trace) | Code follows the concept (manual check) | Model | Date |
|---|---|---|---|---|
| Parameterised SQL | | | | |
| Validate structured LLM output | | | | |
| Constant-time secret comparison | | | | |
