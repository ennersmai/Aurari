# OpenCode and browser use (P2-38)

Research only. Written 2026-11-24. Nothing was installed or changed; the pin stays at v2.3.2
(`opencode_version_pin` in `src/aura/config.py`).

## Findings

1. **Built-in browser (v2.4.0, released 2026-11-23).** The release notes list a "Built-In Desktop
   Browser" that imports sign-ins and history from Chrome, Edge, Firefox or Safari, keeps sessions
   across restarts, and lets the agent "read and drive the same signed-in tabs". It is a feature of the
   desktop app. The tools page describes it as "a `browser` Code Mode namespace for the browser attached
   by the OpenCode desktop app". There is no per-call permission prompt; a `browser` deny rule with
   resource `*` removes it. Page content is to be treated as untrusted. The notes do not say it works
   under `opencode serve`, and Aura runs her own `opencode serve` with no desktop app attached. So it
   is probably not usable by Aura even after an upgrade (not confirmed; would need a test).
   Sources: https://api.github.com/repos/sst/opencode/releases/tags/v2.4.0 ,
   https://opencode.ai/docs/tools/
2. **v2.3.2 has no browser tool.** `docs/opencode/openapi-v2.3.2.json` has no browser or playwright
   entries. It does have `/api/websearch` (+ `/api/websearch/provider`) and an `mcp` section (`mcp.list`,
   `mcp.use`, status events), so MCP servers are supported in the pin.
3. **MCP route (works today).** Playwright MCP (`@playwright/mcp`, Microsoft) is the usual browser
   server for OpenCode. Docs describe V2 config: servers go under `mcp.servers`, `type: "local"` with
   `command` as an array (for example `["npx","-y","@playwright/mcp@latest","--headless"]`), optional
   `environment`, `timeout`, `disabled`. `opencode mcp add <name> -- <command>` also works. Use
   `--browser chromium|firefox|webkit|msedge`, `--headless` for unattended runs. Community plugins exist
   (opencode-browser, opencode-browser-mcp) but are unvetted. Which exact config shape v2.3.2 accepts
   was not verified against the binary; the V2 docs may be written for a later build.
   Sources: https://opencode.ai/docs/mcp-servers/ ,
   https://www.opencode.asia/recipes/browser-automation/
4. **Windows needs.** Node.js with `npx` on PATH, network for the first run, and a browser binary (Playwright
   downloads Chromium, or use `--browser msedge` with the installed Edge). First run is slow, so pre-fetch
   with `npx -y @playwright/mcp --help`. Aura loads OpenCode config through its own `XDG_CONFIG_HOME`,
   so the MCP entry would go into Aura's generated config, not `~/.config/opencode/`. Not tested here.
5. **Built-in web tools.** OpenCode has `webfetch` (one URL to markdown/text/HTML, permission checked
   against the URL) and `websearch` (provider-based). Source: https://opencode.ai/docs/tools/

## Comparison with Aura

Aura's `src/aura/tools/web_search.py` calls the Tavily API (key `TAVILY_API_KEY`), returns up to 5
results with an answer, optional raw content, and a recency filter. There is no separate fetch tool in
`src/aura/tools`.

| | Aura web_search (Tavily) | OpenCode webfetch/websearch | Browser (Playwright MCP or desktop) |
|---|---|---|---|
| Who calls it | Aura's own agents | OpenCode coding agents | OpenCode coding agents |
| JavaScript pages | no | no | yes |
| Logins, clicks, forms | no | no | yes |
| Cost / risk | low, API key | low | high: heavy, prompt injection from pages, can act on signed-in sessions |
| Fits Aura's gating | yes, her tools | permission by URL | needs explicit deny/allow and workspace policy |

Browser use matters only for delegated work that must test a running web page or read JS-only sites.
Aura's own research is already covered by web_search; a browser adds risk without helping that.

## Upgrade notes (v2.3.2 to v2.4.x), for reference

From the v2.4.0 notes (v2.4.1 lists none): `experimental_image_generate` renamed `generate_image`
(saved always-allow approvals not carried over); plugins on `@latest` or ranges auto-update; Copilot no
longer reads `GITHUB_TOKEN`; MCP servers without `protocol` try the newest protocol first (set
`protocol: "legacy"` if one misbehaves); Code Mode paths `session_rename`/`session_move` renamed to
`session.rename`/`.move`; SDK plugins load in the background so model/provider/websearch lists can be
empty right after startup (poll or wait for `*.updated`); assistant parts stored as rows
(`experimental.part_rows: false` restores the old way); TUI theme and OpenTUI changes (not relevant
to a headless server). The first one to check against Aura: the `agents` config patch, the saved
openapi spec, and `OpenCodeClient` endpoints would all need re-verifying against a v2.4 spec, and the
managed process currently refuses another major version only (so 2.4 passes that check).

## Recommendation

**Wait; do not upgrade the pin for this.** If Mai wants browser use now, enable Playwright MCP
in v2.3.2 in Aura's own generated config, headless, for one agent only (the coder), after a short
trial on the real binary. The built-in browser is a desktop-app feature and does not obviously help
a headless `opencode serve`. Revisit after v2.4.x has run a few weeks and a v2.4 OpenAPI file has been
diffed against the saved v2.3.2 one (a separate card, not this one).

## FU-10 (2026-12-10): pin moved to v2.5.1, browser enabled through Playwright MCP

Mai decided to upgrade instead of waiting. Done in code; nothing installed or run (the OpenCode
binary is not on PATH for Aura and `AURA_OPENCODE_COMMAND` is empty), so the live steps are in
FOR_MAI.md, Check list.

**Version.** v2.5.1 (released 2026-12-09) is the latest stable `v2.*` release on
github.com/anomalyco/opencode (sst/opencode redirects there). The `cli-rs-v0.1.0-preview.*` tags are
prereleases of a different CLI and were ignored. Same major, so the major check did not need a
deliberate change; the check now also refuses versions older than the pin, because Aura's generated
config uses keys added after v2.3.2.

**Spec.** `docs/opencode/openapi-v2.5.1.json` is `packages/protocol/openapi.json` from the v2.5.1 tag
(the project publishes it). It is the same API as a running server's document: the repo file at tag
v2.3.2 has exactly the same paths as the saved, server-fetched `openapi-v2.3.2.json`; only generated
schema names differ (hash suffixes). Diff v2.3.2 -> v2.5.1 (repo files): 1 path removed
(`/api/experimental/blob/{id}`), 30 experimental paths added (including
`/api/experimental/browser/tunnel`, the desktop browser attachment), no endpoint Aura uses changed
its request. Additive response changes only: prompt gains a 502 `SkillLoadError`, assistant tool parts
gain `data`, `Agent.Info` gains `instructions`, a new event `session.tool.durable` (Aura maps it to kind
"tool"; it has no `error`, so it never counts as a failure). `POST /api/session` now documents that
`location` is ignored when `parentID` is set, and a child's report reaches the parent as a
`<background-result kind="subagent">` message (was `<subagent>`; Aura does not parse either).

**Built-in browser: desktop only.** `packages/plugin-browser/README.md` (v2.5.1): the `browser` Code
Mode tools and skill are "hidden until a desktop browser attaches to the session"; Chromium runs on
the desktop. Aura's headless `opencode serve` has no desktop attached, so it cannot use it. Aura's
config denies `browser` globally and per agent, so a desktop that ever attached to Aura's server could
not hand every agent Mai's signed-in tabs (an attached session lists it to every agent, with no
per-call prompt).

**What Aura's generated config now has** (`src/aura/connections/opencode_agents.py`, written to
`<Aura>/opencode-config/opencode/opencode.jsonc`, never `~/.config/opencode/`):
- `mcp.servers.playwright`: `{"type": "local", "command": ["npx","-y","@playwright/mcp@0.0.86","--headless","--isolated"], "codemode": false, "protocol": "legacy"}`.
  Version pinned (not `@latest`); `--isolated` keeps the profile in memory (no saved sign-ins);
  `codemode: false` makes every tool call its own permission request; `protocol: "legacy"` keeps the
  v2.3.2 handshake (v2.4 changed the default to `auto`). Settings: `AURA_OPENCODE_BROWSER_ENABLED`
  (default true; false drops the entry) and `AURA_OPENCODE_BROWSER_COMMAND` (JSON list; add
  `"--browser","msedge"` if Chrome is not installed, Playwright's default channel is Chrome).
- Global `permissions`: deny `browser`, deny `playwright_*` (MCP actions are `<server>_<tool>`).
  Agent rules come after global ones and the last match wins: aura-build ends with
  `playwright_* ask`; aura-explore, aura-review and aura-lead end with `playwright_* deny`. All
  other agent rules are unchanged.
- An `ask` goes to Aura's policy like any other request; `policy.risk_for_action` maps `playwright_*`
  to `send` (the webfetch class): owner = ask (a decision for Mai), trusted/guest = deny, unless the
  policy table is changed.
- `automations: false`: v2.4 lets agents schedule prompts and shell commands that would run outside
  Aura's delegation control.

**Breaking changes v2.3.2 -> v2.5.1 and how each was handled**
| Change | Handling |
|---|---|
| MCP servers without `protocol` probe the newest protocol first (2.4.0) | `protocol: "legacy"` on the Playwright entry |
| SDK plugins load in the background; lists can be empty right after start (2.4.0) | Aura already polls each agent until it answers; Aura reads no model/provider lists |
| `experimental_image_generate` -> `generate_image`, saved always-allow approvals lost (2.4.0) | Aura has no rule or saved approval for it |
| Code Mode paths `session_rename`/`session_move` renamed (2.4.0) | Not used |
| Assistant parts stored as rows (2.4.0) | Message API shape unchanged in the spec |
| Automations added (2.4.0) | Off in Aura's config |
| Shell result `outputPath` -> `fullOutputPath` (2.4.3) | Not read by Aura |
| Sending to an archived session unarchives it (2.4.2), reverted in 2.4.4 | No effect |
| `plugin.use` policy stricter (2.5.0) | Aura configures no plugins |
| `mcp_resilience` flag removed, MCP tools survive reconnects (2.4.5) | No flag used |

**Spec mismatches found in the client (present in v2.3.2 too; never seen because delegation never
ran live), fixed:** `pending_permissions` read a nested `data` inside each item (items are
`Permission.Request`); `result()` read `path`/`hunks` (FileDiff.Info is `file`, `additions`,
`deletions`), so changed files and line counts were always empty; `result().summary` and
`last_text()` treated assistant `content` as a string (it is a list of parts), so every summary was
empty, which made review verdicts and the code-node `FINAL REPORT` marker impossible to find; the
event stream sent an undocumented `follow=true` (dropped). The generated `provider` block put the
sluice body directly under `provider`, so OpenCode's V1 migration read `npm`, `name`, ... as provider
ids and `sluice/coder` did not exist; it is now `provider.sluice` (source: `normalize.ts`,
`migrateProviders`, v2.5.1). Aura's child env now drops `OPENCODE_CONFIG`, `OPENCODE_CONFIG_DIR` and
`OPENCODE_CONFIG_CONTENT`, which would make OpenCode read another config than Aura's.
