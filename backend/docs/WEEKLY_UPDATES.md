# Weekly client updates

Drafts a short weekly note for one client from that client's engagement record.
Nothing in this feature sends anything. The note becomes either a client portal
draft or a pending `email` approval, and only an org owner/admin approving it in
the existing approvals inbox can publish or send it.

## Input

The engagement snapshot (signed scope, kickoff, promises, week plan, work log,
next call, dashboard link). It is read only from the engagement store
(`deerflow.persistence.engagements.service.get_engagement_snapshot`), never from
the request. That module is imported lazily: until it is installed, every endpoint
answers `503`. A missing record answers `404`; a record for a different client
answers `409`.

## What the builder produces

`app/gateway/weekly_update.py`, `build_weekly_update(snapshot, week, dashboard_url)`
is pure and deterministic. It returns a `WeeklyUpdateDraft` with:

- **Short note** (what the client reads): one plain status line, exactly two
  bullets, `Here's your live dashboard: <link>`, and one line naming the next call
  (America/New_York time). Bullets come from this week's work log in order:
  shipped, then blocked ("Waiting on: ..."), then next ("Up next: ...").
- **Full sections**: Shipped, Blocked and Next. Next also lists week plan items for
  this week and next week that are not shipped or blocked. These go into the portal
  draft as `week-<N>-details.md`. Evidence links stay out of client text.
- **Promise check** for each promise due this week:
  - `kept`: evidence on the promise, or a linked deliverable shipped with evidence.
  - `at_risk`: marked at risk or missed, or a linked deliverable is blocked this
    week, and there is evidence or a note that explains why.
  - `missing_evidence`: anything else, including a promise marked kept with no
    evidence.
  A promise links to a deliverable through `week_plan.items[].promise_ids`.
- **Internal review** (`review_markdown`): the promise check with evidence, hold
  reasons, warnings, out-of-scope kickoff requests and a short checklist. Saved as
  an internal portal message; never client-visible.

## The hold

The draft is `held` (with `hold_reasons`) when:

- a promise due this week is `missing_evidence`;
- the scope is not marked signed; or
- the work log has fewer than two items for the week, so a bullet would be filler.

A held draft cannot be submitted (portal draft or email approval answer `409`
with the reasons) until the record is fixed or the account manager sends a
non-blank `override_note`. The override is stored with the draft (review message
and email payload) and audited as `weekly_update.hold_overridden`.

A missing dashboard link or next call time is a warning, not a hold. The note
leaves that line out (or says the call isn't on the calendar yet) rather than
inventing one.

## Endpoints

All under `/api/weekly-updates/{client_id}`. They are open only to active org
owners/admins and the client's assigned `account_manager` (via
`require_staff_client`). Everyone else, client contacts included, gets `404`.
None of these routes is on the client-role allowlist.

| Method | Path | Effect |
| --- | --- | --- |
| GET | `/preview?week=N[&dashboard_url=][&polish=]` | Builds the draft. Saves nothing. |
| POST | `/portal-draft` `{week, dashboard_url?, override_note?, polish?}` | Reserves one update thread per workspace, client and week (`submission_key` prefix `wu:`), then saves the note through the existing `client_portal.save_draft` path. That creates a `portal_publish` approval and supersedes the previous one. Re-posting an identical pending draft is a no-op (`unchanged: true`). |
| POST | `/email-approval` `{week, dashboard_url?, override_note?, contact_user_id?, polish?}` | Fact-checks the note against the engagement record, then files a pending `email` action to the client's active `client_contact`. It rejects any older pending weekly-update email for the same client and week ("Superseded"). It never executes. |

Client accounts cannot see an agency-started update thread until an approved
publish. `client_portal._load` and `list_threads` filter unpublished `wu:` threads
for external callers. `compose()` cannot create that key, because `:` is outside
its pattern.

## Calling it from code

`app.gateway.weekly_update.preview_weekly_update(client_id, week)` is an async
convenience that imports the engagement store lazily, loads the snapshot and
returns the draft (`None` when the store is not installed or the client has no
record; `ValueError` for a record that belongs to another client). The caller must
authorize access to the client first. It saves and sends nothing.

## Optional polish

`polish=true` asks the model named by
`scheduler.weekly_client_updates.polish_model` to reword the note. The rewrite is
used only if it keeps the same links, adds no digits, keeps exactly two bullets
and uses no long dashes. On any failure, timeout or unset model, the
deterministic template is kept. Leave `polish_model` unset to keep client text
away from any model.

## Scheduled drafting (off by default)

```yaml
scheduler:
  weekly_client_updates:
    enabled: false      # default
    weekday: friday
    hour: 9             # America/New_York
    polish_model: null
```

When enabled, `workflow_templates()` adds `weekly-client-update-drafts`, which the
seed script creates paused like the other templates. The prompt only drafts: it
reads engagement records, skips held clients (and names them in the run summary),
and files `propose_action` emails for approval.

Known limit: the scheduled agent writes its note from the prompt rules. It does
not call `build_weekly_update`, so the endpoints above are the deterministic path.

## Tests

`tests/test_weekly_update.py` covers the note format, exactly two bullets, the
promise check, the hold and override, the portal draft, the pending (never
executed) email approval, permissions, the missing engagement store, contact
selection, polish fallback, and the scheduler entry being off by default.
