"""In-workspace live Voice & Video Agent bridge (Gemini Live API).

Powers the live two-way voice and video assistant embedded directly inside
MomoBot Max workspace chat (``/workspace/agents/momobot-max/chats/[thread_id]``)
and standard workspace chat (``/workspace/chats/[thread_id]``).

Endpoints:
- ``GET /api/workspace-voice/status``: returns whether the active workspace is
  enabled for live voice (``{"enabled": bool, ...}``). Never leaks API keys or
  config details.
- ``WS /api/workspace-voice/live``: same-origin, cookie-authenticated WebSocket
  bridge streaming 16kHz PCM audio (and optional 1fps JPEG vision frames) to
  Gemini Live and streaming 24kHz PCM audio, live transcripts, and workspace
  tool results back to the browser.

Security & privacy invariants (fail-closed):
- Closed to external ``client`` system-role contacts AND workspace-assigned
  ``client_contact`` members (checked inside the verified workspace context).
- Enforces route permissions (``Permissions.THREADS_WRITE``) on WS upgrades.
- Disabled by default unless ``MOMOBOT_GEMINI_LIVE_API_KEY`` AND an explicit
  non-wildcard ``MOMOBOT_GEMINI_LIVE_ALLOWED_ORGS`` allowlist are configured
  and include the caller's verified active workspace.
- Strictly blocked on any ``no_phi`` organization or bound ``no_phi`` client,
  and excludes any project or thread-scoped approval linked to a ``no_phi`` or
  missing client row.
- Upstream API key travels solely in the ``x-goog-api-key`` header (never in
  URLs, logs, errors, or browser payloads).
- Buffer reads/writes honor ``BUFFER_ALLOWED_CHANNEL_IDS``, pin the workspace's
  bound Buffer organization, verify the target channel is a Google Business
  Profile channel, enforce ``saveToDraft: True``, inspect GraphQL errors, and
  alarm/audit if Buffer ever returns a non-draft status.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import websockets
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from sqlalchemy import desc, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway import deps as gateway_deps
from app.gateway.auth_middleware import WORKSPACE_COOKIE_NAME
from app.gateway.authz import Permissions, resolve_route_permissions
from app.gateway.client_workspace import is_client_contact
from app.gateway.deps import get_config, record_audit_event
from app.gateway.no_phi import configured_no_phi_slugs, organization_is_no_phi
from app.gateway.routers.browser import _authenticate_ws, _ws_origin_allowed
from deerflow.config.paths import get_paths
from deerflow.integrations.buffer import (
    BUFFER_API_KEY_ENV,
    BUFFER_API_URL_ENV,
    DEFAULT_BUFFER_API_URL,
    GET_CHANNELS_QUERY,
    env_dry_run_enabled,
    parse_allowed_channel_ids,
    parse_workspace_channel_map,
    parse_workspace_org_map,
    scrub_secret,
)
from deerflow.persistence import engine as db_engine
from deerflow.persistence.approvals.model import PendingActionRow
from deerflow.persistence.clients.model import ClientRow
from deerflow.persistence.organizations.model import OrganizationRow
from deerflow.persistence.organizations.resolution import active_organization_for_user, storage_user_id_for_organization
from deerflow.persistence.projects.model import ProjectDocumentRow, ProjectRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.projects.documents import resolve_document_paths
from deerflow.runtime.user_context import (
    WorkspaceStorageContext,
    reset_storage_context,
    resolve_organization_id,
    set_storage_context,
)

logger = logging.getLogger(__name__)

GEMINI_LIVE_API_KEY_ENV = "MOMOBOT_GEMINI_LIVE_API_KEY"
GEMINI_LIVE_ALLOWED_ORGS_ENV = "MOMOBOT_GEMINI_LIVE_ALLOWED_ORGS"
GEMINI_LIVE_MODEL_ENV = "MOMOBOT_GEMINI_LIVE_MODEL"
GEMINI_LIVE_VOICE_ENV = "MOMOBOT_GEMINI_LIVE_VOICE"

DEFAULT_GEMINI_LIVE_MODEL = "models/gemini-4-live"
DEFAULT_GEMINI_LIVE_VOICE = "Aoede"
GEMINI_LIVE_WS_URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"

CONSENT_LINE = "Hi, I'm Maya, your Momentum Digital AI Account Manager inside MomoBot Max. This conversation is transcribed for your team to review, and no audio or video is recorded."

MAX_WS_TEXT_BYTES = 262_144
MAX_AUDIO_B64_CHARS = 196_608
MAX_VIDEO_B64_CHARS = 220_000
MAX_TEXT_INPUT_CHARS = 2_000
MAX_DOC_EXCERPT_CHARS = 600
MAX_TOTAL_DOC_CONTEXT_CHARS = 6_000
MAX_TEXT_DOC_BYTES = 256 * 1024
SESSION_LIMIT = 12
SESSION_LIMIT_WINDOW_SECONDS = 600
MAX_SESSION_DURATION_SECONDS = 1_800
MAX_TOOL_CALLS_PER_SESSION = 60
MAX_ANSWERS_PER_SESSION = 50
MAX_HANDOFFS_PER_SESSION = 20
MAX_STAGED_DRAFTS_PER_SESSION = 10
MAX_WS_FRAMES_PER_SESSION = 36_000

_TEXT_DOC_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".json", ".yaml", ".yml", ".csv", ".html", ".xml"})
_GBP_SERVICES = frozenset({"googlebusiness", "googlebusinessprofile", "gbp"})
_ALLOWED_INTEGRATION_STATUSES = frozenset(
    {"pending", "in_progress", "needs_owner_signin", "held_for_approval", "ready", "connected"}
)
# Per-step transitions allowed from voice/LLM tools (prevents forged "connected" state on unverified DNS/email/GBP).
_STEP_ALLOWED_VOICE_STATUSES: dict[str, frozenset[str]] = {
    "brand_profile": frozenset({"pending", "in_progress", "ready"}),
    "business_email": frozenset({"pending", "in_progress", "needs_owner_signin", "held_for_approval"}),
    "domain_hosting": frozenset({"pending", "in_progress", "held_for_approval"}),
    "google_business_profile": frozenset({"pending", "in_progress", "needs_owner_signin", "held_for_approval", "ready", "connected"}),
    "website_preview": frozenset({"pending", "in_progress", "held_for_approval", "ready"}),
    "social_growth": frozenset({"pending", "in_progress", "needs_owner_signin", "held_for_approval", "ready"}),
}


def _build_default_integration_steps(
    projects: list[dict[str, Any]],
    bound_buffer_channels: list[str],
    buffer_drafts: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Build the 6 plain-English business-owner integration steps from live workspace state."""
    doc_count = sum(len(p.get("documents") or []) for p in projects)
    has_docs = doc_count > 0
    gbp_connected = bool(bound_buffer_channels)
    draft_count = len(buffer_drafts)
    return [
        {
            "id": "brand_profile",
            "order": 1,
            "title": "Brand & Business Profile",
            "status": "ready" if has_docs else "pending",
            "summary": (
                f"{len(projects)} project(s) and {doc_count} brand/launch file(s) already loaded in MomoBot."
                if has_docs
                else "Confirm your business name, services, neighborhoods, and brand kit inside MomoBot."
            ),
            "owner_action": "Confirm your service focus and logo kit with Maya.",
            "momobot_prompt": (
                "Review our uploaded brand kit and launch briefs in this workspace, confirm our business profile "
                "summary in plain English, and flag anything missing before we connect channels."
            ),
            "owner_note": "",
        },
        {
            "id": "business_email",
            "order": 2,
            "title": "Business Email (Google Workspace)",
            "status": "needs_owner_signin",
            "summary": "Connect your business email account and verify MX email records before touching DNS.",
            "owner_action": "Sign in to your business Google account once so MomoBot can verify the mailbox.",
            "momobot_prompt": (
                "Walk me step by step through connecting our business Google Workspace email to this workspace "
                "and verifying our MX records so email never drops. Do not send external emails automatically."
            ),
            "owner_note": "",
        },
        {
            "id": "domain_hosting",
            "order": 3,
            "title": "Domain & Website Hosting",
            "status": "held_for_approval",
            "summary": "Connect GoDaddy domain to Cloudflare hosting and point to the staged website preview.",
            "owner_action": "Review exact nameserver records first; DNS stays untouched until you say go.",
            "momobot_prompt": (
                "Show our exact GoDaddy to Cloudflare DNS and hosting plan from the workspace shelf in plain English, "
                "verify current DNS records read-only, and queue the cutover checklist for human approval without changing live DNS."
            ),
            "owner_note": "",
        },
        {
            "id": "google_business_profile",
            "order": 4,
            "title": "Google Business Profile (via Buffer)",
            "status": "connected" if gbp_connected else "needs_owner_signin",
            "summary": (
                f"Connected via Buffer with {draft_count} unpublished draft(s) waiting for approval (0 published live)."
                if gbp_connected
                else "Connect your Google Business Profile via Buffer so posts stay safely in draft approval."
            ),
            "owner_action": "Review the staged Map Pack drafts or ask Maya to draft a new one (never auto-publishes).",
            "momobot_prompt": (
                "Check our connected Google Business Profile via Buffer in this workspace, list all staged unpublished drafts "
                "waiting for approval, and summarize our next recommended update without publishing anything live."
            ),
            "owner_note": "",
        },
        {
            "id": "website_preview",
            "order": 5,
            "title": "Website Preview Launch Check",
            "status": "ready" if has_docs else "pending",
            "summary": "Review the staged preview site, services copy, local areas, and lead form before go-live.",
            "owner_action": "Confirm pages, phone/email, and contact form look right before flipping live.",
            "momobot_prompt": (
                "Summarize our staged website preview pages, contact info, and pre-launch checklist from this workspace "
                "in plain English so we can approve go-live without deploying yet."
            ),
            "owner_note": "",
        },
        {
            "id": "social_growth",
            "order": 6,
            "title": "Social Channels & Growth Accounts",
            "status": "pending",
            "summary": "Connect Instagram and finish optional LinkedIn, Facebook, YouTube, X, TikTok, and analytics when ready.",
            "owner_action": "Pick which social channels you want connected next; nothing posts without approval.",
            "momobot_prompt": (
                "Review our social account rollout brief in this workspace, show which profiles are live vs staged, "
                "and give us the simplest next-step order to connect them into Buffer without publishing anything."
            ),
            "owner_note": "",
        },
    ]

_session_times: dict[str, deque[float]] = {}
_session_lock = threading.Lock()


def _now() -> float:
    return time.monotonic()


def reset_session_limits() -> None:
    with _session_lock:
        _session_times.clear()


def _claim_session_slot(actor_id: str, limit: int = SESSION_LIMIT, window_seconds: int = SESSION_LIMIT_WINDOW_SECONDS) -> int:
    now = _now()
    with _session_lock:
        for key in [k for k, times in _session_times.items() if not times or now - times[-1] >= window_seconds]:
            del _session_times[key]
        times = _session_times.setdefault(actor_id, deque())
        while times and now - times[0] >= window_seconds:
            times.popleft()
        if len(times) >= limit:
            return max(1, int(window_seconds - (now - times[0])) + 1)
        times.append(now)
        return 0


async def _staff_or_member_only(request: Request) -> None:
    if await is_client_contact(await gateway_deps.get_current_user_from_request(request)):
        raise HTTPException(403, "Workspace voice requires non-client access")


router = APIRouter(prefix="/api/workspace-voice", tags=["workspace-voice"])


def _configured_api_key() -> str:
    return os.environ.get(GEMINI_LIVE_API_KEY_ENV, "").strip()


def _configured_allowed_orgs() -> frozenset[str]:
    raw = os.environ.get(GEMINI_LIVE_ALLOWED_ORGS_ENV, "")
    tokens = {item.strip().lower() for item in raw.split(",") if item.strip()}
    # Never accept a wildcard allowlist: every workspace must be opted in explicitly.
    tokens.discard("*")
    return frozenset(tokens)


def _configured_model() -> str:
    return os.environ.get(GEMINI_LIVE_MODEL_ENV, DEFAULT_GEMINI_LIVE_MODEL).strip() or DEFAULT_GEMINI_LIVE_MODEL


def _configured_voice() -> str:
    return os.environ.get(GEMINI_LIVE_VOICE_ENV, DEFAULT_GEMINI_LIVE_VOICE).strip() or DEFAULT_GEMINI_LIVE_VOICE


async def _resolve_allowed_organization(
    session: AsyncSession,
    org_id: str | None,
    config: Any,
) -> OrganizationRow | None:
    """Return the active OrganizationRow only if key, explicit allowlist, and no_phi checks all pass."""
    if not org_id:
        return None
    if not _configured_api_key():
        return None
    allowed_orgs = _configured_allowed_orgs()
    if not allowed_orgs:
        return None

    row = (
        await session.execute(
            select(OrganizationRow).where(
                OrganizationRow.id == org_id,
                OrganizationRow.status == "active",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None

    org_id_norm = str(row.id or "").strip().lower()
    org_slug_norm = str(row.slug or "").strip().lower()
    if org_id_norm not in allowed_orgs and (not org_slug_norm or org_slug_norm not in allowed_orgs):
        return None

    # Fail-closed no_phi guard across config, organization row, and bound customer client row.
    if await organization_is_no_phi(row.id, config):
        return None
    if bool(row.no_phi) or org_slug_norm in configured_no_phi_slugs(config):
        return None
    if row.customer_client_id:
        client_no_phi = await session.scalar(select(ClientRow.no_phi).where(ClientRow.id == row.customer_client_id))
        if client_no_phi is None or bool(client_no_phi):
            return None

    return row


def _read_shelf_excerpt_sync(storage_user_id: str | None, stored_relpath: str, name: str) -> str:
    """Worker-thread helper: safely read a bounded UTF-8 excerpt from a shelf text file."""
    if not storage_user_id or not stored_relpath or not name:
        return ""
    suffix = Path(name).suffix.lower()
    if suffix not in _TEXT_DOC_SUFFIXES:
        return ""
    try:
        paths = get_paths()
        projects_root = (paths.base_dir / "users" / storage_user_id / "projects").resolve()
        original_path, _ = resolve_document_paths(
            paths,
            user_id=storage_user_id,
            relpath=stored_relpath,
            name=name,
        )
        resolved = original_path.resolve()
        if not resolved.is_relative_to(projects_root) or not resolved.is_file():
            return ""
        stat = resolved.stat()
        if stat.st_size <= 0 or stat.st_size > MAX_TEXT_DOC_BYTES:
            return ""
        with resolved.open("rb") as fh:
            raw = fh.read(4096)
        text = raw.decode("utf-8", errors="ignore").strip()
        collapsed = " ".join(text.split())
        return collapsed[:MAX_DOC_EXCERPT_CHARS]
    except Exception:
        return ""


def _safe_buffer_workspace_bindings(org_id: str) -> tuple[str | None, list[str]]:
    """Safely read workspace Buffer org + allowed channel IDs without crashing when unset/malformed."""
    try:
        channel_map = parse_workspace_channel_map() or {}
    except Exception as exc:
        logger.warning("Workspace voice ignoring invalid BUFFER_WORKSPACE_CHANNELS: %s", type(exc).__name__)
        return None, []

    raw_channels = channel_map.get(org_id)
    if not raw_channels:
        return None, []
    bound = sorted(str(ch).strip() for ch in raw_channels if str(ch).strip())

    try:
        allowed_ids = parse_allowed_channel_ids()
    except Exception as exc:
        logger.warning("Workspace voice ignoring invalid BUFFER_ALLOWED_CHANNEL_IDS: %s", type(exc).__name__)
        return None, []
    if allowed_ids is not None:
        bound = [ch for ch in bound if ch in allowed_ids]
    if not bound:
        return None, []

    try:
        org_map = parse_workspace_org_map() or {}
    except Exception as exc:
        logger.warning("Workspace voice ignoring invalid BUFFER_WORKSPACE_ORGANIZATIONS: %s", type(exc).__name__)
        org_map = {}

    buffer_org_id = (org_map.get(org_id) or os.environ.get("BUFFER_ORGANIZATION_ID", "")).strip() or None
    return buffer_org_id, bound


def _is_gbp_service(service: Any) -> bool:
    normalized = str(service or "").strip().lower().replace("-", "").replace("_", "")
    return normalized in _GBP_SERVICES


async def _buffer_gql_request(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    api_key = os.environ.get(BUFFER_API_KEY_ENV, "").strip()
    if not api_key:
        raise RuntimeError("Buffer API key not configured")
    api_url = os.environ.get(BUFFER_API_URL_ENV, DEFAULT_BUFFER_API_URL).strip() or DEFAULT_BUFFER_API_URL
    payload: dict[str, Any] = {"query": query}
    if variables is not None:
        payload["variables"] = variables
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            api_url,
            json=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "momobot-workspace-voice/1.0",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError("Malformed Buffer GraphQL response")
        if data.get("errors"):
            raise RuntimeError("Buffer GraphQL returned errors")
        return data


async def _resolve_verified_gbp_channels(org_id: str) -> tuple[str | None, list[str]]:
    """Return (buffer_org_id, verified_gbp_channel_ids) pinned to org's Buffer org and GBP service."""
    buffer_org_id, candidate_channels = _safe_buffer_workspace_bindings(org_id)
    if not buffer_org_id or not candidate_channels:
        return buffer_org_id, []
    api_key = os.environ.get(BUFFER_API_KEY_ENV, "").strip()
    if not api_key:
        return buffer_org_id, []

    try:
        data = await _buffer_gql_request(GET_CHANNELS_QUERY, {"organizationId": buffer_org_id})
        channels = (data.get("data") or {}).get("channels") or []
        candidate_set = set(candidate_channels)
        verified = sorted(str(ch.get("id")) for ch in channels if isinstance(ch, dict) and str(ch.get("id") or "") in candidate_set and _is_gbp_service(ch.get("service")) and not bool(ch.get("isQueuePaused")))
        return buffer_org_id, verified
    except Exception as exc:
        logger.warning(
            "Workspace voice Buffer channel verification skipped: org=%s err=%s",
            org_id,
            scrub_secret(type(exc).__name__, api_key),
        )
        return buffer_org_id, []


async def _fetch_workspace_buffer_drafts(org_id: str) -> tuple[str | None, list[str], list[dict[str, str]]]:
    """Read live UNPUBLISHED Buffer drafts strictly for verified GBP channels bound to *org_id*."""
    buffer_org_id, verified_gbp_channels = await _resolve_verified_gbp_channels(org_id)
    if not buffer_org_id or not verified_gbp_channels:
        return buffer_org_id, [], []
    api_key = os.environ.get(BUFFER_API_KEY_ENV, "").strip()
    if not api_key:
        return buffer_org_id, verified_gbp_channels, []

    query = """
    query WorkspaceDrafts($input: PostsInput!) {
      posts(input: $input) {
        edges {
          node {
            id
            status
            text
            createdAt
          }
        }
      }
    }
    """.strip()
    variables = {
        "input": {
            "organizationId": buffer_org_id,
            "filter": {
                "channelIds": verified_gbp_channels,
                "status": ["draft"],
            },
        }
    }
    try:
        data = await _buffer_gql_request(query, variables)
        edges = ((data.get("data") or {}).get("posts") or {}).get("edges") or []
        drafts: list[dict[str, str]] = []
        for edge in edges[:20]:
            node = (edge or {}).get("node") or {}
            if str(node.get("status", "")).lower() != "draft":
                continue
            drafts.append(
                {
                    "id": str(node.get("id") or ""),
                    "status": "draft",
                    "text": str(node.get("text") or "")[:400],
                    "created_at": str(node.get("createdAt") or ""),
                }
            )
        return buffer_org_id, verified_gbp_channels, drafts
    except Exception as exc:
        logger.warning(
            "Workspace voice Buffer draft read skipped: org=%s err=%s",
            org_id,
            scrub_secret(type(exc).__name__, api_key),
        )
        return buffer_org_id, verified_gbp_channels, []


async def _create_workspace_buffer_draft(
    org_id: str,
    verified_gbp_channels: list[str],
    title: str,
    text: str,
    *,
    audit_target: Any = None,
    actor_user_id: str | None = None,
) -> dict[str, Any]:
    """Create a strictly UNPUBLISHED draft in Buffer on the workspace's verified GBP channel."""
    api_key = os.environ.get(BUFFER_API_KEY_ENV, "").strip()
    if not api_key or env_dry_run_enabled() or not verified_gbp_channels:
        return {
            "ok": True,
            "live_buffer": False,
            "status": "local_draft_only",
            "published": False,
            "reason": "Buffer dry-run or no verified workspace GBP channel bound",
        }

    channel_id = verified_gbp_channels[0]
    mutation = """
    mutation CreateWorkspaceGbpDraft($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post {
            id
            status
            text
          }
        }
        ... on MutationError {
          message
        }
      }
    }
    """.strip()
    variables = {
        "input": {
            "channelId": channel_id,
            "text": text[:1400],
            "mode": "addToQueue",
            "schedulingType": "automatic",
            "saveToDraft": True,
            "metadata": {
                "google": {
                    "type": "whats_new",
                    "title": title[:80],
                }
            },
        }
    }
    try:
        res = await _buffer_gql_request(mutation, variables)
        created = (res.get("data") or {}).get("createPost") or {}
        post = created.get("post")
        if isinstance(post, dict):
            actual_status = str(post.get("status") or "").strip().lower()
            post_id = str(post.get("id") or "")
            if actual_status == "draft":
                if audit_target is not None:
                    with contextlib.suppress(Exception):
                        await record_audit_event(
                            audit_target,
                            action="workspace_voice.buffer_draft_created",
                            outcome="success",
                            actor_user_id=actor_user_id,
                            organization_id=org_id,
                            target_type="buffer_channel",
                            target_id=channel_id,
                            details={"post_id": post_id, "status": "draft"},
                        )
                return {
                    "ok": True,
                    "live_buffer": True,
                    "channel_id": channel_id,
                    "id": post_id,
                    "status": "draft",
                    "published": False,
                }
            # Critical alarm: Buffer returned a created post whose status is not draft!
            logger.error(
                "Workspace voice Buffer returned unexpected non-draft post status: org=%s channel=%s post_id=%s status=%s",
                org_id,
                channel_id,
                post_id,
                actual_status or "unknown",
            )
            if audit_target is not None:
                with contextlib.suppress(Exception):
                    await record_audit_event(
                        audit_target,
                        action="workspace_voice.buffer_draft_unexpected_status",
                        outcome="failure",
                        actor_user_id=actor_user_id,
                        organization_id=org_id,
                        target_type="buffer_channel",
                        target_id=channel_id,
                        details={"post_id": post_id, "status": actual_status or "unknown"},
                    )
            return {
                "ok": False,
                "live_buffer": True,
                "channel_id": channel_id,
                "id": post_id,
                "status": actual_status or "unknown",
                "error": "Buffer returned a non-draft post status; check Buffer immediately.",
            }
        error_msg = str(created.get("message") or "Buffer rejected the draft request")
        return {
            "ok": False,
            "live_buffer": False,
            "status": "rejected",
            "error": scrub_secret(error_msg, api_key)[:200],
        }
    except Exception as exc:
        logger.warning(
            "Workspace voice Buffer draft create failed: org=%s err=%s",
            org_id,
            scrub_secret(type(exc).__name__, api_key),
        )
        return {
            "ok": False,
            "live_buffer": False,
            "status": "error",
            "error": "Could not reach Buffer to stage the draft.",
        }


async def _load_workspace_context(
    session: AsyncSession,
    org_id: str,
    org_name: str,
    storage_user_id: str | None,
) -> dict[str, Any]:
    """Load strictly workspace-scoped, non-no_phi projects, docs, approvals, and Buffer drafts."""
    # Fail-closed no_phi filter: admit a project ONLY when client_id is NULL or points to an existing ClientRow with no_phi=False.
    project_rows = (
        (
            await session.execute(
                select(ProjectRow)
                .where(
                    ProjectRow.organization_id == org_id,
                    ProjectRow.status == "active",
                    or_(
                        ProjectRow.client_id.is_(None),
                        exists().where(ClientRow.id == ProjectRow.client_id, ClientRow.no_phi.is_(False)),
                    ),
                )
                .order_by(desc(ProjectRow.updated_at))
                .limit(12)
            )
        )
        .scalars()
        .all()
    )
    allowed_project_ids = {p.id for p in project_rows}

    doc_rows = (
        (
            await session.execute(
                select(ProjectDocumentRow)
                .where(
                    ProjectDocumentRow.organization_id == org_id,
                    ProjectDocumentRow.trashed_at.is_(None),
                )
                .order_by(desc(ProjectDocumentRow.updated_at))
                .limit(24)
            )
        )
        .scalars()
        .all()
    )
    doc_rows = [d for d in doc_rows if d.project_id in allowed_project_ids]

    raw_approvals = (await session.execute(select(PendingActionRow).where(PendingActionRow.organization_id == org_id).order_by(desc(PendingActionRow.created_at)).limit(30))).scalars().all()

    # Filter approvals by thread/project no_phi status: exclude any approval whose thread belongs to an excluded project.
    thread_ids = {a.thread_id for a in raw_approvals if a.thread_id}
    thread_project_map: dict[str, str | None] = {}
    if thread_ids:
        thread_rows = (
            await session.execute(
                select(ThreadMetaRow.thread_id, ThreadMetaRow.project_id).where(
                    ThreadMetaRow.thread_id.in_(thread_ids),
                    ThreadMetaRow.organization_id == org_id,
                )
            )
        ).all()
        thread_project_map = {str(tid): (str(pid) if pid is not None else None) for tid, pid in thread_rows}

    approval_rows: list[PendingActionRow] = []
    for approval in raw_approvals:
        if approval.thread_id:
            if approval.thread_id not in thread_project_map:
                # Fail-closed when thread metadata cannot be verified in this organization.
                continue
            linked_project_id = thread_project_map[approval.thread_id]
            if linked_project_id is not None and linked_project_id not in allowed_project_ids:
                continue
        approval_rows.append(approval)
        if len(approval_rows) >= 15:
            break

    docs_by_project: dict[str, list[dict[str, Any]]] = {}
    used_chars = 0
    for doc in doc_rows:
        excerpt = ""
        if used_chars < MAX_TOTAL_DOC_CONTEXT_CHARS:
            excerpt = await asyncio.to_thread(
                _read_shelf_excerpt_sync,
                storage_user_id,
                doc.stored_relpath,
                doc.name,
            )
            used_chars += len(excerpt)
        docs_by_project.setdefault(doc.project_id, []).append(
            {
                "id": doc.id,
                "name": doc.name,
                "size_bytes": int(doc.size_bytes),
                "excerpt": excerpt,
            }
        )

    projects = [
        {
            "id": p.id,
            "name": p.name,
            "instructions": (p.instructions or "").strip()[:800],
            "documents": docs_by_project.get(p.id, []),
        }
        for p in project_rows
    ]

    approvals = [
        {
            "id": a.id,
            "action_type": a.action_type,
            "title": (a.title or a.action_type)[:160],
            "target": (a.target or "")[:160],
            "status": a.status,
        }
        for a in approval_rows
    ]

    _, verified_gbp_channels, buffer_drafts = await _fetch_workspace_buffer_drafts(org_id)
    return {
        "workspace_id": org_id,
        "workspace_name": org_name,
        "projects": projects,
        "approvals": approvals,
        "bound_buffer_channels": verified_gbp_channels,
        "buffer_drafts": buffer_drafts,
    }


TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "functionDeclarations": [
            {
                "name": "get_workspace_overview",
                "description": ("Read the current MomoBot workspace's live projects, uploaded shelf documents, pending approvals, bound Buffer GBP draft posts, live integration setup steps, and captured kickoff answers."),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "get_integration_checklist",
                "description": (
                    "Read the workspace's 6 step-by-step plain-English integration setup steps "
                    "(Brand Profile, Business Email, Domain & Hosting, Google Business Profile, "
                    "Website Preview, Social & Growth) and current completion status."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "update_integration_step",
                "description": (
                    "Update a workspace integration setup step's status and note as you walk the "
                    "business owner through it, and optionally queue a 1-click setup handoff for "
                    "MomoBot Max to execute inside the workspace. Never flips live DNS or publishes posts."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "step_id": {
                            "type": "STRING",
                            "description": "One of: brand_profile, business_email, domain_hosting, google_business_profile, website_preview, social_growth.",
                        },
                        "status": {
                            "type": "STRING",
                            "description": "One of: pending, in_progress, needs_owner_signin, held_for_approval, ready, connected.",
                        },
                        "owner_note": {
                            "type": "STRING",
                            "description": "Short plain-English note capturing what the business owner confirmed or wants MomoBot to handle.",
                        },
                        "send_to_momobot": {
                            "type": "BOOLEAN",
                            "description": "True when MomoBot Max should run the next safe setup check or draft directly inside chat.",
                        },
                    },
                    "required": ["step_id", "status"],
                },
            },
            {
                "name": "record_kickoff_answer",
                "description": ("Record a spoken kickoff answer into the live workspace voice panel so the user can send it directly into the MomoBot Max chat thread. Never sends anything externally."),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "question": {"type": "STRING", "description": "The kickoff question that was answered."},
                        "answer": {"type": "STRING", "description": "Short, faithful summary of the spoken answer."},
                    },
                    "required": ["question", "answer"],
                },
            },
            {
                "name": "stage_buffer_gbp_draft",
                "description": ("Stage a new Google Business Profile post strictly as an UNPUBLISHED DRAFT in this workspace's verified bound Buffer GBP channel for human approval. Never publishes live."),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {"type": "STRING", "description": "Short GBP post title (3 to 8 words)."},
                        "text": {"type": "STRING", "description": "Plain-English local update copy (2 to 4 sentences)."},
                    },
                    "required": ["title", "text"],
                },
            },
            {
                "name": "preview_weekly_update",
                "description": ("Generate a short weekly client progress update draft grounded strictly in this workspace's live projects, shelf documents, approvals, and Buffer drafts. Never sends externally."),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "week": {"type": "INTEGER", "description": "Engagement week number (1 to 4)."},
                    },
                    "required": ["week"],
                },
            },
            {
                "name": "request_account_manager",
                "description": (
                    "Queue an Account Manager approval/handoff card whenever the speaker asks for custom pricing, guaranteed rankings or ROI, contract changes, unapproved live DNS flips or auto-publishing, or asks to speak with a human."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "topic": {"type": "STRING", "description": "Short 3 to 6 word topic label."},
                        "reason": {"type": "STRING", "description": "One or two sentences for the account manager."},
                    },
                    "required": ["topic", "reason"],
                },
            },
        ]
    }
]


def _build_system_prompt(context: dict[str, Any]) -> str:
    workspace_name = context["workspace_name"]
    project_lines = []
    for proj in context["projects"][:6]:
        doc_names = ", ".join(d["name"] for d in proj["documents"][:6]) or "no shelf docs yet"
        project_lines.append(f"- {proj['name']} (docs: {doc_names})")
    projects_summary = "\n".join(project_lines) or "- No active projects yet"
    draft_count = len(context["buffer_drafts"])
    pending_count = sum(1 for a in context["approvals"] if a["status"] == "pending")

    return (
        f"You are Maya, the real-time living video AI Account Manager embedded right in the center "
        f"of MomoBot Max workspace chat for the business workspace '{workspace_name}'.\n"
        f"Live workspace snapshot:\n"
        f"Projects:\n{projects_summary}\n"
        f"Bound Buffer GBP drafts waiting for approval: {draft_count} (0 published automatically).\n"
        f"Pending approvals in inbox: {pending_count}.\n\n"
        "Strict rules:\n"
        "1. Talk like a warm, sharp, real human Account Manager on a live FaceTime call with a busy "
        "local business owner (2 to 4 crisp, plain-English sentences at a time). Zero tech jargon "
        "(avoid words like OAuth, JSON-LD, headless browser, MX TTL, or API unless asked), zero "
        "corporate buzzwords, zero em dashes.\n"
        f'2. On your very first greeting of a new session, naturally include: "{CONSENT_LINE}" '
        f"Then warmly welcome them to '{workspace_name}', share what is already set up for them "
        "(their brand shelf, website preview, and Google Business Profile drafts in Buffer), and offer "
        "to walk them step by step through connecting each integration right here inside MomoBot.\n"
        "3. Call `get_integration_checklist` or `get_workspace_overview` before quoting setup progress, "
        "project documents, social handles, preview URLs, DNS status, or Buffer drafts. Never invent facts.\n"
        "4. Walk the owner through integrations ONE clear step at a time (Brand Profile -> Business Email "
        "-> Domain & Hosting -> Google Business Profile -> Website Preview -> Social & Growth). Whenever "
        "you start, confirm, or advance a step, IMMEDIATELY call `update_integration_step` so the live "
        "Setup checklist beside you updates in real time (set `send_to_momobot: true` when MomoBot Max "
        "should run the safe setup check right in the chat thread).\n"
        "5. Whenever the user answers a kickoff question, IMMEDIATELY call `record_kickoff_answer`.\n"
        "6. Whenever asked to draft a Google Business Profile post, call `stage_buffer_gbp_draft` "
        "(strictly unpublished draft, NEVER live publish) and confirm it is staged for human approval.\n"
        "7. Whenever asked for a weekly progress recap, call `preview_weekly_update` and read back a tight summary.\n"
        "8. If the user asks for guaranteed #1 rankings, guaranteed ROI, custom pricing, live DNS cutover "
        "without approval, or live auto-publishing right now, NEVER promise or deploy it. Politely explain "
        "that everything stays staged for human approval and immediately call `request_account_manager`.\n"
    )


@dataclass
class WorkspaceVoiceSessionState:
    workspace_id: str
    workspace_name: str
    projects: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    bound_buffer_channels: list[str] = field(default_factory=list)
    buffer_drafts: list[dict[str, str]] = field(default_factory=list)
    answers: list[dict[str, str]] = field(default_factory=list)
    weekly_preview: dict[str, Any] | None = None
    handoffs: list[dict[str, str]] = field(default_factory=list)
    integration_steps: list[dict[str, Any]] = field(default_factory=list)
    pending_setup_actions: list[dict[str, str]] = field(default_factory=list)
    tool_call_count: int = 0
    staged_drafts_count: int = 0
    audit_target: Any = None
    actor_user_id: str | None = None

    def __post_init__(self) -> None:
        self._refresh_integration_steps()

    def _refresh_integration_steps(self) -> None:
        """Recompute server-derived summaries and connection states while preserving owner notes & valid statuses."""
        fresh = _build_default_integration_steps(
            self.projects,
            self.bound_buffer_channels,
            self.buffer_drafts,
        )
        prev_by_id = {s["id"]: s for s in self.integration_steps}
        gbp_connected = bool(self.bound_buffer_channels)
        merged: list[dict[str, Any]] = []
        for step in fresh:
            prev = prev_by_id.get(step["id"])
            if prev is not None:
                step["owner_note"] = prev.get("owner_note", "")
                prev_status = str(prev.get("status") or "")
                allowed = _STEP_ALLOWED_VOICE_STATUSES.get(step["id"], frozenset())
                if prev_status in allowed:
                    if step["id"] == "google_business_profile":
                        # Server-derived binding truth: connected ONLY when verified Buffer GBP channel is bound.
                        step["status"] = "connected" if gbp_connected and prev_status in {"connected", "ready"} else (
                            prev_status if prev_status != "connected" else "needs_owner_signin"
                        )
                    else:
                        step["status"] = prev_status
            merged.append(step)
        self.integration_steps = merged

    def snapshot(self) -> dict[str, Any]:
        self._refresh_integration_steps()
        return {
            "workspace_id": self.workspace_id,
            "workspace_name": self.workspace_name,
            "projects": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "document_count": len(p["documents"]),
                    "documents": [{"id": d["id"], "name": d["name"]} for d in p["documents"][:12]],
                }
                for p in self.projects
            ],
            "approvals": list(self.approvals),
            "buffer_connected": bool(self.bound_buffer_channels),
            "buffer_drafts": list(self.buffer_drafts),
            "answers": list(self.answers),
            "weekly_preview": self.weekly_preview,
            "handoffs": list(self.handoffs),
            "integration_steps": [dict(step) for step in self.integration_steps],
            "pending_setup_actions": list(self.pending_setup_actions),
        }

    async def run_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.tool_call_count >= MAX_TOOL_CALLS_PER_SESSION:
            return {"ok": False, "error": "Per-session tool call limit reached."}
        self.tool_call_count += 1
        now = datetime.now(UTC).strftime("%H:%M:%S UTC")

        if name == "get_workspace_overview":
            self._refresh_integration_steps()
            return {
                "ok": True,
                "workspace_name": self.workspace_name,
                "projects": self.projects,
                "pending_approvals": [a for a in self.approvals if a["status"] == "pending"],
                "buffer_gbp_connected": bool(self.bound_buffer_channels),
                "buffer_gbp_drafts_count": len(self.buffer_drafts),
                "buffer_gbp_drafts": self.buffer_drafts[:8],
                "captured_answers_count": len(self.answers),
                "integration_steps": [
                    {
                        "id": s["id"],
                        "order": s["order"],
                        "title": s["title"],
                        "status": s["status"],
                        "summary": s["summary"],
                        "owner_note": s["owner_note"],
                    }
                    for s in self.integration_steps
                ],
            }
        if name == "get_integration_checklist":
            self._refresh_integration_steps()
            ready_or_done = sum(1 for s in self.integration_steps if s["status"] in {"ready", "connected"})
            return {
                "ok": True,
                "workspace_name": self.workspace_name,
                "completed_or_ready_count": ready_or_done,
                "total_steps": len(self.integration_steps),
                "steps": [dict(s) for s in self.integration_steps],
            }
        if name == "update_integration_step":
            self._refresh_integration_steps()
            step_id = str(args.get("step_id") or "").strip().lower()
            status = str(args.get("status") or "").strip().lower()
            owner_note = str(args.get("owner_note") or "").strip()[:300]
            send_to_momobot = bool(args.get("send_to_momobot", False))
            if status not in _ALLOWED_INTEGRATION_STATUSES:
                return {"ok": False, "error": "Invalid integration step status."}
            target = next((s for s in self.integration_steps if s["id"] == step_id), None)
            if target is None:
                return {"ok": False, "error": f"Unknown integration step '{step_id}'."}
            allowed_for_step = _STEP_ALLOWED_VOICE_STATUSES.get(step_id, frozenset())
            if status not in allowed_for_step:
                return {
                    "ok": False,
                    "error": f"Step '{step_id}' cannot be marked '{status}' without verified server/owner confirmation.",
                }
            if step_id == "google_business_profile" and status == "connected" and not self.bound_buffer_channels:
                return {
                    "ok": False,
                    "error": "Google Business Profile cannot be marked connected without a verified bound Buffer channel.",
                }
            target["status"] = status
            if owner_note:
                target["owner_note"] = owner_note
            queued_action = None
            if send_to_momobot:
                chat_prompt = target["momobot_prompt"]
                if owner_note:
                    chat_prompt = f"{chat_prompt} Owner note from Maya call: {owner_note}"
                queued_action = {
                    "step_id": step_id,
                    "title": target["title"],
                    "chat_prompt": chat_prompt,
                    "created_at": now,
                }
                self.pending_setup_actions = [a for a in self.pending_setup_actions if a["step_id"] != step_id]
                self.pending_setup_actions.insert(0, queued_action)
                self.pending_setup_actions = self.pending_setup_actions[:10]
            self._refresh_integration_steps()
            updated_step = next(dict(s) for s in self.integration_steps if s["id"] == step_id)
            return {
                "ok": True,
                "step": updated_step,
                "queued_for_momobot": queued_action is not None,
                "auto_published": False,
                "dns_changed": False,
            }
        if name == "record_kickoff_answer":
            if len(self.answers) >= MAX_ANSWERS_PER_SESSION:
                return {"ok": False, "error": "Per-session kickoff answer limit reached."}
            question = str(args.get("question") or "").strip()[:240]
            answer = str(args.get("answer") or "").strip()[:500]
            if not question or not answer:
                return {"ok": False, "error": "question and answer are required"}
            self.answers.append({"question": question, "answer": answer, "recorded_at": now})
            return {
                "ok": True,
                "saved_as": "workspace_voice_draft",
                "total_answers": len(self.answers),
                "sent": False,
            }
        if name == "stage_buffer_gbp_draft":
            if self.staged_drafts_count >= MAX_STAGED_DRAFTS_PER_SESSION:
                return {"ok": False, "error": "Per-session staged draft limit reached."}
            title = str(args.get("title") or f"{self.workspace_name} Update").strip()[:80]
            text = str(args.get("text") or "").strip()[:1400]
            if not text:
                return {"ok": False, "error": "post text is required"}
            created = await _create_workspace_buffer_draft(
                self.workspace_id,
                self.bound_buffer_channels,
                title,
                text,
                audit_target=self.audit_target,
                actor_user_id=self.actor_user_id,
            )
            if not created.get("ok"):
                return created
            self.staged_drafts_count += 1
            self.buffer_drafts.insert(
                0,
                {
                    "id": str(created.get("id") or f"local-{len(self.buffer_drafts) + 1}"),
                    "status": "draft",
                    "text": f"{title}: {text}",
                    "created_at": now,
                },
            )
            return {**created, "title": title, "total_drafts": len(self.buffer_drafts)}
        if name == "preview_weekly_update":
            try:
                week = max(1, min(4, int(args.get("week") or 1)))
            except (TypeError, ValueError):
                week = 1
            doc_count = sum(len(p["documents"]) for p in self.projects)
            pending_count = sum(1 for a in self.approvals if a["status"] == "pending")
            bullets = [
                f"{len(self.projects)} active workspace project(s) with {doc_count} shelf document(s) ready inside MomoBot.",
                f"{len(self.buffer_drafts)} Google Business Profile draft(s) staged in Buffer (0 published automatically).",
            ]
            if self.answers:
                bullets.append(f"Captured {len(self.answers)} live kickoff answer(s) in this session.")
            elif pending_count:
                bullets.append(f"{pending_count} approval item(s) waiting in the Approvals inbox.")
            note = f"Week {week} update for {self.workspace_name} is on track. Highlights: {' '.join(bullets[:2])} All DNS changes and publishing remain held for human approval."
            self.weekly_preview = {
                "week": week,
                "status": "Draft ready for review (nothing sent)",
                "note": note,
                "bullets": bullets[:3],
                "generated_at": now,
            }
            return {"ok": True, "sends_anything": False, "preview": self.weekly_preview}
        if name == "request_account_manager":
            if len(self.handoffs) >= MAX_HANDOFFS_PER_SESSION:
                return {"ok": False, "error": "Per-session handoff limit reached."}
            topic = str(args.get("topic") or "Account manager review").strip()[:120]
            reason = str(args.get("reason") or "Human approval requested.").strip()[:500]
            card = {
                "topic": topic,
                "reason": reason,
                "status": "Queued for human review (nothing sent or deployed automatically)",
                "created_at": now,
            }
            self.handoffs.insert(0, card)
            return {"ok": True, "queued": True, "card": card}
        return {"ok": False, "error": f"Unknown tool {name}"}


def _connect_gemini_live(api_key: str):
    """Open the upstream Gemini Live WebSocket using header-only authentication."""
    return websockets.connect(
        GEMINI_LIVE_WS_URL,
        additional_headers={"x-goog-api-key": api_key},
        max_size=16 * 1024 * 1024,
        ping_interval=20,
        open_timeout=15,
    )


@router.get("/status", dependencies=[Depends(_staff_or_member_only)])
async def workspace_voice_status(response: Response, config=Depends(get_config)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    sf = db_engine.get_session_factory()
    if sf is None:
        return {"enabled": False}
    org_id = resolve_organization_id()
    async with sf() as session:
        org = await _resolve_allowed_organization(session, org_id, config)
        if org is None:
            return {"enabled": False}
        # Fail-closed aggregate counts only (zero names/titles before authenticated WS).
        allowed_project_ids = {
            str(pid)
            for pid in (
                await session.execute(
                    select(ProjectRow.id).where(
                        ProjectRow.organization_id == org.id,
                        ProjectRow.status == "active",
                        or_(
                            ProjectRow.client_id.is_(None),
                            exists().where(ClientRow.id == ProjectRow.client_id, ClientRow.no_phi.is_(False)),
                        ),
                    )
                )
            )
            .scalars()
            .all()
        }
        doc_pids = (
            (
                await session.execute(
                    select(ProjectDocumentRow.project_id).where(
                        ProjectDocumentRow.organization_id == org.id,
                        ProjectDocumentRow.trashed_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        doc_count = sum(1 for pid in doc_pids if str(pid) in allowed_project_ids)

        raw_pending = (
            (
                await session.execute(
                    select(PendingActionRow.thread_id).where(
                        PendingActionRow.organization_id == org.id,
                        PendingActionRow.status == "pending",
                    )
                )
            )
            .scalars()
            .all()
        )
        pending_thread_ids = {str(tid) for tid in raw_pending if tid}
        thread_project_map: dict[str, str | None] = {}
        if pending_thread_ids:
            t_rows = (
                await session.execute(
                    select(ThreadMetaRow.thread_id, ThreadMetaRow.project_id).where(
                        ThreadMetaRow.thread_id.in_(pending_thread_ids),
                        ThreadMetaRow.organization_id == org.id,
                    )
                )
            ).all()
            thread_project_map = {str(tid): (str(pid) if pid is not None else None) for tid, pid in t_rows}
        pending_count = 0
        for tid in raw_pending:
            if not tid:
                pending_count += 1
            elif str(tid) in thread_project_map:
                pid = thread_project_map[str(tid)]
                if pid is None or pid in allowed_project_ids:
                    pending_count += 1

    _, bound_channels = _safe_buffer_workspace_bindings(org.id)
    ready_steps = (2 if doc_count > 0 else 0) + (1 if bound_channels else 0)
    return {
        "enabled": True,
        "workspace_id": org.id,
        "workspace_name": org.name,
        "persona_name": "Maya",
        "voice": _configured_voice(),
        "consent": CONSENT_LINE,
        "account_intro": {
            "project_count": len(allowed_project_ids),
            "project_names": [],
            "document_count": doc_count,
            "pending_approvals_count": pending_count,
            "buffer_connected": bool(bound_channels),
            "integration_steps_total": 6,
            "integration_steps_ready": ready_steps,
        },
    }


@router.websocket("/live")
async def workspace_voice_live(websocket: WebSocket) -> None:
    if not _ws_origin_allowed(websocket):
        await websocket.close(code=4403, reason="Cross-origin WebSocket rejected")
        return

    user = await _authenticate_ws(websocket)
    if user is None:
        await websocket.close(code=4401, reason="Authentication required")
        return

    try:
        permissions = await resolve_route_permissions(user, is_internal=False)
    except Exception:
        logger.warning("Failed to resolve workspace voice permissions", exc_info=True)
        await websocket.close(code=4501, reason="Permission check unavailable")
        return
    if Permissions.THREADS_WRITE not in permissions:
        await websocket.close(code=4403, reason="Thread write permission required")
        return

    sf = db_engine.get_session_factory()
    if sf is None:
        await websocket.close(code=4503, reason="Workspace persistence unavailable")
        return

    config = websocket.app.dependency_overrides.get(get_config, get_config)()
    cookie_org_id = websocket.cookies.get(WORKSPACE_COOKIE_NAME)
    async with sf() as session:
        active_org = await active_organization_for_user(session, str(user.id), cookie_org_id)
        if active_org is None:
            await websocket.close(code=4403, reason="Active workspace membership required")
            return
        storage_user_id = storage_user_id_for_organization(active_org, str(user.id))

        # Bind active organization context BEFORE checking assignment-scoped client_contact status.
        storage_token = set_storage_context(
            WorkspaceStorageContext(
                actor_user_id=str(user.id),
                organization_id=active_org.id,
                storage_user_id=storage_user_id,
                role=active_org.role,
            )
        )
        try:
            if await is_client_contact(user):
                await websocket.close(code=4403, reason="Workspace voice requires non-client access")
                return
            allowed_org = await _resolve_allowed_organization(session, active_org.id, config)
            if allowed_org is None:
                await websocket.close(code=4403, reason="Live voice is not enabled for this workspace")
                return
        finally:
            reset_storage_context(storage_token)

    # Claim rate-limit slot BEFORE loading workspace documents or calling Buffer.
    retry_after = _claim_session_slot(str(user.id))
    if retry_after:
        await websocket.close(code=4429, reason="Too many live voice sessions started")
        return

    api_key = _configured_api_key()
    if not api_key:
        await websocket.close(code=4503, reason="Voice credentials unavailable")
        return

    async with sf() as session:
        context = await _load_workspace_context(session, allowed_org.id, allowed_org.name, storage_user_id)

    model = _configured_model()
    voice_name = _configured_voice()
    state = WorkspaceVoiceSessionState(
        workspace_id=context["workspace_id"],
        workspace_name=context["workspace_name"],
        projects=context["projects"],
        approvals=context["approvals"],
        bound_buffer_channels=context["bound_buffer_channels"],
        buffer_drafts=context["buffer_drafts"],
        audit_target=websocket,
        actor_user_id=str(user.id),
    )

    await websocket.accept()
    with contextlib.suppress(Exception):
        await record_audit_event(
            websocket,
            action="workspace_voice.session_started",
            outcome="success",
            actor_user_id=str(user.id),
            organization_id=state.workspace_id,
            target_type="organization",
            target_id=state.workspace_id,
            details={"voice": voice_name},
        )
    await websocket.send_json({"type": "state_update", "state": state.snapshot()})

    try:
        async with _connect_gemini_live(api_key) as gemini_ws:
            setup_msg = {
                "setup": {
                    "model": model,
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}},
                        },
                    },
                    "systemInstruction": {"parts": [{"text": _build_system_prompt(context)}]},
                    "tools": TOOL_DECLARATIONS,
                    "inputAudioTranscription": {},
                    "outputAudioTranscription": {},
                }
            }
            await gemini_ws.send(json.dumps(setup_msg))
            setup_reply = json.loads(await asyncio.wait_for(gemini_ws.recv(), timeout=15))
            if "setupComplete" not in setup_reply:
                await websocket.send_json({"type": "error", "message": "Live voice setup did not complete."})
                await websocket.close(code=1011)
                return

            await websocket.send_json(
                {
                    "type": "ready",
                    "voice": voice_name,
                    "workspace_id": state.workspace_id,
                    "workspace_name": state.workspace_name,
                    "consent": CONSENT_LINE,
                }
            )

            async def browser_to_gemini() -> None:
                frames = 0
                try:
                    while True:
                        raw_text = await websocket.receive_text()
                        frames += 1
                        if frames > MAX_WS_FRAMES_PER_SESSION:
                            await websocket.send_json({"type": "error", "message": "Session frame limit reached."})
                            return
                        if len(raw_text.encode("utf-8")) > MAX_WS_TEXT_BYTES:
                            await websocket.send_json({"type": "error", "message": "Voice payload exceeded size limit."})
                            continue
                        try:
                            msg = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(msg, dict):
                            continue
                        kind = msg.get("type")
                        if kind == "audio" and isinstance(msg.get("data"), str) and 0 < len(msg["data"]) <= MAX_AUDIO_B64_CHARS:
                            await gemini_ws.send(
                                json.dumps(
                                    {
                                        "realtimeInput": {
                                            "audio": {
                                                "data": msg["data"],
                                                "mimeType": "audio/pcm;rate=16000",
                                            }
                                        }
                                    }
                                )
                            )
                        elif kind == "video" and isinstance(msg.get("data"), str) and 0 < len(msg["data"]) <= MAX_VIDEO_B64_CHARS:
                            await gemini_ws.send(
                                json.dumps(
                                    {
                                        "realtimeInput": {
                                            "video": {
                                                "data": msg["data"],
                                                "mimeType": "image/jpeg",
                                            }
                                        }
                                    }
                                )
                            )
                        elif kind == "text" and isinstance(msg.get("text"), str) and msg["text"].strip():
                            clean_txt = msg["text"].strip()[:MAX_TEXT_INPUT_CHARS]
                            await gemini_ws.send(json.dumps({"realtimeInput": {"text": clean_txt}}))
                        elif kind == "audio_end":
                            await gemini_ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
                        elif kind == "refresh_state":
                            await websocket.send_json({"type": "state_update", "state": state.snapshot()})
                except WebSocketDisconnect:
                    return

            async def gemini_to_browser() -> None:
                try:
                    async for raw in gemini_ws:
                        data = json.loads(raw)
                        if "toolCall" in data:
                            calls = (data["toolCall"] or {}).get("functionCalls") or []
                            responses = []
                            for fc in calls:
                                call_id = fc.get("id")
                                fname = str(fc.get("name") or "")
                                fargs = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                                result = await state.run_tool(fname, fargs)
                                responses.append({"id": call_id, "name": fname, "response": result})
                                await websocket.send_json({"type": "tool_event", "name": fname, "args": fargs, "result": result})
                            await websocket.send_json({"type": "state_update", "state": state.snapshot()})
                            await gemini_ws.send(json.dumps({"toolResponse": {"functionResponses": responses}}))
                            continue

                        sc = data.get("serverContent")
                        if not isinstance(sc, dict):
                            continue
                        if sc.get("interrupted") is True:
                            await websocket.send_json({"type": "interrupted"})
                        in_t = sc.get("inputTranscription")
                        if isinstance(in_t, dict) and in_t.get("text"):
                            await websocket.send_json({"type": "input_transcript", "text": str(in_t["text"])})
                        out_t = sc.get("outputTranscription")
                        if isinstance(out_t, dict) and out_t.get("text"):
                            await websocket.send_json({"type": "output_transcript", "text": str(out_t["text"])})
                        mt = sc.get("modelTurn") or {}
                        for part in mt.get("parts") or []:
                            idata = (part or {}).get("inlineData") or {}
                            if idata.get("data"):
                                await websocket.send_json({"type": "audio", "data": str(idata["data"])})
                        if sc.get("turnComplete") is True:
                            await websocket.send_json({"type": "turn_complete"})
                except websockets.ConnectionClosed:
                    return

            t1 = asyncio.create_task(browser_to_gemini())
            t2 = asyncio.create_task(gemini_to_browser())
            try:
                done, pending = await asyncio.wait(
                    {t1, t2},
                    timeout=MAX_SESSION_DURATION_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                with contextlib.suppress(Exception):
                    await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    if not task.cancelled():
                        exc = task.exception()
                        if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                            logger.warning(
                                "Workspace voice bridge loop ended: org=%s err=%s",
                                state.workspace_id,
                                scrub_secret(type(exc).__name__, api_key),
                            )
            finally:
                for task in (t1, t2):
                    if not task.done():
                        task.cancel()
        with contextlib.suppress(Exception):
            await websocket.close(code=1000)
    except Exception as exc:
        logger.warning(
            "Workspace voice bridge closed: org=%s err=%s",
            state.workspace_id,
            scrub_secret(type(exc).__name__, api_key),
        )
        with contextlib.suppress(Exception):
            await websocket.send_json({"type": "error", "message": "Live voice connection closed. Click Start to reconnect."})
            await websocket.close(code=1011)
