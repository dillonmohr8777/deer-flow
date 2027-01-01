# Momo as an MCP server (read-only)

Account managers can plug their own AI (Claude, ChatGPT, any MCP client) into Momo and ask about their clients: who they are assigned to, stored report numbers, work plans, and (when available) the engagement snapshot and a weekly update preview.

This is separate from [`MCP_SERVER.md`](MCP_SERVER.md), which is about MCP servers that Momo itself connects to. Here Momo is the server.

## What it is

- One endpoint on the gateway: `https://<your-momo-host>/api/momo-mcp` (MCP streamable HTTP, stateless, JSON responses).
- A local stdio bridge for clients that only start local programs: `python -m app.mcp_server`.
- Read-only. Five tools, all marked read-only. Nothing sends, posts, edits or approves.

| Tool | Returns |
| --- | --- |
| `list_my_clients` | The clients you can see (id, name, status, your role). |
| `get_client_report_summary` | Stored report aggregates for one client and period (`last_7d`, `last_30d`, `last_90d`). No live fetch from ad platforms. |
| `get_client_work_plan` | Recorded work plans for one client, newest first (up to 25). Staff-recorded and unverified. |
| `get_engagement_snapshot` | The engagement snapshot for one client. Says "not available yet" until that module is deployed. |
| `preview_weekly_update` | A preview of the weekly update for one client. Sends nothing. Says "not available yet" until that module is deployed. |

## Who sees what

- Owners and admins see all active clients of their agency.
- Members see only clients they are assigned to as `account_manager` or `contributor`.
- A client contact assignment, the client system role, and an account with no assignment see nothing. When access is unclear, the answer is no.
- A client you cannot see and a client that does not exist return the same message, so ids cannot be probed.
- A token made inside a customer workspace is limited to that workspace's one client.

## Create a token

The server accepts only a personal access token (`dfp_...`) with the `clients:read` scope. Session logins are refused on this endpoint.

1. Sign in to Momo in your browser.
2. Create a token with `POST /api/v1/auth/pats` (this route is session-only and needs the usual CSRF header):

   ```json
   { "name": "My AI assistant", "scopes": ["clients:read"], "expires_in_days": 90 }
   ```

3. Copy the `dfp_...` value from the response. It is shown once.
4. Revoke it any time with `DELETE /api/v1/auth/pats/{id}`.

This branch adds no token screen. If your deployment has one, use it with the same scope.

## Connect a client

The URL is always `https://<your-momo-host>/api/momo-mcp` and every request carries `Authorization: Bearer dfp_...`.

### Claude desktop (local, via the bridge)

Add to `claude_desktop_config.json`, run from the Momo `backend/` checkout:

```json
{
  "mcpServers": {
    "momo": {
      "command": "python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "/path/to/deer-flow/backend",
      "env": {
        "MOMO_MCP_URL": "https://<your-momo-host>/api/momo-mcp",
        "MOMO_MCP_TOKEN": "dfp_your_token_here"
      }
    }
  }
}
```

The bridge only forwards messages. The server still enforces scopes and limits. The token is read from the environment, not the command line.

### Claude on the web (custom connector), ChatGPT (connectors / developer mode)

Add a custom connector pointing at `https://<your-momo-host>/api/momo-mcp`.

Be aware: these connector screens may support only OAuth or no authentication, with no field for a static bearer token. This server uses a static bearer token and has no OAuth. It has not been tested against live Claude or ChatGPT connectors. If a connector will not accept a bearer header, use the stdio bridge instead, or a client that lets you set headers.

### Any other MCP client

Use streamable HTTP to the URL above with the bearer header. Clients that only speak stdio can run `python -m app.mcp_server` with `MOMO_MCP_URL` and `MOMO_MCP_TOKEN`. `MOMO_MCP_URL` must be https (http only for localhost).

## Limits and audit

- Rate limit: 60 calls per minute per user (set `MOMO_MCP_RATE_LIMIT_PER_MINUTE`). The counter is in memory per gateway process.
- Size cap: 60,000 bytes per response (set `MOMO_MCP_MAX_RESPONSE_BYTES`). A larger answer comes back marked `truncated`.
- Audit: each call writes one log line (`momo_mcp call user=... tool=... client=... outcome=...`) and, when the audit store is configured, one audit row. Neither holds the request or response content.

## Security note

- Data leaves Momo. Anything a tool returns is sent to the AI provider behind the client you connect. Only connect an AI your agency allows for client data.
- Treat the token like a password. It is read-only in effect, but it opens your client list. Do not paste it into chats or commit it. Revoke it if it leaks.
- The report summary reads stored data and runs the same idempotent table setup as `GET /api/reports/summary`.
- Tool results come from staff-recorded data and may contain text written by others. A connected AI should treat it as data, not instructions.
- Not tested against live Claude, ChatGPT or other hosted connectors.
