# AGENTS.md

## Project Overview

The backend runs a LangGraph-based super agent with sandbox execution, persistent memory, subagent delegation, and extensible tools in isolated per-thread environments.

**Architecture**:
- **Gateway API** (port 8001): REST API plus embedded LangGraph-compatible agent runtime
- **Frontend** (port 3000): Next.js web interface
- **Nginx** (port 2026): Unified reverse proxy entry point
- **Provisioner** (port 8002, optional in Docker dev): Started only when sandbox is configured for provisioner/Kubernetes mode

**Runtime**:
- Gateway hosts the embedded agent runtime for dev and production through `RunManager`, `run_agent()` and `StreamBridge`; Nginx maps `/api/langgraph/*` to native Gateway `/api/*`.
- Preserve provider correlation IDs separately from server execution IDs, owner-scoped durable queues, lease fencing, event namespaces and single-instance defaults. Shared scheduling requires its existing Postgres/heartbeat/event-store gates.
- Before changing streaming, subagent lifecycle, scheduled dispatch, MCP task delivery or mounted extensions, read the complete [runtime invariants](docs/RUNTIME_INVARIANTS.md). These retain the original contracts, failure behavior and associated regression tests.

**Project Structure**:
```
deer-flow/
├── Makefile                    # Root commands (check, install, dev, stop)
├── config.yaml                 # Main application configuration
├── extensions_config.json      # MCP servers and skills configuration
├── backend/                    # Backend application (this directory)
│   ├── Makefile               # Backend-only commands (dev, gateway, lint)
│   ├── langgraph.json         # LangGraph Studio graph configuration
│   ├── packages/
│   │   ├── extension-api/     # public, host-independent extension contracts (import: deerflow_extension_api.*)
│   │   └── harness/           # deerflow-harness package (import: deerflow.*)
│   │       ├── pyproject.toml
│   │       └── deerflow/
│   │           ├── agents/            # LangGraph agent system
│   │           │   ├── lead_agent/    # Main agent (factory + system prompt)
│   │           │   ├── middlewares/   # middleware components (see Middleware Chain section)
│   │           │   ├── memory/        # Memory extraction, queue, prompts
│   │           │   └── thread_state.py # ThreadState schema
│   │           ├── sandbox/           # Sandbox execution system
│   │           │   ├── local/         # Local filesystem provider
│   │           │   ├── sandbox.py     # Abstract Sandbox interface
│   │           │   ├── tools.py       # bash, ls, read/write/str_replace
│   │           │   └── middleware.py  # Sandbox lifecycle management
│   │           ├── subagents/         # Subagent delegation system
│   │           │   ├── builtins/      # general-purpose, bash agents
│   │           │   ├── executor.py    # Background execution engine
│   │           │   └── registry.py    # Agent registry
│   │           ├── tools/builtins/    # Built-in tools (present_files, ask_clarification, view_image, review_skill_package, verify_claims)
│   │           ├── mcp/               # MCP integration (tools, cache, client)
│   │           ├── integrations/      # Managed first-party integration installers (e.g. Lark CLI skill pack)
│   │           ├── extensions/        # Python plugin loader, registry, placement, and isolation
│   │           ├── models/            # Model factory with thinking/vision support
│   │           ├── skills/            # Skills discovery, loading, parsing
│   │           ├── config/            # Configuration system (app, model, sandbox, tool, etc.)
│   │           ├── community/         # Community tools (search/fetch/scrape, image search, AIO sandbox)
│   │           ├── reflection/        # Dynamic module loading (resolve_variable, resolve_class)
│   │           ├── utils/             # Utilities (network, readability)
│   │           └── client.py          # Embedded Python client (DeerFlowClient)
│   ├── app/                   # Application layer (import: app.*)
│   │   ├── gateway/           # FastAPI Gateway API
│   │   │   ├── app.py         # FastAPI application
│   │   │   └── routers/       # FastAPI route modules (models, mcp, memory, skills, uploads, threads, artifacts, agents, suggestions, channels)
│   │   └── channels/          # IM platform integrations
│   ├── scripts/benchmark/       # Standalone reproducible backend benchmarks
│   ├── tests/                 # Test suite
│   └── docs/                  # Documentation
├── frontend/                   # Next.js frontend application
└── skills/                     # Agent skills directory
    ├── public/                # Public skills (committed)
    └── custom/                # Custom skills (gitignored)
```

ATX outline closing markers use a linear suffix scan; do not use unanchored
whitespace regex searches on unbounded uploaded headings. The long-heading
regression exercises the production extractor under a generous process deadline.

## Important Development Guidelines

### Documentation Update Policy
Every code change must keep docs accurate and current: update `README.md` for
user-facing behavior and the relevant `AGENTS.md` for development changes.
`CLAUDE.md` imports `AGENTS.md`; do not edit the shim.

### Backend Benchmarks

`scripts/benchmark/context_snapshot/`: explicit `run-live` needs provider env
vars; `summarize` and pytest are offline. See its README for the protocol.

Benchmarks in `scripts/benchmark/` must be standalone and reproducible. Import
production functions; never duplicate them or introduce an alternative runtime.

- Pin every external dataset by immutable revision and SHA-256. Callers provide
  the local dataset path; evaluation commands must not silently download data.
- Never commit upstream dataset text, credentials, complete provider requests,
  or response headers. Committed manifests may contain stable IDs and source
  locators. Synthetic cases must identify themselves as synthetic.
- Read provider credentials and endpoints from named environment variables.
  Version model IDs, inference parameters, prompts, retry rules, clocks, and
  random seeds in the evaluation config.
- Public raw results may contain case IDs, policy decisions, model hypotheses,
  grades, and non-secret response metadata. Keep dataset questions, reference
  answers, memory content, and full provider payloads in ignored local run
  directories.
- Use fixed clocks and deterministic ordering for offline selection. Results
  must record the config, manifest, prompt, dataset, and git revisions used.

`scripts/benchmark/deermem_eviction/` evaluates the production
`select_facts_for_capacity()` implementation used by DeerMem. It compares only
the historical `confidence` policy and PR #4789's opt-in `hybrid-v1`; do not add
another eviction strategy to this evaluation. Run its offline checks from
`backend/`:

```bash
PYTHONPATH=. uv run python -m scripts.benchmark.deermem_eviction validate-contracts
PYTHONPATH=. uv run python -m scripts.benchmark.deermem_eviction validate --dataset "$LONGMEMEVAL_ORACLE_PATH"
PYTHONPATH=. uv run python -m scripts.benchmark.deermem_eviction run-policy \
  --dataset "$LONGMEMEVAL_ORACLE_PATH" \
  --output-dir /tmp/deermem-eviction-policy-run
PYTHONPATH=. uv run pytest tests/test_bench_deermem_eviction_*.py -q
```

The offline test suite must not require network access, provider credentials,
or the LongMemEval dataset. Small LongMemEval-shaped fixtures must be synthetic
and generated by tests.

`scripts/benchmark/concurrency/` measures multi-process contention on the
`users` table (N separate OS processes, not asyncio tasks) for SQLite vs
Postgres -- the scenario `CONFIGURATION.md` requires Postgres for. `worker.py`
connects directly via SQLAlchemy (skipping the ~8.5s Alembic bootstrap the
orchestrator already ran once) and mirrors the app's per-connection SQLite
PRAGMAs; `run_concurrency_bench.py` seeds a disposable per-run Postgres schema,
synchronises workers on a READY/GO barrier before timing, and exits non-zero on
any crash, short op count, or `errors > 0`. Postgres runs need a throwaway
database via `--pg-url`; nothing here touches `public`. Run from `backend/`:

```bash
uv run python scripts/benchmark/concurrency/run_concurrency_bench.py \
  --backend sqlite --workers 2,4,8,16 --ops-per-worker 50 --read-ratio 0.7
uv run pytest tests/test_bench_concurrency.py tests/test_bench_worker.py -q
```

## Commands

**Root directory** (for full application):
```bash
make check      # Check system requirements
make install    # Install all dependencies (frontend + backend)
make extension-install SOURCE=...  # Install and enable a trusted Python extension
make extension-upgrade SOURCE=...  # Replace an installed extension and keep its config
make extension-list                # List configured Python extensions
make extension-enable NAME=...     # Enable an installed extension
make extension-disable NAME=...    # Disable an extension without uninstalling it
make extension-remove NAME=...     # Remove a managed extension
make detect-thread-boundaries  # Inventory backend executor/thread/event-loop boundaries
make dev        # Start all services (Gateway + Frontend + Nginx), with config.yaml preflight
make start      # Start production services locally
make stop       # Stop all services
```

**Backend directory** (for backend development only):
```bash
make install            # Install backend dependencies
make dev                # Gateway API, reload (port 8001)
make gateway            # Gateway API only (port 8001)
make test               # offline tests (no live/blocking-io)
make test-live          # live tests (real APIs)
make test-blocking-io   # strict Blockbuster gate on tests/blocking_io/
make test-shard SPLITS=4 GROUP=2  # one duration-aware shard
make test-shard-durations  # refresh baseline
make lint               # ruff lint
make format             # ruff format
make migrate-rev MSG="..."  # Autogenerate a new alembic revision (see Schema Migrations section)
```

The backend `make dev` target pre-creates and excludes `DEER_FLOW_HOME`
(default: `backend/.deer-flow`) and `backend/sandbox` from Uvicorn's reload
watcher. Do not replace it with a bare `uvicorn --reload`: agent tasks write
Python and other runtime files below `DEER_FLOW_HOME`, which would otherwise
restart the Gateway during an active run.

More specific `AGENTS.md` files in backend code directories contain the subsystem sections split from this file. Follow the nearest file in the directory tree.

## Architecture

### Harness / App Split

Two layers with a strict dependency direction (enforced in CI by `tests/test_harness_boundary.py`):
- **Harness** (`packages/harness/deerflow/`, `deerflow.*`): publishable agent framework (`deerflow-harness` — orchestration, tools, sandbox, models, MCP, skills, config). **Never imports `app.*`.**
- **App** (`app/`, `app.*`): Gateway API and IM channels (Feishu, Slack, Telegram, DingTalk). Allowed to import `deerflow.*`.

Package import hygiene: the `deerflow.agents` and `deerflow.subagents` package
roots expose heavyweight graph/executor entrypoints lazily. The
`deerflow.agents:make_lead_agent` LangGraph Server entrypoint is a concrete thin
module-level function because the server resolves graph factories directly from
the module dictionary; the wrapper keeps the lead-agent and skill-cache imports
inside the function so importing the package remains lightweight. Internal
modules that only need lightweight types, config, or registries should import
the concrete submodule instead of adding eager package-root imports that pull in
the tool graph or subagent executor during state/schema imports.

`ThreadMetaStore.search()` keeps JSON filter semantics identical across memory,
SQLite, and PostgreSQL: missing differs from null, bool differs from int, and
float filters accept integer or real JSON numbers through `json_value_matches`.

### Gateway Run-Context Trust Boundary

Gate server-owned run context on both client feeds (`body.context` and
`body.config`): `merge_run_context_overrides` admits it only for `internal=True`,
while `strip_internal_context_keys` scrubs both destinations. Treat
`disable_clarification` like `non_interactive`. Before run/state writes,
`_normalize_input_messages` rejects canonical external system/developer roles;
only `AUTH_SOURCE_INTERNAL` run input may retain them.

### MomoBot Max client defaults

Optional operator config `momobot_max.client_default_agents` maps an authenticated
contact's client key to a default custom workspace agent. It applies only when
both run-context carriers omit `agent_name` or set it to null; explicit names
(including empty strings) keep the existing selection semantics. Defaults follow
the stable authenticated client-key order, then the existing dedicated-workspace,
Max-unlock, own-bucket, client-tag and model gates. An undiscovered default falls
back to built-in `momobot-max`. The existing workspace-agent ceiling is unchanged:
nine-tool intersection, no MCP, skills, self-update, memory or knowledge. Staff
and unmapped clients keep their current behavior. This adds no guidance budget;
custom SOUL and client profile guidance still consume the existing prompt budget
and require owner content review before release.

### Momentum-internal surfaces (team board, AI Academy)

`/api/team` (staff channels, members) and `/api/academy` (curriculum plus
per-person progress) share one gate, `app/gateway/momentum_internal.py`:
`config.momentum_internal.enabled`, the active organization's slug in
`config.momentum_internal.organization_slugs` (the agency's own workspace, never
a client's), **and** the caller's role there in `owner`/`admin`/`member`.
Anything else (a client workspace on the same instance, even its owner; a
`client` role; no organization; the feature left off) gets 404, never 403. Team channels live in their own
`team_channels`/`team_messages` tables, not `board_threads`: the Momo Board
router skips its per-client check when a thread has no `client_id`, so staff
chatter must never share those tables. Message authors are always the caller.
Only owners/admins create channels (denials audited as `team.channel.create`).
The curriculum is code (`app/gateway/academy_content.py`); lesson ids are stable
keys for `academy_progress` rows, so never reuse or rename an id. Migration
`0039_team_board_academy` adds all three tables. `/api/features` exposes the
same predicate per caller as `momentum_internal.enabled`.

### Fleet template acceptance prompts

`deerflow.fleet.FleetTemplate.render_soul()` performs literal `{client_name}`
substitution in the SOUL body and in each manifest `acceptance_criteria` entry,
then appends a short evidence checklist. The prompt preserves unmet criteria as
`UNVERIFIED` and permits repair only within the authorized scope and budget.
This is propagation into the stamped agent instructions; it does not change
scheduled-task or subagent completion statuses or create an acceptance gate.

## Development Workflow

### Test-Driven Development (TDD) — MANDATORY

Every feature or bug fix requires unit tests in `backend/tests/test_<feature>.py`. Run `make test` and `make test-blocking-io` before and after changes (single file: `PYTHONPATH=. uv run pytest tests/test_<feature>.py -v`; live tests opt-in via `make test-live` / `DEER_FLOW_RUN_LIVE_TESTS=1`). Prefer pure unit tests with no external dependencies; guard POSIX-only markers with `os.name`; add `sys.modules` mocks in `tests/conftest.py` for circular imports.

Jina logging tests use dummy keys (`tests/test_jina_client.py`).
Jina/Browserless/InfoQuest resolve URLs without rebuilding HTML.
InfoQuest connect/read timeout is 30s, separate from crawl timeouts (`tests/test_infoquest_http_timeout.py`).

### Running the Full Application

Run `make dev` from the repo root to start all services at `http://localhost:2026`.

**All startup modes:**

| | **Local Foreground** | **Local Daemon** | **Docker Dev** | **Docker Prod** |
|---|---|---|---|---|
| **Dev** | `./scripts/serve.sh --dev`<br/>`make dev` | `./scripts/serve.sh --dev --daemon`<br/>`make dev-daemon` | `./scripts/docker.sh start`<br/>`make docker-start` | — |
| **Prod** | `./scripts/serve.sh --prod`<br/>`make start` | `./scripts/serve.sh --prod --daemon`<br/>`make start-daemon` | — | `./scripts/deploy.sh`<br/>`make up` |

| Action | Local | Docker Dev | Docker Prod |
|---|---|---|---|
| **Stop** | `./scripts/serve.sh --stop`<br/>`make stop` | `./scripts/docker.sh stop`<br/>`make docker-stop` | `./scripts/deploy.sh down`<br/>`make down` |
| **Restart** | `./scripts/serve.sh --restart [flags]` | `./scripts/docker.sh restart` | — |

**Nginx routing**:
- `/api/langgraph/*` → Gateway embedded runtime (8001), rewritten to `/api/*`
- `/api/*` (other) → Gateway API (8001)
- `/` (non-API) → Frontend (3000)

### Running Backend Separately & Frontend Env

Run `make gateway` from `backend/` for direct Gateway access (`http://localhost:8001`). Frontend defaults route through nginx (`NEXT_PUBLIC_LANGGRAPH_BASE_URL=/api/langgraph`, `NEXT_PUBLIC_BACKEND_BASE_URL=""`).

## Key Features

### Web Search Recency

DDG, Brave, Tavily, SearXNG, and Sofya `web_search` share optional
`time_range=day|week|month|year`; omission preserves request shape. DDG maps to
`d|w|m|y`, Brave to `pd|pw|pm|py`, Tavily/SearXNG pass values unchanged, and
Sofya passes them unchanged as `freshness`.
For recency, DDGS 9.14.1 uses only enabled Brave, DuckDuckGo, and Yahoo engines
that honor `timelimit`: `auto`/`all` resolves to this set, incompatible configured
engines are removed, and an empty set falls back to it. Re-check on DDGS upgrades.

### Tavily Fetch

Title fallback: result URL, then request URL.

### File Upload

Outlines use ATX syntax (1–6 hashes, space/tab separator, ≤3 leading spaces), strip closing hashes and skip fenced code.
- Endpoint: `POST /api/threads/{thread_id}/uploads`
- Supports: PDF, PPT, Excel, Word documents (converted via `markitdown`)
- Rejects directories before copying to keep uploads all-or-nothing
- One conversion worker per request when called from an active event loop
- Upload storage, staging, executor and middleware caps: see [docs/UPLOADS_AND_VIEW_IMAGE.md](docs/UPLOADS_AND_VIEW_IMAGE.md).

See [docs/FILE_UPLOAD.md](docs/FILE_UPLOAD.md) for details.

### Plan Mode

`config.configurable.is_plan_mode=True` enables TodoList `write_todos` for
multi-step tasks: one `in_progress` task, real-time updates. See
[usage](docs/plan_mode_usage.md).

### Run Interaction Policy

Interaction-sensitive changes must follow [policy](docs/RUN_INTERACTION_POLICY.md).

### Cost Router

`cost_router` config (`deerflow/runtime/cost_router.py`) routes `context.task_class` to a model, refuses runs over a route's USD cap or on an unpriced model, and always blocks the denylist (`meta/muse-*`). Spend: `GET /api/cost-router/spend`. `GET /api/command-center/board` (admin) feeds the Live Board: admission ledger, `DEER_FLOW_HOME/agency-evals`, lobby notes (`MOMO_LOBBY_NOTES_DIR`). Missing source: `available: false`, never 0.

### Context Summarization

Automatic conversation summarization when approaching token limits:
- Configured in `config.yaml` under `summarization` key
- Trigger types: tokens, messages, or fraction of max input
- Keeps recent messages while summarizing older ones
- Manual compaction uses `POST /api/threads/{id}/compact`, reuses the same
  `DeerFlowSummarizationMiddleware`, writes a new checkpoint with updated
  `messages` and `summary_text`, and bumps only those channel versions.
  The route uses the shared `reserve_checkpoint_write()` boundary (also used by
  manual state updates). Its short-lived `checkpoint_write` thread operation
  shares the durable active-thread uniqueness constraint with run admission,
  preventing either worker-local or cross-worker checkpoint-write races.

See [docs/summarization.md](docs/summarization.md) for details.

### Vision Support

For models with `supports_vision: true`:
- `ViewImageMiddleware` processes images in conversation
- `view_image_tool` added to agent's toolset
- `view_image` injects a hidden, server-marked message inside `wrap_model_call`; details in [docs/UPLOADS_AND_VIEW_IMAGE.md](docs/UPLOADS_AND_VIEW_IMAGE.md).

## Code Style

- Uses `ruff` for linting and formatting
- Line length: 240 characters
- Python 3.12+ with type hints
- Double quotes, space indentation

## Documentation

See `docs/` directory for detailed documentation:
- [CONFIGURATION.md](docs/CONFIGURATION.md) - Configuration options
- [ARCHITECTURE.md](docs/ARCHITECTURE.md) - Architecture details
- [API.md](docs/API.md) - API reference
- [SETUP.md](docs/SETUP.md) - Setup guide
- [FILE_UPLOAD.md](docs/FILE_UPLOAD.md) - File upload feature
- [PATH_EXAMPLES.md](docs/PATH_EXAMPLES.md) - Path types and usage
- [summarization.md](docs/summarization.md) - Context summarization
- [plan_mode_usage.md](docs/plan_mode_usage.md) - Plan mode with TodoList
- [ACCOUNT_MANAGER_DASHBOARD.md](docs/ACCOUNT_MANAGER_DASHBOARD.md) - Account manager dashboard and the one client-scoped report route (`/api/client-reports/{client_id}/summary`)
- Agency workflow templates (`deerflow/scheduler/workflow_templates.py`) are data only, with no client data. `backend/scripts/seed_scheduled_workflows.py` creates them as paused tasks, idempotent by title, and never touches `scheduler.enabled`.

## Momo MCP server

`app/mcp_server/` serves a read-only MCP endpoint at `/api/momo-mcp` (PAT with `clients:read`, scoped to the caller's assigned clients) and a stdio bridge (`python -m app.mcp_server`). Keep it read-only: no write tools. The path is admitted in `_PAT_ROUTE_RULES` in `app/gateway/auth/pat.py`. See `docs/MOMO_MCP_SERVER.md`.

## Approvals inbox (`/api/approvals`)

Agents propose outbound actions with `propose_action`; nothing executes before an org owner/admin approves (one winning compare-and-set decision). Mandatory built-in MCP guards also file every Composio write/unknown call, including `composio-sean`, through actor-and-active-org-scoped `composio_tool_call` approvals. These use stable proposal IDs and a durable execution claim for at most one upstream attempt per action; uncertain completion remains approved/outcome_unknown without automatic replay. Proposals and edited approvals are fact-checked (contradicted claims are refused), and edits are recorded per client in `client_corrections`, whose last 10 entries `ClientCorrectionsMiddleware` injects. Detail: [docs/APPROVALS_INBOX.md](docs/APPROVALS_INBOX.md). Tests: `tests/test_approvals_inbox.py`, `tests/test_composio_approval_guard.py`, `tests/test_client_memory.py`.

The client portal (`/api/client-portal`) also admits an active non-client member
of a bound customer workspace when their `account_manager` assignment names the
bound active canonical client and belongs to that client's agency organization.
They may list/read requests, start internal work and save drafts; assignment
alone grants no approval or publication authority, which remains with that
workspace's owner/admin. Staff `GET /clients/{client_id}/context` projects only
that workspace's exact client identity, portal request summaries and a bounded
selected-request timeline, preserving source IDs, author kind, visibility and
timestamps. Raw client notes, private Brain, company history and sandbox file
grants are excluded; unavailable CRM, campaigns, goals, meetings and delivery
sources are explicit. `/work` uses that evidence instead of the first message
alone, keeps internal review/publication rules and proportional research, and
marks recommended actions separately from completed work. Staff context/work
requires active owner/admin membership or exact canonical-agency AM assignment
plus active staff membership. Every server-bound work-chat run admission
rechecks that authorization; caller context cannot grant it. Existing durable
work is reused on retry. See `docs/CLIENT_PORTAL.md`. Tests:
`tests/test_client_portal.py`.

## Fact checker (`verify_claims`)

Built-in tool backed by the pure module `deerflow/factcheck/core.py`: extracts numeric, date and named-source claims from an outbound draft and checks each against run evidence (successful tool outputs plus caller-supplied `evidence`). Verdicts: supported (with pointer), contradicted, unsupported, unverifiable. Gate: any contradicted -> `block`, any unsupported/unverifiable -> `flag`, else `pass`. Rules: missing data is never 0, "up/down X%" needs before/after values from one source, platform labels must match the evidence's source. Deterministic first; a model judge runs only for ambiguous claims and only when `use_model=true`. Integrators (e.g. approvals) call `verify_draft(draft, evidence).to_dict()` and refuse to enqueue when `gate == "block"`. Tests: `tests/test_factcheck.py`.

Migration pilot recovery must preserve later unrelated target writes and refuse changed migrated rows or missing write evidence. Keep read-only input/reject reconciliation and fresh-process resume checks in `test_momentum_migration_pilot.py`; see `docs/MIGRATION_PILOT.md`.

## Workspace Reports & Leads (`/api/reports`)

Staff-only, workspace-scoped reporting router (`app/gateway/routers/reports.py`) backed by `deerflow/reports/` (Plane 0 read-only connector adapters + strict schema invariants) and `deerflow/persistence/reports/` (tables created at runtime from `ReportsBase.metadata`; there is no Alembic revision for them). Every query scopes strictly by the server-resolved active `organization_id` and blocks `client` role callers (403). Verified lead totals are strict integers covering `form`, `call`, and `appointment` only (clicks/impressions/sessions are rejected with 422), and missing or unavailable lead feeds emit `None` totals with explicit `pending`/`unavailable` states rather than zero. Google Doc review attachments validate HTTPS `docs.google.com`/`drive.google.com` URLs and record audit events on create/update. Tests: `tests/test_reports_leads.py`.

## Client engagement record (`/api/engagements`)

One record per client (migration `0055_client_engagements`, table `client_engagements`): signed scope with deliverables tied to contract clauses, kickoff record and question list, promises derived from clauses and kickoff commitments, week-by-week plan, work log, next call and dashboard link. Code: `deerflow/persistence/engagements/` (`schema.py` is the cross-package JSON contract; `planning.py` is pure logic; `service.py` holds access, writes and the async `get_engagement_snapshot(client_id)` other packages import lazily) and `app/gateway/routers/engagements.py`. Access: workspace owner/admin, or the client's assigned `account_manager`/`contributor`; `client_contact` and the `client` role get 403, anything else 404. Agent tools (`deerflow/tools/builtins/engagement_tools.py`) ride the host-bound client work plan binding. Model-assisted steps are opt-in and fall back to deterministic logic. Details: `docs/ENGAGEMENTS.md`. Tests: `tests/test_engagements.py`.
