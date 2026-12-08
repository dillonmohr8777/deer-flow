# Account manager dashboard and the client report

Two pages and one backend route, added together:

| Who | Page | Reads |
| --- | --- | --- |
| Staff and account managers | `/workspace/accounts` | `GET /api/clients?status=active`, `GET /api/client-reports/{client_id}/summary`, `GET /api/engagements/{client_id}`, `GET /api/weekly-updates/{client_id}/preview`, `GET /api/clients/{client_id}/agents` |
| A client contact | `/workspace/my-report` | `GET /api/client-portal/clients`, then `GET /api/client-reports/{client_id}/summary` for its own client |

## The account manager flow

1. **My clients.** Loads active clients via `GET /api/clients?status=active`.
   Workspace owners and admins see every active client in the active workspace
   (matching the Momo MCP server), while plain account managers see only the
   active clients they are assigned to. Each row shows report freshness (from
   the summary's `last_updated_at` and `report_state`), engagement status
   (promise status from the engagement record) and the next call
   (`next_call.at`).
2. **Client detail.** Selecting a client shows the same summary the client
   sees (numbers and plain highlights), a link to chat with that client's bound
   agent (MomoBot Max when none is bound) and a preview of this week's update
   when the engagement has a week plan that has started.
3. **New client** (workspace admins only). A four step wizard that chains
   existing endpoints and nothing else:
   1. Create the client: `POST /api/clients`.
   2. Assign an account manager: `POST /api/clients/{id}/assignments` with
      role `account_manager`. With no team roster on this deployment the
      wizard offers "Assign me".
   3. Connect accounts: links to `/workspace/capabilities` (Composio connected
      apps) and `/workspace/reports` (report connectors). Report connectors
      bind inside the client's own workspace, which step 4 creates; switch to
      it afterwards and bind them under Reports & Leads, Connectors.
   4. Invite the client: `POST /api/client-portal/customer-workspaces/invitations`.
      The private link is shown once, in the page only, for the account
      manager to copy and send personally. **Nothing is emailed.**

Engagements (WP1) and weekly updates (WP2) are optional on any deployment: a
404 from either shows "not set up yet", never an error and never a zero.
Weekly update previews are drafts; this page has no send action.

## The client report route

`GET /api/client-reports/{client_id}/summary?period=last_30d`
(`app/gateway/routers/client_reports.py`) is the only reporting route in the
client allowlist (`app/gateway/client_boundary.py`). Everything else under
`/api/reports/*` stays staff only, so the boundary is still default deny.

Who gets an answer; everyone else gets 404, so a foreign client looks the same
as a missing one:

- a client contact, only when the active workspace is its dedicated customer
  workspace bound to exactly that `client_id` and it holds that workspace's
  `client_contact` assignment;
- workspace owners and admins;
- the account manager assigned to that client.

The response carries totals (`total_leads`, `forms`, `calls`, `appointments`),
`report_state`, the connected source names with sync times, and deterministic
plain-language highlights. It never carries lead names, connector account
references, credential references or review documents. Numbers come from the
client's customer workspace. With no customer workspace the state is
`not_set_up` and every number is `null`. A missing number is shown as
"Not available", never 0.

Tests: `backend/tests/test_client_reports.py`,
`backend/tests/test_client_route_boundary.py`,
`frontend/tests/unit/components/workspace/accounts-data.test.ts`,
`frontend/tests/unit/components/workspace/accounts.dom.test.tsx`.
