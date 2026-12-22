# Aura engineering review

Reviewed on 22 December 2026 against Aurari branch `overnight-wave-0-1`, starting at `224844c`. This is a repository and test review. No live conversations, provider credentials, private database, remote integrations or actual MetaHuman assets were used.

## Findings to address next

| Priority | Observed behavior and impact | Recommended change and acceptance test |
| --- | --- | --- |
| High | In `src/aura/api/routes/chat.py`, streamed persistence catches database errors and returns normally. The generator can send `[DONE]` even when the exchange was lost. Message creation and the read-modify-write count are separate operations. | Give each exchange a stable ID. Commit the pair and an atomic count increment together. Emit an explicit save failure event. Simulate a failure after the first insert and two simultaneous turns. Verify no partial or duplicate turns. |
| High | `src/aura/executor/delegation.py` records `tests_passed=True` from a positive review on a goal-linked task. `engines/goal/evidence.py` accepts this as test evidence. Review approval does not establish that a command actually ran. | Store review approval and test execution separately. Require a recorded command, exit status and revision before granting test evidence. Test an approval that contains no test output. |
| High | The API assumes a trusted local operator. The shutdown handler in `main.py` and owner-facing inspector mutations have no application-wide identity check. The PowerShell launcher uses fixed local database credentials. | Keep services private. Require a launcher-issued session for owner routes and sockets, derive the role server-side, restrict allowed origins and provision per-install database credentials. Test missing and guest identities on a disposable instance. |
| High | `api/routes/school.py` can write and hot-load generated Python when explicitly enabled. The check is an AST filter and a pre-existing tool file can be replaced before ingestion succeeds. The feature defaults off. | Keep synthesis disabled pending a review-only staging flow. Require owner approval of the diff and isolated checks, reject collisions and preserve the last working version on errors. |
| Medium | `api/routes/cognition.py` reports success from a reflection stub. Experience logging leaves pattern extraction pending. The separate learning engine has its own extraction path. | Wire these endpoints to real jobs or return an explicit unavailable status. Verify that a reported job ID leads to observable work. |
| Medium | `frontend/src/services/auraApiService.ts` reads stream chunks as ordinary text. Backend exceptions can be delivered as assistant text, and raw exception details can reach the UI. | Define typed stream events for text, error, save status, metadata and completion. Test disconnection, malformed events and retries. |
| Medium | `frontend/src/store/index.ts` persists the chat slice. A fresh repository leaves browser storage and existing machine data untouched. | Scope persistence by user and mode. Provide clear-on-sign-out and a non-persistent private mode. Verify a second profile cannot see the previous profile's conversation. |
| Medium | `autonomy/budget.py` relies on the free-model list and usage returned by providers. A missing cost is still unknown. Positive daily ceilings are checked before work and are not an atomic reservation across parallel investigations. | Track unpriced calls separately, reserve against positive ceilings at dispatch and reconcile after each round. Test two simultaneous investigations with one remaining allowance. |
| Medium | The browser stage accepts an exported portrait. The chat surface currently drives cognitive state only. The controller computes a look-at result without routing it to a layer. | Follow [the portrait guide](../browser-portrait.md). Wire measured speech timing, gaze and emotion to the controller, then profile the real asset before choosing rendering changes. |
| Maintenance | The coordinator and chat page carry several independent responsibilities. Avatar fallback tests previously checked imports without mounting the stage. | Separate turn preparation, model generation and persistence behind interfaces. Add a mounted browser test for GLB success, WebGL failure, teardown and fallback. Gate changes on typecheck, frontend tests, backend tests and the MSVC launcher check. |

## Repairs included

| Card | Change | Regression coverage |
| --- | --- | --- |
| BH-05 | Work and merge exceptions now abort sessions and use the same cleanup path. Preserve the underlying error, WIP and the branch after a merge conflict. | Temporary Git worktrees with unavailable OpenCode, permission failure, unexpected errors, rejected merges and conflicts. |
| BH-06 | Kept and verified the pending verdict parser. The last valid standalone verdict line wins. Updated simulated reviewers to use the line format the prompt specifies. | Negated prose, echoed templates, missing verdicts, mixed verdicts and real delegation status transitions. |
| BH-07 | Normalize delegation goal IDs, validate optional tool arguments and persist a separate `task_graph.goal_ref`. The objective stays human-readable. | Embedded SurrealDB checks bare and qualified IDs, unknown IDs, autonomous graphs, and unrelated goals. |
| BH-08 | Count a gate refusal once, ignore allowed gate rows, reject stale pins and corrections, and write the replacement and its links in one transaction. | Inspector tests with a real schema check the denominator, duplicate corrections, supersession edges and inherited links. |
| BH-09 | Use the covered offset and a two-message fingerprint. Accept old hashes and bound the fallback after edits or trimming. | Repeated short replies, unchanged history, trimmed history, batching and conversation isolation. |
| BH-10 | Zero-spend investigations disable model switching on both local and hosted routes. Preserve reasoning-only usage. Failed research is recorded as partial. | Native and text calls, hosted fallback, paid fallback control and reasoning cost. |

Additional repairs remove a dead compiler block, restore the school settings import and learning error logger, fix asynchronous test doubles for a synchronous workspace lookup, include the missing Python package README, remove stale build output and an empty parent npm lockfile, and point Tauri at the tracked loading screen.

## Migration notes

- Restart the backend so `scripts/setup_tasks.surql` defines the optional graph field. Existing graphs without a reliable goal reference stay unlinked. Never infer goal identity from free text. Backfill only with verified plan metadata.
- The previous repository retains its history. The new repository starts with a single parentless snapshot of tracked source. This does not revoke secrets, remove old GitHub history or migrate local runtime data.
- The VRM generator was removed. The existing browser stage was already Three.js based. The current pipeline uses a private, optional GLB and preserves the spiral fallback. Historical notes may still mention VRM.

## Verification and limits

- The initial frontend had 19 TypeScript errors despite passing its tests. The corrected test fixtures, stage and build now pass type checking. Vitest runs 215 tests across 20 files.
- The initial production npm audit reported 17 affected packages, including two critical. Updated Next.js within major 15, updated Vitest and Vite, and pinned PostCSS and DOMPurify for their respective parents. A fresh audit of the final lockfile including development dependencies reported zero findings. Keep these overrides under review on future upgrades. This result applies to npm only.
- Headless Chrome rendered a synthetic GLB with a named facial target using software WebGL. Checked the rendered frame, unmount and remount, malformed asset fallback and simulated context loss. The real MetaHuman export, hardware acceleration and production frame rate remain unverified. The small message icons and graphics fallback use SVG.
- The Windows launcher passed a locked Cargo check under the installed MSVC developer environment. The default GNU build failed during Tauri resource processing. The launcher has no Rust unit tests. Signing, installer packaging and native tray behavior were outside the check.
- Python dependency consistency passed `pip check`. A focused Ruff check for undefined names and related runtime errors passed. This is not a full lint or dependency advisory review. The first backend test run stalled because the fake investigation route no longer passed the zero-spend guard. The fixture now uses a local model and bounded waits.
- A tracked-file scan checked common key formats and obvious runtime artifacts. It does not prove that the tree contains no private information. The historical notes and test examples include personal references. Keep the repository private.

### Final backend run

On Python 3.14.6, pytest collected 2,254 tests. **2,249 passed, 5 skipped, 298 warnings**, in 22 minutes 21 seconds. The skips were the real OpenCode startup test and four symlink checks in consult, policy and repo mapping. Repeat those checks in a symlink-capable environment with a configured OpenCode installation before relying on live workspace boundary behavior.

The warnings include deprecated coroutine detection and naive UTC datetimes. In particular, `src/aura/models/messages.py` calls `datetime.utcnow().timestamp()`. Calling `timestamp()` on a naive UTC datetime treats it as local time, shifting the event time on non-UTC machines. Use an aware UTC clock and add a non-UTC timestamp test. Replace `asyncio.iscoroutinefunction` in the tool executor with `inspect.iscoroutinefunction` before migrating Python versions.
