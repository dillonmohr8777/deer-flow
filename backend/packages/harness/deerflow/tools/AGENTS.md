### Tool System (`packages/harness/deerflow/tools/`)

`client_work_plan_access.py` holds the immutable host capability for the two
record-only `builtins/client_work_plan.py` tools. Only a matching authenticated
staff Max lead receives them; Gateway owns live authorization, validation, CAS
and actual-actor audit. Never derive this grant from messages or checkpoints,
fetch evidence references, or turn recorded completion into verified execution.
The read returns the host-stamped actor ID and a bounded page of current
same-client participants; an optional cursor carries no identity or scope
authority. Revoked saved people do not block authorized reads or repair, and
Gateway rechecks every submitted non-null participant before saving.

Hiring managers' tool ceilings come from stored agent configuration, using the
ratified seat's persisted identity rather than a caller's case/underscore alias,
never from the hire's requested tool groups. An explicit `tool_groups: null` (or
omitted field) is unrestricted within the configured organization tool catalog;
`[]` allows no tool groups. A `FileNotFoundError` permits that same unrestricted
fallback only when the authoritative agent store confirms no record exists.
Existing records with missing/invalid configs, load failures, malformed ceiling
values, and failed absence checks return an actionable hiring error before
`create_hire_atomic` or its announcement. Keep raw storage/config errors out of
tool output. Regressions in `tests/test_hire_tools.py` use disposable SQLite and
temporary config files; no live agent or ledger is required.

`conversation.py` supplies the optional `read_conversation` tool. Ordinary lead
assembly opts in only with a host reader; default, bootstrap, embedded and
subagent assembly withhold it. The tool requires the worker-owned
`__conversation_reader` capability and rejects subagents. Hosts enforce the
current run's explicit references and user permissions. Do not import Gateway
routers into the harness or recover this capability from persisted messages.
Reads use live visible history; expiry/deletion does not erase destination copies.
The Gateway sizes pages to the `CONVERSATION_TOOL_NAME` tool-output budget so
results stay inline. Cut messages carry a `message_seq`/`offset` continuation that
the same host reader serves; keep reading guidance separate from permission enforcement.

`wsl_diagnostics.py` exposes only true/false/uname selectors to an authenticated
Momo admin lead with the Gateway's per-run `RunContext.wsl_diagnostics` callback.
The worker strips forged callbacks from both config carriers and releases the
host reference at termination. Clients, staff, channels, bootstrap, subagents
and ordinary embedded callers receive no grant. The existing bridge flag,
thread ownership/permissions, durable request keys and attachment path remain
authoritative; tool results contain bounded status/receipt metadata, never host
paths or raw output. Regression: `tests/test_wsl_chat_entrypoint.py`.

Lead and bootstrap assembly pass the constructed `chat_model` to tool assembly.
The cloned `write_file` budget hint uses that instance's effective `max_tokens`,
including custom-agent and thinking-mode overrides; an absent cap omits the hint.
Only standalone tool discovery without a model falls back to the base profile.

`get_available_tools(groups, include_mcp, model_name, subagent_enabled)` assembles:

1. **Config-defined tools** - Resolved from `config.yaml` via `resolve_variable()`
2. **MCP tools** - From enabled MCP servers (lazy initialized, cached with resolved-path + content-signature invalidation)
3. **Built-in tools**:
   - `present_files` - Make output files visible to user (only `/mnt/user-data/outputs`); virtual paths use `resolve_runtime_user_id(runtime)` so validation resolves the same user-scoped outputs directory established by `ThreadDataMiddleware`
   - `ask_clarification` - Request clarification (intercepted by ClarificationMiddleware, which preserves text fallback and adds `artifact.human_input` for Web UI Human Input Cards). Beyond free text and single choice, the request-side v2 protocol supports `fields` (structured form card collecting several values at once; field types: text/textarea/number/select/multi_select/checkbox/date, validated and normalized server-side in the middleware — invalid entries are dropped, unknown types degrade to `text`; a standalone multi-select question is a one-field form). Replies stay on the v1 response protocol (`text`/`option`): the form card submits a readable text summary
   - `view_image` - Read image bytes for vision-capable models; live sandbox bytes win for the same sandbox generation, replacement-sandbox recovery uses only SHA-256-verified synchronized host bytes, and async tool invocation drains blocking reads before cancellation may release the sandbox lease
   - `setup_agent` - Bootstrap-only: persist a custom agent's `SOUL.md` and `config.yaml`. Re-bootstrapping preserves the owner's existing `display_name`. Bound only when `is_bootstrap=True`.
   - `update_agent` - Custom-agent-only: persist self-updates to the current agent's `SOUL.md` / `config.yaml` from inside a normal chat (partial update + atomic write). Bound when `agent_name` is set and `is_bootstrap=False`.
4. **Subagent tool** (if enabled):
   - `task` - Delegate to subagent (`prompt`, `subagent_type`, optional `acceptance_criteria`, and an optional model-visible `description` used only as a short progress label). Execution never depends on `description`; lifecycle display falls back to `prompt` when a provider omits it. Subagent reports are self-reports: the docstring directs the lead to expect `[rN]` receipt citations and verifiable handles while `verification.receipts_enabled` (and explicitly qualifies that disabled receipts mean no citations and no citation verdict), to read the delegation ledger's citation cross-check as execution evidence only, and to attach `acceptance_criteria` for objectively checkable outcomes (canonical forms `file:<path> exists|non-empty`, `file_written:<path>`, `tests_passed:<command>`); criteria are handed to the executor and appended to the subagent's task message as untrusted data (see `subagents/report_contract.py`).
     Polling safety timeouts carry the latest published tool receipts into the terminal task metadata before requesting background cancellation.
   - `batch_task`, `batch_status`, `cancel_batch` - Explicit durable batch submission/progress/cancellation. Added only while the startup SQL-backed batch submitter is installed; large results stay in the owner-scoped API/JSONL export rather than the lead context. Items accept optional `acceptance_criteria`; item queries and exports expose the separate `acceptance_verdict`. Progress counts describe execution, not acceptance; unmet and UNVERIFIED conditions never trigger automatic retries.
   - Direct `create_deerflow_agent` integrations receive cloned tools bound to their explicit `SubagentRuntime`. The bound `task` forwards that runtime's exact execution controller and optional caller-owned `AppConfig` into registry/model/tool resolution and `SubagentExecutor`; bound batch tools use the same config snapshot and resolve only that runtime's submitter before falling back to no other application's active worker. Keep the original tool name/schema unchanged so model contracts and user-tool deduplication remain stable.

The ordinary `task` boundary carries one narrow parent-loop middleware recorder into the isolated subagent runtime under separate loop-detection, tool-promotion, and tool-progress keys. It schedules only `record_middleware` calls back onto the loop that owns `RunJournal`, keeps an execution-local atomic promotion claim so parallel searches do not double-report one new schema, is fenced and drained once before `task` returns, and never exposes the journal or event store to the child loop. Durable batch tasks have no parent run journal and do not use this bridge.

`mcp_plugins=[]` skips global MCP config reads and cached/lazy discovery before
initialization; `None` and nonempty selections retain discovery and source-ID
filtering. A selected private assembly may pass its already loaded
`private_mcp_config`; that path narrows to selected private installations and
never initializes the public cache. Keep the no-discovery regression in
`test_capability_registry.py` and the cold Max selection check in
`test_momobot_private_brain.py`.

Scheduled-task runtime note:
- Scheduled background runs resolve to the `scheduled` interaction policy through trusted `context.non_interactive=true` and therefore exclude `ask_clarification` from the lead-agent tool list. The legacy `context.non_interactive=true` key remains accepted only for internally authenticated scheduler calls during migration; arbitrary HTTP/IM clients cannot set it.

Durable MCP task-management tools are added only while the process-local task submitter is installed. They expose bounded local task fields, including whether cancellation was requested, but never the remote handle. Cancellation records that request durably and returns immediately; the background service owns the remote call and retries. These remain ordinary business tools under an active skill's `allowed-tools` policy and must be declared explicitly.

**Community tools** (`packages/harness/deerflow/community/`): optional integrations, each in its own subpackage and wired through `config.yaml`. Documented examples:
- `tavily/` - Web search (5 results default) and web fetch (4KB limit); `web_search_with_backup_tool` falls back to `ddg_search`
- `sofya/` - Web search (5 results default, per-result content capped at 2000 chars) and web fetch (4KB limit)
- `jina_ai/` - Web fetch via Jina reader API with readability extraction
- `firecrawl/` - Web scraping via Firecrawl API
- `image_search/` - Image search via DuckDuckGo
- `aio_sandbox/` - Docker-based isolation (`AioSandboxProvider`)
- `browser_automation/` - Agentic browser control (stateful `navigate → observe → click/type` loop) via Playwright, distinct from the read-only `web_fetch`/`web_capture` tools. Tools: `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_get_text`, `browser_back`, `browser_screenshot`, `browser_close` (config `group: browser`). A process-local `BrowserSessionManager` owns one private, loop-affine Playwright event-loop thread (same pattern as the BoxLite provider) so a per-thread browser session survives across turns regardless of the caller's loop (Gateway / TUI / test). Each action returns a fresh page snapshot whose interactive elements are addressed by a stable numeric `[ref]` index (stamped as `data-df-ref` during snapshot), so the model acts on what it just observed instead of holding stale handles or guessing selectors. URLs are SSRF-screened via the shared `validate_public_http_url` (opt-out `allow_private_addresses` only for intentional internal targets). CDP attachment cannot install the request guard on an existing Chrome context, so `cdp_url` fails closed unless the operator explicitly sets `allow_unguarded_cdp: true` for a trusted local browser. Browser REST/Live access also requires an exact non-NULL thread owner, rather than the general legacy shared-thread policy, because retained pages may contain authenticated state. Session admission is a hard `max_sessions` cap: pinned Live/operation sessions are never evicted, and a new thread is rejected when no unpinned session can be closed; one Live viewer owns a session at a time. Optional dependency: `cd backend && uv sync --extra browser && uv run playwright install chromium`; `scripts/detect_uv_extras.py` preserves the extra when `config.yaml` enables `browser_navigate`, and Gateway startup fails fast if configured browser control cannot import Playwright. Tests: `tests/test_browser_automation.py` (mocked tools + a real-Chromium integration test guarded by `importorskip`); `tests/manual_browser_live_check.py` is a manual DeepSeek-driven end-to-end check (not collected by pytest).
  Live UI input dispatch is kept independent from JPEG capture: non-move actions start a rate-limited background refresh loop, so pointer, wheel, or keyboard input stays responsive while continuous gestures still produce frames throughout the interaction.

Additional providers also live here (`boxlite`, `brave`, `browserless`, `crawl4ai`, `ddg_search`, `e2b_sandbox`, `exa`, `fastcrw`, `groundroute`, `infoquest`, `searxng`, `serper`, `serply`, `sofya`, `tencent_wsa`, `tenki`); see each subpackage for specifics. `ddg_search` and `image_search` both search through `community/search_failure.py::run_ddgs`: "No results found" is allowed only when an engine's own page says so and no engine failed, and everything else returns `search_failed_result` with the cause kept in the server log (`tests/test_search_failure.py`). `tencent_wsa` uses Tencent Cloud Web Search's service API key endpoint (`TENCENTCLOUD_WSA_APIKEY`), not Tencent Cloud SecretId/SecretKey signing. Its `max_results` is capped at 50; requests above 10 use Tencent's optional `Cnt` parameter, which needs a Tencent Cloud plan that supports it. E2B bootstrap is required. If it fails, the provider kills and closes the unusable remote sandbox. New sandbox creation raises an error. Warm-pool reclaim and remote discovery discard the sandbox and continue acquisition. E2B mounts remain optional.

E2B output sync records remote file versions and actual host file metadata in a thread-local manifest. The manifest binds to the remote sandbox ID. A complete output listing removes entries for deleted files. This avoids repeat downloads when the host filesystem rounds modification times. A single release-time sync pass is bounded by aggregate ceilings (`_MAX_SYNC_TOTAL_BYTES`, `_MAX_SYNC_FILES`, `_SYNC_DEADLINE_SECONDS`) on top of the per-file `_MAX_DOWNLOAD_SIZE` cap, so a pathological outputs tree cannot make release download unboundedly; a truncated pass logs what it dropped and leaves the manifest un-pruned (only entries observed in that pass are reconciled), so files it never reached are retried on the next release rather than being forgotten.

**ACP agent tools**:
- `invoke_acp_agent` - Invokes external ACP-compatible agents from `config.yaml`
- ACP launchers must be real ACP adapters. The standard `codex` CLI is not ACP-compatible by itself; configure a wrapper such as `npx -y @zed-industries/codex-acp` or an installed `codex-acp` binary
- MiniMax Code speaks ACP directly: configure `command: mcode` with `args: ["acp"]`. It receives DeerFlow's enabled MCP servers and uses the per-thread ACP workspace; the Gateway process must have an authenticated `mcode` executable on `PATH`
- ACP results collect only `agent_message_chunk` text. Thought chunks remain internal and must not be concatenated into the tool result
- Missing ACP executables now return an actionable error message instead of a raw `[Errno 2]`
- Each ACP agent uses a per-thread workspace at `{base_dir}/users/{user_id}/threads/{thread_id}/acp-workspace/`. The workspace is accessible to the lead agent via the virtual path `/mnt/acp-workspace/` (read-only). In docker sandbox mode, the directory is volume-mounted into the container at `/mnt/acp-workspace` (read-only); in local sandbox mode, path translation is handled by `tools.py`

Ordinary `task` results forward bounded `artifact.knowledge_sources` records
from captured child tool messages only when the final/partial report cites those
opaque source links. This preserves retrieval evidence across the delegation
boundary without placing provider IDs in model-visible text. Never reconstruct
source records from the child's prose or replace them with fresh provider reads.

# Private Agent Room

`agent_room_read` and `agent_room_post` retain the standby room handoff
contract. Auto-exposure is controlled by `private_workspace.enabled` even
when configured tool groups are empty, so `tool_groups=[]` alone is not a
no-tool worker guarantee. Every invocation independently resolves the
authenticated actor and an enabled system-admin account; never use a shared
storage user or accept owner identity as a tool argument. Missing/error
resolution fails before storage. Agent posts remain attributed progress,
not authorization or independent acceptance. The host owns the existing
database lifecycle; these tools do not import gateway code or create another
queue. Tests: `test_agent_room_preservation.py`.

`approved_agency_phase` is config-group opt-in and operator-disabled without a
digest-pinned fixed manifest. Only fixed cycle/phase identifiers are model
arguments. It loads complete approved sources server-side, reuses the native
batch permission boundary and securely persists exact native results before
reviewer handoff. Tool receipts never accept outputs. Give only the dedicated
coordinator the group/owner ceiling; children retain an empty tool allowlist.

### Optional offline Momentum SDK review

`__momentum_sdk_reviewer` is a server-owned run-scoped capability, carried only
through `RunContext` and injected/cleaned by the worker. It is stripped from
caller context/configurable. The offline factory is operator-only, defaults off,
and is not wired into public HTTP admission. Lead tool assembly requires the
capability and explicit `momentum_sdk` group; default/subagent paths deny it.
The tool checks scope and exact canonical identity, then delegates to an isolated
ScriptedModel-only SDK worker. No SDK dependency, global tracing setup, canonical
write, provider grant, or automatic production activation belongs in the Gateway.
See `examples/momentum-sdk-review/README.md` and `test_momentum_sdk_bridge.py`.
