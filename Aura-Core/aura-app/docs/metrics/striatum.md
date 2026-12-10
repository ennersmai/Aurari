# Striatum shadow metrics (P2-25)

Written by `python -m aura.engines.striatum.metrics` (run from the aura-app folder, database
reachable) from the turn traces' `striatum.presence` blocks. No model calls. Needs
`AURA_TURN_TRACE_ENABLED=true` and `AURA_STRIATUM_MODE` shadow (default) or on.

- Hit: called tools the selector had at full or stub (levels before stub upgrades and
  find_capability promotions). Miss: called tools it had absent. Both over all called tools.
- Waste/turn: schema tokens of full tools that were not called. Tokens/turn: full schemas
  plus stub lines. Token counts are `offer_tokens` estimates; find_capability is left out.
- Each selector's columns cover the turns where its levels are known (in on mode the turns
  Striatum offered have no select_tools levels). Striatum offered: turns Striatum decided
  (on mode). Fallbacks: on mode turns that used select_tools, by reason.
- Days are local days in `APP_TIMEZONE`; today's row is partial until the day ends.

Last written: 2026-12-10T11:47:51+00:00

| Day | Turns | Calls | Hit select_tools | Hit Striatum | Miss select_tools | Miss Striatum | Waste/turn select_tools | Waste/turn Striatum | Tokens/turn select_tools | Tokens/turn Striatum | Striatum offered | Fallbacks |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| (no Striatum turns recorded yet) | | | | | | | | | | | | |
