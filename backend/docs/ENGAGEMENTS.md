# Client engagement record

One record per client that ties the signed contract to the kickoff, the
promises made, the week-by-week plan and the work log. It answers "what did we
sign, what did we promise, what is planned this week, and what shipped".

- Table: `client_engagements` (migration `0055_client_engagements`, single head)
- Code: `deerflow/persistence/engagements/` and `app/gateway/routers/engagements.py`
- Tests: `tests/test_engagements.py`

Nothing here sends anything to a client. Every write is a staff action with an
`engagement.<op>` audit event.

## The snapshot (cross-package contract)

`GET /api/engagements/{client_id}` and
`deerflow.persistence.engagements.service.get_engagement_snapshot(client_id)`
return exactly this JSON (validated by `schema.EngagementSnapshot`; unknown
fields are rejected; never rename a field):

```json
{
  "client_id": "client-gamma",
  "signed_scope": {
    "reference": "SOW-0001",
    "signed": true,
    "deliverables": [
      {"id": "ads-mgmt", "clause": "2.1", "title": "Google Ads management", "cadence": "weekly", "due_week": 1}
    ]
  },
  "kickoff": {
    "reference": "KO-0001",
    "held_at": "2026-01-05T15:00:00Z",
    "account_manager": "Synthetic Account Manager",
    "objective": "More booked cleanings from search",
    "questions": [{"id": "q-objective", "text": "...", "answer": null}],
    "notes": "...",
    "expected_lead_events": ["form fill", "phone call"],
    "dependencies": ["Ads account access"],
    "out_of_scope_requests": ["Social media posting"]
  },
  "promises": [
    {"id": "c-ads-mgmt-w1", "text": "Google Ads management (week 1)", "source": "contract", "clause_ref": "2.1", "week": 1, "status": "open", "evidence": null, "deliverable_id": "ads-mgmt"}
  ],
  "week_plan": [
    {"week": 1, "starts_on": "2026-01-05", "items": [{"deliverable_id": "ads-mgmt", "title": "Google Ads management", "promise_ids": ["c-ads-mgmt-w1"]}]}
  ],
  "work_log": [
    {"week": 1, "deliverable_id": "ads-mgmt", "state": "next", "note": "", "evidence": null}
  ],
  "next_call": {"kind": "monthly_report", "at": null, "link": null},
  "dashboard_url": null
}
```

Rules the schema enforces:

| Field | Rule |
|---|---|
| `cadence` | `weekly`, `monthly` (every 4 weeks from `due_week`) or `once` |
| `due_week`, `week` | integers 1 to 26 |
| deliverable `id` | unique, `[A-Za-z0-9][A-Za-z0-9._:-]*`, at most 64 chars |
| `signed: true` | needs a non-empty `reference` |
| promise `source` | `contract` or `kickoff` |
| promise `deliverable_id` | optional key of the signed deliverable the promise belongs to (several deliverables can share one clause); `null` for a kickoff promise tied to none |
| promise `status` | `open`, `kept`, `at_risk`, `missed`; `kept` needs `evidence` |
| work log `state` | `shipped`, `blocked`, `next`; `shipped` needs `evidence` |
| `next_call.kind` | `monthly_report` or `check_in` |
| `held_at`, `next_call.at` | ISO-8601 or null (never guessed) |
| `starts_on` | `YYYY-MM-DD` |
| `next_call.link`, `dashboard_url` | `https://` or null |

Promise ids are stable so status and evidence survive re-derivation:

- `c-<deliverable_id>` for a `once` deliverable
- `c-<deliverable_id>-w<week>` for each weekly or monthly occurrence
- `k-<10 hex>` for a kickoff commitment (hash of its normalized text)

Every promise tied to a deliverable stores its `deliverable_id`, and the week
plan files promises by that id, never by clause, so two deliverables under one
clause keep their own promises. Records saved before the field existed are
mapped by their contract promise id; a kickoff promise without it is planned
only when exactly one deliverable sits under its clause.

### Reading it from another package

```python
async def build_update(client_id: str):
    from deerflow.persistence.engagements.service import get_engagement_snapshot  # lazy import

    snapshot = await get_engagement_snapshot(client_id)  # async; dict or None
```

It is scoped to the active workspace (`resolve_organization_id()`), or to the
`organization_id` you pass. With no workspace in context there is no scope
filter, so callers outside a request (schedulers, the MCP server) must
authorize the client themselves first. It returns `None` when there is no
record or persistence is off. A missing record is not an empty engagement.

## Access

Allowed: an active owner or admin of the client's workspace, or an active
member assigned to that client as `account_manager` or `contributor`. This works
from the agency workspace and from a customer workspace bound to the client.

- `client` system role or any `client_contact` assignment: **403**
- anyone else (unassigned member, other workspace, inactive client): **404**
- the `client` role is also stopped earlier by the default-deny client
  boundary, since `/api/engagements` is not on its allowlist

## API (`/api/engagements/{client_id}`)

Writes return the full snapshot (or the noted shape) and an
`X-Engagement-Revision` header.

Concurrent edits: every write is saved with `UPDATE ... WHERE revision = <the
revision it read>`, so a save never overwrites one that landed first. Send
`If-Match: <revision>` (the `X-Engagement-Revision` of your last read, quotes
allowed) to also reject a write based on a stale read; a stale or lost write
gets **409** and changes nothing, a non-numeric value gets 400, and no header
(or `*`) writes against the latest record. On 409, re-read and retry.

| Method and path | Body | Notes |
|---|---|---|
| `GET /` | | the snapshot; 404 before the scope is saved |
| `PUT /scope` | `SignedScope` | creates the record or replaces the signed scope |
| `PATCH /` | `dashboard_url`, `next_call` | |
| `PUT /kickoff` | any kickoff fields except `questions` | merges; scope must exist |
| `POST /kickoff/questions` | `use_model` (false), `save` (true) | returns `{source, saved, questions}` |
| `PUT /kickoff/answers` | `answers: [{question_id, answer}]` | unknown ids give 422 |
| `POST /kickoff/notes` | `text` | appended to `kickoff.notes` |
| `POST /kickoff/import-fireflies` | `transcript_id` | see below |
| `POST /promises/derive` | `use_model`, `commitments: [{text, week?, deliverable_id?}]`, `weeks?` | needs signed deliverables (409) |
| `POST /plan` | `start_date?`, `weeks?` | start falls back to `kickoff.held_at`; neither gives 422 |
| `PATCH /promises/{promise_id}` | `status`, `evidence?` | `kept` without evidence gives 422 |
| `POST /work-log` | `WorkLogEntry` | upsert by `(week, deliverable_id)`; deliverable must be signed |
| `GET /plan-check` | | checks the saved plan and promises |
| `POST /plan-check` | `proposed_items: [{title, deliverable_id?}]` | also checks proposed items |

### Kickoff questions

The deterministic list is built for the client from the record: the objective,
one question per signed deliverable, lead counting (using
`expected_lead_events`), access, one per dependency, one per out-of-scope
request, approvals and reporting. Ids are stable (`q-objective`,
`q-deliv-<id>`, `q-leads`, `q-access`, `q-dep-<hash>`, `q-oos-<hash>`,
`q-approvals`, `q-reporting`); answered questions are always kept when the
list is regenerated.

With `use_model: true` the configured default model may add up to 15 questions
(`q-ai-<hash>`). If the model fails, returns nothing usable, or the client is
flagged `no_phi`, the deterministic list is used and `source` is
`deterministic_fallback`.

### Promise derivation

Contract promises come from each deliverable occurrence inside the horizon
(default: the later of 4 weeks and the last `due_week`, at most 26). Kickoff
promises come from the body's `commitments` plus lines in `kickoff.notes` that
read `Promise:`, `Commitment:`, `Action item:`, start with "We will"/"We'll",
or are bullets under an `Action items:` header (the shape the Fireflies import
writes). A kickoff promise gets a `clause_ref` when it names a deliverable id
or clearly matches a deliverable title; otherwise it stays `null` and the plan
check flags it. Its week comes from the body, then "week N" in the text, then
week 1. With `use_model: true` the model extracts commitments instead of the
line parser, with the same fallback rules as questions.

### Week plan

Weeks start on `start_date` (or the kickoff date) and step by 7 days. Each
week lists the signed deliverables due that week with their promise ids. Only
signed deliverables are planned; kickoff promises without a clause are never
planned.

### Plan against contract

`planning.check_plan_against_contract(snapshot, proposed_items)` returns
`{client_id, ok, checked_items, flags: [{kind, severity, ref, detail}]}`.
`ok` is false when any `block` flag is present.

| kind | severity | when |
|---|---|---|
| `scope_unsigned` | block | the scope is not marked signed |
| `unscoped_item` | block | a planned or proposed item is not tied to a signed deliverable |
| `promise_without_clause` | block | a promise has no `clause_ref` |
| `unknown_promise` | block | a plan item points at a promise that does not exist |
| `matches_out_of_scope_request` | block | a proposed item looks like a recorded out-of-scope request |
| `out_of_scope_request` | review | each out-of-scope request from the kickoff |
| `deliverable_not_planned` | review | a signed deliverable never appears in the plan |

### Fireflies import

`POST /kickoff/import-fireflies` reads one transcript through the existing
`FirefliesClient` and appends its title, date, summary and an `Action items:`
list to `kickoff.notes`. The transcript must match the active workspace's
`FIREFLIES_WORKSPACE_BINDINGS` entry (same rule as `/api/meetings`); anything
else is a 404. Errors are logged with the key scrubbed.

## Agent tools

Offered to MomoBot Max only with the host-bound client work plan binding
(`matching_client_work_plan_access`), next to the work plan tools. Each call
re-authorizes the binding, then applies the access rule above.

| Tool | Does |
|---|---|
| `read_engagement_snapshot` | returns `{status, revision, snapshot}` |
| `propose_kickoff_questions(save=false)` | deterministic question list; saves only when asked |
| `record_kickoff_notes(notes, answers)` | appends notes, records answers to existing questions |
| `check_plan_against_contract(proposed_items)` | the plan check above |

Writes re-read the latest record and retry once on a 409 (another save landed
first); a second conflict is returned to the agent as `status: 409`.

The tools cannot change the signed scope, mark a promise kept or send anything.
