"""Default-deny route boundary for the ``client`` system role.

A client is an external customer. All they get is chat with MomoBot Max, so
instead of denying the internal surfaces one by one (Gateway permissions only
exist for some of them, and a new route would be open by default) this module
lists the few routes a client may reach and ``AuthMiddleware`` answers 403 to
everything else. It is the same shape as the PAT policy in ``auth/pat.py``.

The table is independent of ``authorization.*`` config: it holds even when RBAC
is disabled or the role block is missing. RBAC still decides *within* the
allowed routes (models, tools, skills), and ``tests/test_client_route_boundary.py``
pins the exact list of registered routes this table admits.

When the client chat needs a new endpoint, add it here deliberately.
"""

from __future__ import annotations

import re

CLIENT_ROLE = "client"

_ID = r"[^/]+"
_GET = frozenset({"GET"})
_POST = frozenset({"POST"})

_RULES: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = tuple(
    (methods, re.compile(pattern))
    for methods, pattern in (
        (_GET, r"^/api/workspaces$"),
        (_POST, r"^/api/workspaces/select$"),
        (_GET, r"^/api/client-portal/clients$"),
        (frozenset({"GET", "POST"}), r"^/api/client-portal/threads$"),
        (_GET, rf"^/api/client-portal/threads/{_ID}$"),
        (_POST, rf"^/api/client-portal/threads/{_ID}/chat$"),
        (_GET, rf"^/api/client-portal/threads/{_ID}/messages/{_ID}/attachments/{_ID}$"),
        # Identity, account security, preferences, feature flags, model list,
        # the MomoBot kit behind "About" and "MomoBot Agents".
        (_GET, r"^/api/v1/auth/me$"),
        (_POST, r"^/api/v1/auth/(change-password|mfa/enroll/start|mfa/enroll/confirm|mfa/disable)$"),
        (frozenset({"GET", "PATCH"}), r"^/api/v1/auth/preferences$"),
        (_GET, r"^/api/features$"),
        (_GET, rf"^/api/models(/{_ID})?$"),
        (_GET, r"^/api/momobot-brand/(kit|about|assets/.+)$"),
        (_GET, r"^/api/suggestions/config$"),
        # The client's own report summary: consolidated numbers and plain
        # highlights, no lead names or account refs. The router answers 404
        # unless the active workspace is the caller's customer workspace bound
        # to exactly this client. The staff /api/reports/* surface stays closed.
        (_GET, rf"^/api/client-reports/{_ID}/summary$"),
        # Talk to Momo: GET says only whether voice is on, POST mints a join
        # token. The router answers 404 unless voice is enabled and the caller
        # can see the client in the portal roster, and rate limits minting.
        (frozenset({"GET", "POST"}), r"^/api/voice/session$"),
        # The agents API, read-only. The router narrows it to MomoBot Max plus
        # the agents of the client's own dedicated workspace (``momobot_max.py``);
        # ``check`` is a management probe and stays closed.
        (_GET, r"^/api/agents$"),
        (_GET, rf"^/api/agents/(?!check$){_ID}$"),
        # Explicit, operator-approved reference projections. Each router read
        # rechecks actor/org/project/document hashes; staff project RBAC stays.
        (_GET, r"^/api/client-references/projects$"),
        (_GET, rf"^/api/client-references/projects/{_ID}$"),
        (_GET, rf"^/api/client-references/projects/{_ID}/documents$"),
        (_GET, rf"^/api/client-references/projects/{_ID}/documents/{_ID}/content$"),
        # Optional placement extension: manual records and read-only references.
        # Its router independently requires session auth, exact organization,
        # explicit existing-user allowlist and the configured owner for ratings.
        # No wildcard subtree: future send/book/operator routes remain closed.
        (_GET, r"^/api/vhin/(state|recommendations|regulations)$"),
        (_GET, rf"^/api/vhin/referrals/{_ID}$"),
        (_GET, rf"^/api/vhin/referrals/{_ID}/tour-sheet(\.pdf)?$"),
        (_GET, r"^/api/vhin/tour-sheets(\.pdf)?$"),
        (frozenset({"PATCH"}), rf"^/api/vhin/communities/{_ID}$"),
        (_GET, rf"^/api/vhin/tour-plans/{_ID}/calendar\.ics$"),
        (_GET, r"^/api/vhin/regulations/[A-Za-z]{2}/(search|unit)$"),
        (_GET, r"^/api/vhin/dashboard(/(index\.html|app\.js|style\.css))?$"),
        (_POST, r"^/api/vhin/(referrals|communities|tours|placements|tour-plans)$"),
        (frozenset({"PATCH"}), rf"^/api/vhin/referrals/{_ID}$"),
        (_POST, rf"^/api/vhin/referrals/{_ID}/(transition|contact-events|drafts)$"),
        (_POST, rf"^/api/vhin/communities/{_ID}/(availability|contract|rating)$"),
        (_POST, rf"^/api/vhin/placements/{_ID}/ledger$"),
        (_POST, rf"^/api/vhin/tour-plans/{_ID}/responses$"),
        # Chat: threads, runs, files, follow-ups, feedback. Deliberately absent:
        # run events and workspace-changes (tool and subagent internals, file
        # paths) and token-usage (model names, per-caller breakdown).
        (_POST, r"^/api/threads$"),
        (_POST, r"^/api/threads/search$"),
        (frozenset({"GET", "PATCH", "DELETE"}), rf"^/api/threads/{_ID}$"),
        (frozenset({"GET", "PUT", "DELETE"}), rf"^/api/threads/{_ID}/goal$"),
        (frozenset({"GET", "POST"}), rf"^/api/threads/{_ID}/state$"),
        (_POST, rf"^/api/threads/{_ID}/(compact|history|branches)$"),
        (_GET, rf"^/api/threads/{_ID}/(messages|messages/page)$"),
        (frozenset({"GET", "POST"}), rf"^/api/threads/{_ID}/runs$"),
        (_POST, rf"^/api/threads/{_ID}/runs/(stream|wait|regenerate/prepare|edit-regenerate/prepare)$"),
        (_GET, rf"^/api/threads/{_ID}/runs/(?!stream$|wait$|regenerate$|edit-regenerate$){_ID}$"),
        (_POST, rf"^/api/threads/{_ID}/runs/{_ID}/cancel$"),
        (_GET, rf"^/api/threads/{_ID}/runs/{_ID}/(join|messages)$"),
        (frozenset({"GET", "POST"}), rf"^/api/threads/{_ID}/runs/{_ID}/(artifacts/archive|stream)$"),
        (frozenset({"GET", "POST", "PUT", "DELETE"}), rf"^/api/threads/{_ID}/runs/{_ID}/feedback(/{_ID})?$"),
        (_POST, r"^/api/runs/(stream|wait)$"),
        (_GET, rf"^/api/runs/{_ID}/(messages|feedback)$"),
        (_POST, rf"^/api/threads/{_ID}/uploads$"),
        (_GET, rf"^/api/threads/{_ID}/uploads/(limits|list)$"),
        (frozenset({"DELETE"}), rf"^/api/threads/{_ID}/uploads/{_ID}$"),
        (_GET, rf"^/api/threads/{_ID}/artifacts/.+$"),
        (_POST, rf"^/api/threads/{_ID}/suggestions$"),
        # MomoBot Tools Hub: accessible to every signed-in role (client, user,
        # exec, admin) with strict server-derived per-owner isolation inside
        # routers/tools.py (Contract U1 & U2).
        (_GET, r"^/api/tools/overview$"),
        (_GET, r"^/api/tools/linkedin/(status|callback|intents)$"),
        (frozenset({"PUT"}), r"^/api/tools/linkedin/config$"),
        (_POST, r"^/api/tools/linkedin/(oauth/start|verify|posts|render-preview)$"),
        (frozenset({"DELETE"}), r"^/api/tools/linkedin/disconnect$"),
        (frozenset({"GET", "POST"}), r"^/api/tools/linkedin/campaigns$"),
        (frozenset({"PATCH", "DELETE"}), rf"^/api/tools/linkedin/campaigns/{_ID}$"),
        (_GET, rf"^/api/tools/linkedin/campaigns/{_ID}/prospects$"),
        (_POST, rf"^/api/tools/linkedin/campaigns/{_ID}/(prospects/import|stage)$"),
        (_POST, rf"^/api/tools/linkedin/intents/{_ID}/outcome$"),
        (_GET, r"^/api/tools/ghl/(status|contacts|pipelines|workflows|conversations|custom-fields)$"),
        (frozenset({"PUT"}), r"^/api/tools/ghl/config$"),
        (
            _POST,
            r"^/api/tools/ghl/(test|contacts/upsert|opportunities|workflows/trigger|sync/pull-to-linkedin|sync/push-linkedin-prospect)$",
        ),
        (frozenset({"DELETE"}), r"^/api/tools/ghl/disconnect$"),
        (frozenset({"GET", "POST"}), r"^/api/tools/rfps$"),
        (frozenset({"GET", "PATCH", "DELETE"}), rf"^/api/tools/rfps/{_ID}$"),
        (_POST, rf"^/api/tools/rfps/{_ID}/(analyze|draft-section|push-ghl)$"),
        (_GET, rf"^/api/tools/rfps/{_ID}/export$"),
        (frozenset({"GET", "PUT"}), r"^/api/tools/upwork/profile$"),
        (_GET, r"^/api/tools/upwork/gigs$"),
        (_POST, r"^/api/tools/upwork/gigs/import$"),
        (frozenset({"PATCH", "DELETE"}), rf"^/api/tools/upwork/gigs/{_ID}$"),
        (_POST, rf"^/api/tools/upwork/gigs/{_ID}/(proposal|promote-rfp|push-ghl)$"),
        (_GET, r"^/api/tools/playbooks/state$"),
        (_POST, r"^/api/tools/playbooks/(whale-brief|grill-me|fast-quote|showrunner/preflight|teardown-sow|ops/accounts|ops/ship-gate|ops/partner-pulse)$"),
        (frozenset({"PUT"}), r"^/api/tools/playbooks/showrunner/sandbox-lock$"),
        (frozenset({"DELETE"}), rf"^/api/tools/playbooks/(whale-brief|ops/accounts)/{_ID}$"),
    )
)


def is_client_allowed_route(method: str, path: str) -> bool:
    """Whether a ``client`` may call *method* *path*. Trailing slashes are ignored."""
    normalized = path.rstrip("/") or "/"
    return any(method.upper() in methods and pattern.match(normalized) for methods, pattern in _RULES)
