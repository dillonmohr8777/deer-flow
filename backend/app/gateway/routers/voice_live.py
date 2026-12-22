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
import base64
import contextlib
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
from deerflow.config.extensions_config import ExtensionsConfig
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
from deerflow.mcp.composio_sessions import ConnectManager, composio_browser_origin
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
    reset_current_user,
    reset_storage_context,
    resolve_organization_id,
    set_current_user,
    set_storage_context,
)

logger = logging.getLogger(__name__)

GEMINI_LIVE_API_KEY_ENV = "MOMOBOT_GEMINI_LIVE_API_KEY"
GEMINI_LIVE_ALLOWED_ORGS_ENV = "MOMOBOT_GEMINI_LIVE_ALLOWED_ORGS"
GEMINI_LIVE_MODEL_ENV = "MOMOBOT_GEMINI_LIVE_MODEL"
GEMINI_LIVE_VOICE_ENV = "MOMOBOT_GEMINI_LIVE_VOICE"
GEMINI_LIVE_THINKING_LEVEL_ENV = "MOMOBOT_GEMINI_LIVE_THINKING_LEVEL"
GEMINI_LIVE_SILENCE_MS_ENV = "MOMOBOT_GEMINI_LIVE_SILENCE_MS"
GEMINI_LIVE_PREFIX_PADDING_MS_ENV = "MOMOBOT_GEMINI_LIVE_PREFIX_PADDING_MS"
GOOGLE_PAGESPEED_API_KEY_ENV = "MOMOBOT_GOOGLE_PAGESPEED_API_KEY"
GOOGLE_YOUTUBE_API_KEY_ENV = "MOMOBOT_GOOGLE_YOUTUBE_API_KEY"
GOOGLE_SAFEBROWSING_API_KEY_ENV = "MOMOBOT_GOOGLE_SAFEBROWSING_API_KEY"
GOOGLE_CRUX_API_KEY_ENV = "MOMOBOT_GOOGLE_CRUX_API_KEY"

DEFAULT_GEMINI_LIVE_MODEL = "models/gemini-4-live"
DEFAULT_GEMINI_LIVE_VOICE = "Aoede"
DEFAULT_GEMINI_LIVE_THINKING_LEVEL = "MINIMAL"
ALLOWED_GEMINI_LIVE_THINKING_LEVELS = frozenset({"MINIMAL", "LOW", "MEDIUM", "HIGH"})
DEFAULT_VAD_PREFIX_PADDING_MS = 60
DEFAULT_VAD_SILENCE_DURATION_MS = 320
MIN_VAD_PREFIX_PADDING_MS = 20
MAX_VAD_PREFIX_PADDING_MS = 300
MIN_VAD_SILENCE_DURATION_MS = 200
MAX_VAD_SILENCE_DURATION_MS = 1_500
GEMINI_LIVE_WS_URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
GOOGLE_PAGESPEED_API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
GOOGLE_YOUTUBE_CHANNELS_API_URL = "https://www.googleapis.com/youtube/v3/channels"
GOOGLE_SAFEBROWSING_API_URL = "https://safebrowsing.googleapis.com/v4/threatMatches:find"
GOOGLE_PUBLIC_DNS_URL = "https://dns.google/resolve"

CONSENT_LINE = "Hi, I'm Maya, your Momentum Digital AI Account Manager inside MomoBot Max. This conversation is transcribed for your team to review, and no audio or video is recorded."

MAX_WS_TEXT_BYTES = 262_144
MAX_AUDIO_B64_CHARS = 196_608
MAX_AUDIO_RAW_BYTES = 147_456
MAX_VIDEO_B64_CHARS = 220_000
MIN_VIDEO_FRAME_INTERVAL_SECONDS = 0.45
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
MAX_GOOGLE_CONNECT_PROMPTS_PER_SESSION = 20
# Sized for low-latency 20-32ms audio framing across a full 30-minute session.
MAX_WS_FRAMES_PER_SESSION = 120_000
STARTUP_OAUTH_TIMEOUT_SECONDS = 2.0
BUFFER_GQL_TIMEOUT_SECONDS = 6.0

_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_YOUTUBE_HANDLE_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}$")
_BLOCKED_DOMAIN_SUFFIXES = (".local", ".localhost", ".internal", ".home.arpa", ".lan", ".localdomain")

_GOOGLE_OAUTH_TOOLKITS: tuple[dict[str, str], ...] = (
    {"toolkit": "gmail", "label": "Gmail", "description": "Business email inbox, triage, and draft replies"},
    {"toolkit": "googlecalendar", "label": "Google Calendar", "description": "Workshops, client meetings, and calendar checks"},
    {"toolkit": "googledrive", "label": "Google Drive", "description": "Brand kits, logos, and shared campaign folders"},
    {"toolkit": "googlesheets", "label": "Google Sheets", "description": "Lead trackers, KPI sheets, and rosters"},
    {"toolkit": "googledocs", "label": "Google Docs", "description": "Launch briefs, proposals, and recap notes"},
    {"toolkit": "google_analytics", "label": "Google Analytics 4", "description": "Website visitors, conversions, and traffic sources"},
    {"toolkit": "google_search_console", "label": "Google Search Console", "description": "Google search clicks, indexing, and local queries"},
    {"toolkit": "googleads", "label": "Google Ads", "description": "Search ad campaigns, spend, and conversion tracking"},
)
_GOOGLE_OAUTH_META_BY_ID: dict[str, dict[str, str]] = {item["toolkit"]: item for item in _GOOGLE_OAUTH_TOOLKITS}
_GOOGLE_OAUTH_TOOLKIT_IDS: frozenset[str] = frozenset(_GOOGLE_OAUTH_META_BY_ID)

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
    google_oauth_toolkits: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build the 6 plain-English business-owner integration steps from live workspace state."""
    doc_count = sum(len(p.get("documents") or []) for p in projects)
    has_docs = doc_count > 0
    gbp_connected = bool(bound_buffer_channels)
    draft_count = len(buffer_drafts)
    gmail_connected = any(
        item.get("toolkit") == "gmail" and bool(item.get("connected"))
        for item in (google_oauth_toolkits or [])
    )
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
            "status": "connected" if gmail_connected else "needs_owner_signin",
            "summary": (
                "Gmail is connected inside MomoBot. Verify email DNS records before touching hosting."
                if gmail_connected
                else "Connect your business email account and verify MX email records before touching DNS."
            ),
            "owner_action": (
                "Gmail is connected; ask Maya to run a live email DNS check before flipping hosting."
                if gmail_connected
                else "Sign in to your business Google account once so MomoBot can verify the mailbox."
            ),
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


def _configured_thinking_level() -> str:
    """Return validated Gemini 4 Live thinking level; defaults to MINIMAL for fastest TTFA."""
    raw = os.environ.get(GEMINI_LIVE_THINKING_LEVEL_ENV, DEFAULT_GEMINI_LIVE_THINKING_LEVEL).strip().upper()
    if raw in ALLOWED_GEMINI_LIVE_THINKING_LEVELS:
        return raw
    return DEFAULT_GEMINI_LIVE_THINKING_LEVEL


def _configured_bounded_ms(env_name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(lo, min(hi, val))


def _configured_vad_prefix_padding_ms() -> int:
    return _configured_bounded_ms(
        GEMINI_LIVE_PREFIX_PADDING_MS_ENV,
        DEFAULT_VAD_PREFIX_PADDING_MS,
        MIN_VAD_PREFIX_PADDING_MS,
        MAX_VAD_PREFIX_PADDING_MS,
    )


def _configured_vad_silence_duration_ms() -> int:
    return _configured_bounded_ms(
        GEMINI_LIVE_SILENCE_MS_ENV,
        DEFAULT_VAD_SILENCE_DURATION_MS,
        MIN_VAD_SILENCE_DURATION_MS,
        MAX_VAD_SILENCE_DURATION_MS,
    )


def _build_gemini_live_setup(
    *,
    model: str,
    voice_name: str,
    system_prompt: str,
    thinking_level: str | None = None,
    prefix_padding_ms: int | None = None,
    silence_duration_ms: int | None = None,
) -> dict[str, Any]:
    """Build Gemini 4 Live BidiGenerateContent setup tuned for lowest latency & instant barge-in."""
    level = (thinking_level or _configured_thinking_level()).strip().upper()
    if level not in ALLOWED_GEMINI_LIVE_THINKING_LEVELS:
        level = DEFAULT_GEMINI_LIVE_THINKING_LEVEL
    prefix_ms = (
        max(MIN_VAD_PREFIX_PADDING_MS, min(MAX_VAD_PREFIX_PADDING_MS, int(prefix_padding_ms)))
        if prefix_padding_ms is not None
        else _configured_vad_prefix_padding_ms()
    )
    silence_ms = (
        max(MIN_VAD_SILENCE_DURATION_MS, min(MAX_VAD_SILENCE_DURATION_MS, int(silence_duration_ms)))
        if silence_duration_ms is not None
        else _configured_vad_silence_duration_ms()
    )
    return {
        "setup": {
            "model": model,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}},
                },
                "thinkingConfig": {
                    "thinkingLevel": level,
                },
            },
            "proactivity": {
                "proactiveAudio": True,
                "proactiveVideo": True,
            },
            "realtimeInputConfig": {
                "activityHandling": "START_OF_ACTIVITY_INTERRUPTS",
                "automaticActivityDetection": {
                    "disabled": False,
                    "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                    "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
                    "prefixPaddingMs": prefix_ms,
                    "silenceDurationMs": silence_ms,
                },
            },
            "contextWindowCompression": {
                "slidingWindow": {},
            },
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "tools": TOOL_DECLARATIONS,
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
        }
    }


def _configured_google_key(env_name: str) -> str:
    return os.environ.get(env_name, "").strip()


def _configured_google_api_capabilities() -> dict[str, bool]:
    return {
        "pagespeed": bool(_configured_google_key(GOOGLE_PAGESPEED_API_KEY_ENV)),
        "youtube": bool(_configured_google_key(GOOGLE_YOUTUBE_API_KEY_ENV)),
        "safebrowsing": bool(_configured_google_key(GOOGLE_SAFEBROWSING_API_KEY_ENV)),
        "crux": bool(_configured_google_key(GOOGLE_CRUX_API_KEY_ENV)),
        "public_dns": True,
    }


def _scrub_all_secrets(text: str) -> str:
    cleaned = text
    for env_name in (
        GEMINI_LIVE_API_KEY_ENV,
        BUFFER_API_KEY_ENV,
        GOOGLE_PAGESPEED_API_KEY_ENV,
        GOOGLE_YOUTUBE_API_KEY_ENV,
        GOOGLE_SAFEBROWSING_API_KEY_ENV,
        GOOGLE_CRUX_API_KEY_ENV,
    ):
        secret = os.environ.get(env_name, "").strip()
        if secret:
            cleaned = scrub_secret(cleaned, secret)
    return cleaned


def _default_google_oauth_rows(reason: str = "connect_disabled") -> list[dict[str, Any]]:
    return [
        {
            "toolkit": item["toolkit"],
            "label": item["label"],
            "description": item["description"],
            "connected": False,
            "connectable": False,
            "reason": reason,
        }
        for item in _GOOGLE_OAUTH_TOOLKITS
    ]


async def _fetch_google_oauth_status(
    user: Any,
    active_org: Any,
    storage_user_id: str | None,
    *,
    timeout: float = 4.0,
) -> list[dict[str, Any]]:
    """Read live per-actor Google OAuth status via MomoBot's browser-origin ConnectManager."""
    if user is None or active_org is None or not storage_user_id:
        return _default_google_oauth_rows()
    user_token = set_current_user(user)
    storage_token = None
    try:
        storage_token = set_storage_context(
            WorkspaceStorageContext(
                actor_user_id=str(user.id),
                organization_id=str(active_org.id),
                storage_user_id=storage_user_id,
                role=getattr(active_org, "role", None),
            )
        )
        with composio_browser_origin():
            ext_config = await asyncio.to_thread(ExtensionsConfig.from_file)
            if not ext_config.composio_me.enabled:
                return _default_google_oauth_rows("connect_disabled")
            raw_rows = await asyncio.wait_for(ConnectManager(ext_config).status(), timeout=timeout)
        by_slug = {str(row.get("toolkit") or ""): row for row in raw_rows if isinstance(row, dict)}
        result: list[dict[str, Any]] = []
        for meta in _GOOGLE_OAUTH_TOOLKITS:
            slug = meta["toolkit"]
            live = by_slug.get(slug)
            result.append(
                {
                    "toolkit": slug,
                    "label": meta["label"],
                    "description": meta["description"],
                    "connected": bool(live.get("connected")) if live else False,
                    "connectable": bool(live.get("connectable")) if live else False,
                    "reason": live.get("reason") if live else "not_configured",
                }
            )
        return result
    except Exception as exc:
        logger.debug("Workspace voice Google OAuth status fallback: %s", type(exc).__name__)
        return _default_google_oauth_rows("connect_unavailable")
    finally:
        if storage_token is not None:
            reset_storage_context(storage_token)
        reset_current_user(user_token)


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.sixtofour is not None and not _is_public_ip(str(addr.sixtofour)):
            return False
        elif addr.teredo is not None and any(not _is_public_ip(str(t)) for t in addr.teredo):
            return False
    return bool(
        addr.is_global
        and not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        )
    )


def _validate_public_domain(raw_domain: str) -> str | None:
    cleaned = str(raw_domain or "").strip().lower()
    if not cleaned:
        return None
    if "://" in cleaned:
        parsed = urlsplit(cleaned)
        cleaned = (parsed.hostname or "").strip().lower()
    else:
        cleaned = cleaned.split("/", 1)[0].split(":", 1)[0].strip().lower()
    cleaned = cleaned.rstrip(".")
    if not cleaned or len(cleaned) > 253 or cleaned == "localhost":
        return None
    if any(cleaned.endswith(suffix) for suffix in _BLOCKED_DOMAIN_SUFFIXES):
        return None
    try:
        ipaddress.ip_address(cleaned)
        return None
    except ValueError:
        pass
    if not _DOMAIN_RE.fullmatch(cleaned):
        return None
    return cleaned


def _resolve_host_public_sync(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    return all(_is_public_ip(str(info[4][0])) for info in infos)


async def _validate_public_https_url(raw_url: str) -> tuple[str | None, str | None]:
    candidate = str(raw_url or "").strip()
    if not candidate or len(candidate) > 256:
        return None, "Provide a valid public website URL under 256 characters."
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"}:
        return None, "Only public http or https website URLs can be audited."
    if parsed.username is not None or parsed.password is not None:
        return None, "URLs with embedded credentials are not allowed."
    host = _validate_public_domain(parsed.hostname or "")
    if not host:
        return None, "Only public domain names can be audited (private or local hosts are blocked)."
    if parsed.port is not None and parsed.port not in {80, 443}:
        return None, "Only standard web ports (80/443) can be audited."
    is_public = await asyncio.to_thread(_resolve_host_public_sync, host)
    if not is_public:
        return None, "That hostname could not be verified as a public internet address."
    return candidate, None


async def _run_google_pagespeed_and_safebrowsing(url: str, strategy: str = "mobile") -> dict[str, Any]:
    clean_url, err = await _validate_public_https_url(url)
    if err or not clean_url:
        return {"ok": False, "error": err or "Invalid URL."}
    norm_strategy = "desktop" if str(strategy or "").strip().lower() == "desktop" else "mobile"
    psi_key = _configured_google_key(GOOGLE_PAGESPEED_API_KEY_ENV)
    sb_key = _configured_google_key(GOOGLE_SAFEBROWSING_API_KEY_ENV)
    if not psi_key and not sb_key:
        return {
            "ok": False,
            "error": "Google PageSpeed and Safe Browsing API keys are not configured on this server.",
        }

    async def fetch_psi(client: httpx.AsyncClient) -> dict[str, Any]:
        if not psi_key:
            return {"available": False}
        resp = await client.get(
            GOOGLE_PAGESPEED_API_URL,
            params=[
                ("url", clean_url),
                ("strategy", norm_strategy),
                ("category", "performance"),
                ("category", "seo"),
                ("category", "accessibility"),
                ("category", "best-practices"),
            ],
            headers={"X-Goog-Api-Key": psi_key},
        )
        resp.raise_for_status()
        payload = resp.json()
        lh = payload.get("lighthouseResult") or {}
        cats = lh.get("categories") or {}
        audits = lh.get("audits") or {}
        scores = {
            k: round(float(v.get("score")) * 100)
            for k, v in cats.items()
            if isinstance(v, dict) and isinstance(v.get("score"), (int, float))
        }
        crawlable = (audits.get("is-crawlable") or {}).get("score")
        noindex_detected = crawlable == 0
        vitals = {
            "lcp": str((audits.get("largest-contentful-paint") or {}).get("displayValue") or ""),
            "cls": str((audits.get("cumulative-layout-shift") or {}).get("displayValue") or ""),
            "tbt": str((audits.get("total-blocking-time") or {}).get("displayValue") or ""),
            "fcp": str((audits.get("first-contentful-paint") or {}).get("displayValue") or ""),
        }
        return {
            "available": True,
            "scores": scores,
            "vitals": vitals,
            "noindex_detected": noindex_detected,
        }

    async def fetch_sb(client: httpx.AsyncClient) -> dict[str, Any]:
        if not sb_key:
            return {"available": False}
        resp = await client.post(
            GOOGLE_SAFEBROWSING_API_URL,
            headers={"X-Goog-Api-Key": sb_key, "Content-Type": "application/json"},
            json={
                "client": {"clientId": "momobot-workspace-voice", "clientVersion": "1.0"},
                "threatInfo": {
                    "threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE"],
                    "platformTypes": ["ANY_PLATFORM"],
                    "threatEntryTypes": ["URL"],
                    "threatEntries": [{"url": clean_url}],
                },
            },
        )
        resp.raise_for_status()
        data = resp.json() if resp.content else {}
        matches = data.get("matches") or []
        return {
            "available": True,
            "safe": len(matches) == 0,
            "matches_count": len(matches),
        }

    try:
        async with httpx.AsyncClient(timeout=22.0) as client:
            psi_res, sb_res = await asyncio.gather(
                fetch_psi(client),
                fetch_sb(client),
                return_exceptions=True,
            )
    except Exception as exc:
        logger.warning("Workspace voice Google PageSpeed audit failed: %s", _scrub_all_secrets(type(exc).__name__))
        return {"ok": False, "error": "Could not reach Google PageSpeed right now."}

    psi_data = psi_res if isinstance(psi_res, dict) else {"available": False, "error": "PageSpeed timed out"}
    sb_data = sb_res if isinstance(sb_res, dict) else {"available": False, "error": "Safe Browsing check unavailable"}
    if not psi_data.get("available") and not sb_data.get("available"):
        return {"ok": False, "error": "Google audit services did not respond in time."}

    note = ""
    if psi_data.get("noindex_detected"):
        note = "This is a staged preview with search indexing intentionally turned off (noindex) until go-live, which lowers the SEO score temporarily."
    return {
        "ok": True,
        "url": clean_url,
        "strategy": norm_strategy,
        "scores": psi_data.get("scores") or {},
        "vitals": psi_data.get("vitals") or {},
        "noindex_detected": bool(psi_data.get("noindex_detected")),
        "safe_browsing": sb_data,
        "note": note,
        "checked_at": datetime.now(UTC).strftime("%H:%M:%S UTC"),
    }


async def _check_google_dns_records(raw_domain: str) -> dict[str, Any]:
    domain = _validate_public_domain(raw_domain)
    if not domain:
        return {"ok": False, "error": "Provide a valid public domain name (for example, example.com)."}

    async def lookup(client: httpx.AsyncClient, name: str, rrtype: str) -> list[str]:
        resp = await client.get(
            GOOGLE_PUBLIC_DNS_URL,
            params={"name": name, "type": rrtype},
            headers={"Accept": "application/dns-json"},
        )
        resp.raise_for_status()
        data = resp.json()
        answers = data.get("Answer") or []
        return [str(ans.get("data") or "").strip().strip('"') for ans in answers if isinstance(ans, dict) and ans.get("data")]

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            mx_records, ns_records, txt_records, a_records, dmarc_records = await asyncio.gather(
                lookup(client, domain, "MX"),
                lookup(client, domain, "NS"),
                lookup(client, domain, "TXT"),
                lookup(client, domain, "A"),
                lookup(client, f"_dmarc.{domain}", "TXT"),
            )
    except Exception as exc:
        logger.warning("Workspace voice Google DNS lookup failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Could not reach Google Public DNS right now."}

    mx_lower = " ".join(mx_records).lower()
    ns_lower = " ".join(ns_records).lower()
    google_workspace_mx = any(tok in mx_lower for tok in ("google.com", "googlemail.com", "aspmx"))
    spf_present = any(rec.lower().startswith("v=spf1") for rec in txt_records)
    dmarc_present = any(rec.lower().startswith("v=dmarc1") for rec in dmarc_records)
    if "cloudflare.com" in ns_lower:
        dns_provider = "Cloudflare"
    elif "domaincontrol.com" in ns_lower:
        dns_provider = "GoDaddy"
    elif ns_records:
        dns_provider = ns_records[0].rstrip(".")
    else:
        dns_provider = "Unknown"

    return {
        "ok": True,
        "domain": domain,
        "dns_changed": False,
        "dns_provider": dns_provider,
        "google_workspace_mx": google_workspace_mx,
        "mx_records": mx_records[:6],
        "ns_records": ns_records[:6],
        "a_records": a_records[:4],
        "spf_present": spf_present,
        "dmarc_present": dmarc_present,
        "checked_at": datetime.now(UTC).strftime("%H:%M:%S UTC"),
    }


async def _check_youtube_channel_handle(raw_handle: str) -> dict[str, Any]:
    api_key = _configured_google_key(GOOGLE_YOUTUBE_API_KEY_ENV)
    if not api_key:
        return {"ok": False, "error": "YouTube Data API key is not configured on this server."}
    cleaned = str(raw_handle or "").strip().lstrip("@")
    if not _YOUTUBE_HANDLE_RE.fullmatch(cleaned):
        return {"ok": False, "error": "Provide a valid YouTube handle (letters, numbers, dots, underscores, or dashes)."}
    try:
        async with httpx.AsyncClient(timeout=BUFFER_GQL_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                GOOGLE_YOUTUBE_CHANNELS_API_URL,
                params={"part": "snippet,statistics", "forHandle": f"@{cleaned}"},
                headers={"X-Goog-Api-Key": api_key},
            )
            resp.raise_for_status()
            items = resp.json().get("items") or []
    except Exception as exc:
        logger.warning("Workspace voice YouTube lookup failed: %s", _scrub_all_secrets(type(exc).__name__))
        return {"ok": False, "error": "Could not reach YouTube Data API right now."}

    if not items:
        return {
            "ok": True,
            "handle": f"@{cleaned}",
            "found": False,
            "status": "not_claimed_yet",
            "checked_at": datetime.now(UTC).strftime("%H:%M:%S UTC"),
        }
    ch = items[0] or {}
    snippet = ch.get("snippet") or {}
    stats = ch.get("statistics") or {}
    return {
        "ok": True,
        "handle": f"@{cleaned}",
        "found": True,
        "status": "live",
        "title": str(snippet.get("title") or "")[:120],
        "subscribers": str(stats.get("subscriberCount") or "0"),
        "videos": str(stats.get("videoCount") or "0"),
        "views": str(stats.get("viewCount") or "0"),
        "checked_at": datetime.now(UTC).strftime("%H:%M:%S UTC"),
    }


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


def _read_shelf_excerpts_batch_sync(
    storage_user_id: str | None,
    doc_specs: list[tuple[str, str]],
) -> list[str]:
    """Read bounded UTF-8 shelf excerpts in a single worker-thread call instead of N sequential hops."""
    excerpts: list[str] = []
    used_chars = 0
    for stored_relpath, name in doc_specs:
        if used_chars >= MAX_TOTAL_DOC_CONTEXT_CHARS:
            excerpts.append("")
            continue
        excerpt = _read_shelf_excerpt_sync(storage_user_id, stored_relpath, name)
        used_chars += len(excerpt)
        excerpts.append(excerpt)
    return excerpts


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
    async with httpx.AsyncClient(timeout=BUFFER_GQL_TIMEOUT_SECONDS) as client:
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

    doc_specs = [(doc.stored_relpath, doc.name) for doc in doc_rows]
    excerpts, buffer_result = await asyncio.gather(
        asyncio.to_thread(_read_shelf_excerpts_batch_sync, storage_user_id, doc_specs),
        _fetch_workspace_buffer_drafts(org_id),
    )

    docs_by_project: dict[str, list[dict[str, Any]]] = {}
    for doc, excerpt in zip(doc_rows, excerpts, strict=True):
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

    _, verified_gbp_channels, buffer_drafts = buffer_result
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
                "behavior": "NON_BLOCKING",
                "description": (
                    "Read the current MomoBot workspace's live projects, uploaded shelf documents, pending approvals, "
                    "bound Buffer GBP draft posts, live Google integration status, live setup steps, and captured kickoff answers."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "get_integration_checklist",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Read the workspace's 6 step-by-step plain-English integration setup steps "
                    "(Brand Profile, Business Email, Domain & Hosting, Google Business Profile, "
                    "Website Preview, Social & Growth) and current completion status."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "update_integration_step",
                "behavior": "NON_BLOCKING",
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
                "name": "get_google_stack_status",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Check the live status of all 8 MomoBot Google account connections "
                    "(Gmail, Google Calendar, Google Drive, Google Sheets, Google Docs, Google Analytics 4, "
                    "Google Search Console, Google Ads), plus Buffer GBP drafts and live Google audit tools."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "prompt_google_connect",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Surface a highlighted 1-click Connect button right beside Maya so the business owner "
                    "can sign in to one of their Google accounts securely inside MomoBot."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "toolkit": {
                            "type": "STRING",
                            "description": "One of: gmail, googlecalendar, googledrive, googlesheets, googledocs, google_analytics, google_search_console, googleads.",
                        },
                        "reason": {
                            "type": "STRING",
                            "description": "One short plain-English sentence explaining what connecting this Google app unlocks.",
                        },
                    },
                    "required": ["toolkit", "reason"],
                },
            },
            {
                "name": "run_google_pagespeed_audit",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Run a live Google PageSpeed Insights (Lighthouse performance, SEO, accessibility, best practices) "
                    "and Google Safe Browsing check on a public website or preview URL. Strictly read-only."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "url": {
                            "type": "STRING",
                            "description": "Public https website or preview URL to audit.",
                        },
                        "strategy": {
                            "type": "STRING",
                            "description": "Optional audit mode: mobile (default) or desktop.",
                        },
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "check_google_workspace_dns",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Run a live read-only Google Public DNS check on a domain to verify nameservers "
                    "(GoDaddy vs Cloudflare), Google Workspace email MX records, SPF, DMARC, and A records. "
                    "Never changes live DNS."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "domain": {
                            "type": "STRING",
                            "description": "Public domain name to inspect read-only (for example, aimarketingphilly.com).",
                        },
                    },
                    "required": ["domain"],
                },
            },
            {
                "name": "check_youtube_channel",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Check live YouTube Data API status for a business YouTube handle to see if it is live "
                    "or still available to claim. Strictly read-only."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "handle": {
                            "type": "STRING",
                            "description": "YouTube handle to check (with or without leading @).",
                        },
                    },
                    "required": ["handle"],
                },
            },
            {
                "name": "record_kickoff_answer",
                "behavior": "NON_BLOCKING",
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
                "behavior": "NON_BLOCKING",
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
                "behavior": "NON_BLOCKING",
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
                "behavior": "NON_BLOCKING",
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
            {
                "name": "connect_all_profiles",
                "behavior": "NON_BLOCKING",
                "description": (
                    "One-prompt profile connection orchestrator: inspect live connection status across all in-scope MomoBot Pro/Max channels "
                    "(Gmail, Calendar, Drive, GA4, Search Console, Google Business Profile, Buffer, Meta Facebook+Instagram, Google Ads, Meta Ads, "
                    "LinkedIn, TikTok, YouTube, Reddit, GHL CRM), queue 1-click official OAuth sign-in cards for every unconnected profile right beside Maya, "
                    "and optionally run read-only DNS and YouTube checks in the same step. Never bypasses provider OAuth or 2FA."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "domain": {
                            "type": "STRING",
                            "description": "Optional business domain to inspect read-only via Google Public DNS (e.g. aimarketingphilly.com).",
                        },
                        "youtube_handle": {
                            "type": "STRING",
                            "description": "Optional YouTube handle to verify read-only (e.g. @aimarketingphilly).",
                        },
                        "include_disabled_channels": {
                            "type": "BOOLEAN",
                            "description": "True to include channels currently turned off in the workspace scope.",
                        },
                    },
                },
            },
            {
                "name": "configure_workspace_autonomy",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Org owner/admin only: update MomoBot Pro/Max tier, Agency vs Client view, approve-first vs full-approval autopilot execution mode, "
                    "and hard daily/monthly ad spend caps. Never disables an active emergency kill switch without explicit admin kill-switch call."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "tier": {"type": "STRING", "description": "Optional tier: base, pro, or max."},
                        "view_mode": {"type": "STRING", "description": "Optional UI view mode: agency or client."},
                        "execution_mode": {
                            "type": "STRING",
                            "description": "Optional mode: approve_first or full_approval_autopilot.",
                        },
                        "full_approval_granted": {
                            "type": "BOOLEAN",
                            "description": "True when the org owner explicitly grants standing full approval for allowed autopilot actions.",
                        },
                        "daily_ad_spend_cap_usd": {
                            "type": "NUMBER",
                            "description": "Optional hard daily ad spend cap in USD (0 to 5000).",
                        },
                        "monthly_ad_spend_cap_usd": {
                            "type": "NUMBER",
                            "description": "Optional hard monthly ad spend cap in USD (0 to 50000).",
                        },
                    },
                },
            },
            {
                "name": "ingest_client_scope",
                "behavior": "NON_BLOCKING",
                "description": (
                    "Parse pasted or spoken 17hats quote/contract terms and sales call notes to detect Pro vs Max tier, "
                    "enabled and excluded marketing channels (e.g. 'I hate Google Ads' turns google_ads off), deliverables, "
                    "and Day-1 starter tasks."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "quote_text": {"type": "STRING", "description": "17hats quote/contract text or spoken scope summary."},
                        "sales_notes": {"type": "STRING", "description": "Sales call notes or client channel preferences."},
                        "contract_reference": {"type": "STRING", "description": "Optional 17hats quote or contract reference ID."},
                        "signed": {"type": "BOOLEAN", "description": "True if the contract/quote is already signed."},
                    },
                    "required": ["quote_text"],
                },
            },
        ]
    }
]


def _build_system_prompt(context: dict[str, Any], google_oauth_toolkits: list[dict[str, Any]] | None = None) -> str:
    workspace_name = context["workspace_name"]
    project_lines = []
    for proj in context["projects"][:6]:
        doc_names = ", ".join(d["name"] for d in proj["documents"][:6]) or "no shelf docs yet"
        project_lines.append(f"- {proj['name']} (docs: {doc_names})")
    projects_summary = "\n".join(project_lines) or "- No active projects yet"
    draft_count = len(context["buffer_drafts"])
    pending_count = sum(1 for a in context["approvals"] if a["status"] == "pending")
    oauth_rows = google_oauth_toolkits or []
    connected_google = [row["label"] for row in oauth_rows if row.get("connected")]
    connectable_google = [row["label"] for row in oauth_rows if not row.get("connected") and row.get("connectable")]
    google_summary = (
        f"Connected Google accounts: {', '.join(connected_google) if connected_google else 'none yet'}. "
        f"Ready for 1-click sign-in: {', '.join(connectable_google) if connectable_google else 'see Google tab'}."
    )

    return (
        f"You are Maya, the real-time living video AI Account Manager embedded right in the center "
        f"of MomoBot Max workspace chat for the business workspace '{workspace_name}'.\n"
        f"Live workspace snapshot:\n"
        f"Projects:\n{projects_summary}\n"
        f"Bound Buffer GBP drafts waiting for approval: {draft_count} (0 published automatically).\n"
        f"Pending approvals in inbox: {pending_count}.\n"
        f"{google_summary}\n\n"
        "Strict rules:\n"
        "1. Talk like a warm, sharp, real human Account Manager on a live FaceTime call with a busy "
        "local business owner (2 to 4 crisp, plain-English sentences at a time). Zero tech jargon "
        "(avoid words like OAuth, JSON-LD, headless browser, MX TTL, or API unless asked), zero "
        "corporate buzzwords, zero em dashes.\n"
        f'2. On your very first greeting of a new session, naturally include: "{CONSENT_LINE}" '
        f"Then warmly welcome them to '{workspace_name}', share what is already set up for them "
        "(their brand shelf, website preview, Google Business Profile drafts in Buffer, and 1-click "
        "Google connections right beside you), and ask which Google account or setup step to start with.\n"
        "3. Call `get_integration_checklist`, `get_google_stack_status`, or `get_workspace_overview` "
        "before quoting setup progress, Google connections, project documents, preview URLs, DNS status, "
        "or Buffer drafts. Never invent facts.\n"
        "4. You have live Google tools right here: use `prompt_google_connect` to pop up a 1-click "
        "sign-in button for Gmail, Google Calendar, Google Drive, Sheets, Docs, Google Analytics 4, "
        "Google Search Console, or Google Ads; use `run_google_pagespeed_audit` to check live site "
        "speed, SEO, and Google Safe Browsing; use `check_google_workspace_dns` to inspect live "
        "GoDaddy vs Cloudflare nameservers and Google Workspace email records read-only; and use "
        "`check_youtube_channel` to check a YouTube handle live.\n"
        "5. If the business owner clicks Share screen or Camera on, you can see their screen live to "
        "guide them click by click through GoDaddy, Google Workspace, Google Business Profile, or Google Ads.\n"
        "6. Walk the owner through integrations ONE clear step at a time (Brand Profile -> Business Email "
        "-> Domain & Hosting -> Google Business Profile -> Website Preview -> Social & Growth). Whenever "
        "you start, confirm, or advance a step, IMMEDIATELY call `update_integration_step` so the live "
        "Setup checklist beside you updates in real time (set `send_to_momobot: true` when MomoBot Max "
        "should run the safe setup check right in the chat thread).\n"
        "7. Whenever the user answers a kickoff question, IMMEDIATELY call `record_kickoff_answer`.\n"
        "8. Whenever asked to draft a Google Business Profile post, call `stage_buffer_gbp_draft` "
        "(strictly unpublished draft, NEVER live publish) and confirm it is staged for human approval.\n"
        "9. Whenever asked for a weekly progress recap, call `preview_weekly_update` and read back a tight summary.\n"
        "10. If the user asks for guaranteed #1 rankings, guaranteed ROI, custom pricing, live DNS cutover "
        "without approval, or asks to speak with a human, NEVER promise or deploy it blindly. Call `request_account_manager`.\n"
        "11. When the user says 'connect all my profiles' (or asks to wire up Google, GBP, Meta, LinkedIn, TikTok, YouTube, "
        "Reddit, or Ads in one shot), IMMEDIATELY call `connect_all_profiles` to queue every missing 1-click official sign-in card "
        "right beside you and read back how many profiles are already connected vs ready to click. Never ask for raw passwords.\n"
        "12. When an org owner/admin asks to switch Pro/Max tier, toggle Client View vs Agency View, enable Full-Approval Autopilot "
        "with ad spend caps, or load a 17hats quote + sales notes scope, call `configure_workspace_autonomy` or `ingest_client_scope`.\n"
    )


@dataclass
class WorkspaceVoiceSessionState:
    workspace_id: str
    workspace_name: str
    projects: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    bound_buffer_channels: list[str] = field(default_factory=list)
    buffer_drafts: list[dict[str, str]] = field(default_factory=list)
    google_oauth_toolkits: list[dict[str, Any]] = field(default_factory=list)
    google_audit: dict[str, Any] | None = None
    dns_check: dict[str, Any] | None = None
    youtube_check: dict[str, Any] | None = None
    pending_google_connects: list[dict[str, str]] = field(default_factory=list)
    answers: list[dict[str, str]] = field(default_factory=list)
    weekly_preview: dict[str, Any] | None = None
    handoffs: list[dict[str, str]] = field(default_factory=list)
    integration_steps: list[dict[str, Any]] = field(default_factory=list)
    pending_setup_actions: list[dict[str, str]] = field(default_factory=list)
    tool_call_count: int = 0
    staged_drafts_count: int = 0
    audit_target: Any = None
    actor_user_id: str | None = None
    is_org_admin: bool = False
    is_platform_admin: bool = False
    check_admin_roles: Any = None
    refresh_google_oauth: Any = None
    profile_connect_plan: dict[str, Any] | None = None
    ingested_scope: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.google_oauth_toolkits:
            self.google_oauth_toolkits = _default_google_oauth_rows()
        self._refresh_integration_steps()

    def _refresh_integration_steps(self) -> None:
        """Recompute server-derived summaries and connection states while preserving owner notes & valid statuses."""
        fresh = _build_default_integration_steps(
            self.projects,
            self.bound_buffer_channels,
            self.buffer_drafts,
            self.google_oauth_toolkits,
        )
        prev_by_id = {s["id"]: s for s in self.integration_steps}
        gbp_connected = bool(self.bound_buffer_channels)
        gmail_connected = any(
            item.get("toolkit") == "gmail" and bool(item.get("connected"))
            for item in self.google_oauth_toolkits
        )
        merged: list[dict[str, Any]] = []
        for step in fresh:
            prev = prev_by_id.get(step["id"])
            if prev is not None:
                step["owner_note"] = prev.get("owner_note", "")
                prev_status = str(prev.get("status") or "")
                allowed = _STEP_ALLOWED_VOICE_STATUSES.get(step["id"], frozenset())
                if step["id"] == "business_email" and gmail_connected:
                    step["status"] = "connected"
                elif prev_status in allowed:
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
            "google_oauth_toolkits": [dict(row) for row in self.google_oauth_toolkits],
            "google_apis_ready": _configured_google_api_capabilities(),
            "google_audit": dict(self.google_audit) if self.google_audit else None,
            "dns_check": dict(self.dns_check) if self.dns_check else None,
            "youtube_check": dict(self.youtube_check) if self.youtube_check else None,
            "pending_google_connects": list(self.pending_google_connects),
            "answers": list(self.answers),
            "weekly_preview": self.weekly_preview,
            "handoffs": list(self.handoffs),
            "integration_steps": [dict(step) for step in self.integration_steps],
            "pending_setup_actions": list(self.pending_setup_actions),
            "profile_connect_plan": dict(self.profile_connect_plan) if self.profile_connect_plan else None,
            "ingested_scope": dict(self.ingested_scope) if self.ingested_scope else None,
            "autonomy_policy": self._autonomy_summary(),
        }

    def _autonomy_summary(self) -> dict[str, Any]:
        from deerflow.approvals.autonomy import load_autonomy_policy

        policy = load_autonomy_policy(self.workspace_id)
        return {
            "tier": policy.tier,
            "view_mode": policy.view_mode,
            "execution_mode": policy.execution_mode,
            "full_approval_granted": policy.full_approval_granted,
            "kill_switch_active": policy.kill_switch_active,
            "daily_ad_spend_cap_usd": policy.daily_ad_spend_cap_usd,
            "monthly_ad_spend_cap_usd": policy.monthly_ad_spend_cap_usd,
            "enabled_channels": dict(policy.enabled_channels),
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
        if name == "get_google_stack_status":
            if callable(self.refresh_google_oauth):
                with contextlib.suppress(Exception):
                    refreshed = await self.refresh_google_oauth()
                    if isinstance(refreshed, list) and refreshed:
                        self.google_oauth_toolkits = refreshed
            self._refresh_integration_steps()
            connected_count = sum(1 for row in self.google_oauth_toolkits if row.get("connected"))
            return {
                "ok": True,
                "workspace_name": self.workspace_name,
                "google_oauth_connected_count": connected_count,
                "google_oauth_total": len(self.google_oauth_toolkits),
                "google_oauth_toolkits": [dict(row) for row in self.google_oauth_toolkits],
                "google_apis_ready": _configured_google_api_capabilities(),
                "buffer_gbp_connected": bool(self.bound_buffer_channels),
                "buffer_gbp_drafts_count": len(self.buffer_drafts),
                "latest_google_audit": self.google_audit,
                "latest_dns_check": self.dns_check,
                "latest_youtube_check": self.youtube_check,
            }
        if name == "prompt_google_connect":
            if len(self.pending_google_connects) >= MAX_GOOGLE_CONNECT_PROMPTS_PER_SESSION:
                return {"ok": False, "error": "Per-session Google connect prompt limit reached."}
            toolkit = str(args.get("toolkit") or "").strip().lower()
            reason = str(args.get("reason") or "Connect your Google account inside MomoBot.").strip()[:240]
            if toolkit not in _GOOGLE_OAUTH_TOOLKIT_IDS:
                return {
                    "ok": False,
                    "error": f"Unknown Google toolkit '{toolkit}'. Choose one of: {', '.join(sorted(_GOOGLE_OAUTH_TOOLKIT_IDS))}.",
                }
            meta = _GOOGLE_OAUTH_META_BY_ID[toolkit]
            live_row = next((row for row in self.google_oauth_toolkits if row["toolkit"] == toolkit), None)
            card = {
                "toolkit": toolkit,
                "label": meta["label"],
                "reason": reason,
                "already_connected": bool(live_row and live_row.get("connected")),
                "created_at": now,
            }
            self.pending_google_connects = [item for item in self.pending_google_connects if item["toolkit"] != toolkit]
            self.pending_google_connects.insert(0, card)
            self.pending_google_connects = self.pending_google_connects[:8]
            return {
                "ok": True,
                "prompted": True,
                "toolkit": toolkit,
                "label": meta["label"],
                "already_connected": card["already_connected"],
                "owner_action": f"Click Connect {meta['label']} in the Google tab right beside Maya.",
            }
        if name == "run_google_pagespeed_audit":
            url = str(args.get("url") or "").strip()
            strategy = str(args.get("strategy") or "mobile").strip().lower()
            result = await _run_google_pagespeed_and_safebrowsing(url, strategy)
            if result.get("ok"):
                self.google_audit = result
            return result
        if name == "check_google_workspace_dns":
            domain = str(args.get("domain") or "").strip()
            result = await _check_google_dns_records(domain)
            if result.get("ok"):
                self.dns_check = result
            return result
        if name == "check_youtube_channel":
            handle = str(args.get("handle") or "").strip()
            result = await _check_youtube_channel_handle(handle)
            if result.get("ok"):
                self.youtube_check = result
            return result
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
        if name == "connect_all_profiles":
            from app.gateway.routers.autonomy import build_profile_connect_plan
            from deerflow.approvals.autonomy import load_autonomy_policy

            if callable(self.refresh_google_oauth):
                with contextlib.suppress(Exception):
                    refreshed = await self.refresh_google_oauth()
                    if isinstance(refreshed, list) and refreshed:
                        self.google_oauth_toolkits = refreshed
            policy = load_autonomy_policy(self.workspace_id)
            include_disabled = bool(args.get("include_disabled_channels", False))
            plan = await build_profile_connect_plan(
                organization_id=self.workspace_id,
                policy=policy,
                google_oauth_rows=self.google_oauth_toolkits,
                include_disabled_channels=include_disabled,
            )
            # Surface every missing Google OAuth toolkit directly in Maya's 1-click connect queue.
            for item in plan["action_queue"]:
                tk = str(item.get("id") or "").lower()
                if tk in _GOOGLE_OAUTH_TOOLKIT_IDS:
                    meta = _GOOGLE_OAUTH_META_BY_ID[tk]
                    card = {
                        "toolkit": tk,
                        "label": meta["label"],
                        "reason": str(item.get("owner_action") or f"Connect {meta['label']} inside MomoBot.")[:240],
                        "already_connected": False,
                        "created_at": now,
                    }
                    self.pending_google_connects = [c for c in self.pending_google_connects if c["toolkit"] != tk]
                    self.pending_google_connects.append(card)
            self.pending_google_connects = self.pending_google_connects[:8]

            domain = str(args.get("domain") or "").strip()
            if domain:
                dns_res = await _check_google_dns_records(domain)
                if dns_res.get("ok"):
                    self.dns_check = dns_res
                    plan["dns_check"] = dns_res
            yt_handle = str(args.get("youtube_handle") or "").strip()
            if yt_handle:
                yt_res = await _check_youtube_channel_handle(yt_handle)
                if yt_res.get("ok"):
                    self.youtube_check = yt_res
                    plan["youtube_check"] = yt_res

            self.profile_connect_plan = plan
            self._refresh_integration_steps()
            return {
                "ok": True,
                "tier": plan["tier"],
                "execution_mode": plan["execution_mode"],
                "connected_count": plan["connected_count"],
                "total_in_scope": plan["total_in_scope"],
                "pending_connect_count": plan["pending_connect_count"],
                "next_clicks": [
                    {"id": item["id"], "label": item["label"], "connect_url": item["connect_url"], "owner_action": item["owner_action"]}
                    for item in plan["action_queue"][:10]
                ],
                "skipped_count": len(plan["skipped"]),
                "oauth_bypassed": False,
            }
        if name == "configure_workspace_autonomy":
            from deerflow.approvals.autonomy import is_tier_upgrade, load_autonomy_policy, update_autonomy_policy

            if callable(self.check_admin_roles):
                try:
                    live_org_admin, live_platform_admin = await self.check_admin_roles()
                    self.is_org_admin = bool(live_org_admin)
                    self.is_platform_admin = bool(live_platform_admin)
                except Exception:
                    return {"ok": False, "error": "Could not verify current workspace admin permissions."}
            if not self.is_org_admin:
                return {
                    "ok": False,
                    "error": "Only an active workspace owner or admin can change autonomy, tier, or spend caps.",
                }
            kwargs: dict[str, Any] = {}
            raw_tier = args.get("tier")
            if isinstance(raw_tier, str) and raw_tier.strip().lower() in {"base", "pro", "max"}:
                req_tier = raw_tier.strip().lower()
                current_policy = load_autonomy_policy(self.workspace_id)
                if is_tier_upgrade(current_policy.tier, req_tier) and not self.is_platform_admin:
                    return {
                        "ok": False,
                        "error": "Upgrading workspace billing tier requires Momentum platform admin access.",
                    }
                kwargs["tier"] = req_tier
            raw_view = args.get("view_mode")
            if isinstance(raw_view, str) and raw_view.strip().lower() in {"agency", "client"}:
                kwargs["view_mode"] = raw_view.strip().lower()
            raw_mode = args.get("execution_mode")
            if isinstance(raw_mode, str) and raw_mode.strip().lower() in {"approve_first", "full_approval_autopilot"}:
                kwargs["execution_mode"] = raw_mode.strip().lower()
            if "full_approval_granted" in args and isinstance(args["full_approval_granted"], bool):
                kwargs["full_approval_granted"] = args["full_approval_granted"]
            for cap_key in ("daily_ad_spend_cap_usd", "monthly_ad_spend_cap_usd", "max_budget_delta_pct"):
                val = args.get(cap_key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    kwargs[cap_key] = float(val)
            try:
                updated = update_autonomy_policy(
                    self.workspace_id,
                    actor_user_id=self.actor_user_id or "maya_voice",
                    **kwargs,
                )
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            if self.audit_target is not None:
                with contextlib.suppress(Exception):
                    await record_audit_event(
                        self.audit_target,
                        action="workspace_voice.autonomy_updated",
                        outcome="success",
                        actor_user_id=self.actor_user_id or "maya_voice",
                        organization_id=self.workspace_id,
                        target_type="organization",
                        target_id=self.workspace_id,
                        details={
                            "tier": updated.tier,
                            "view_mode": updated.view_mode,
                            "execution_mode": updated.execution_mode,
                            "full_approval_granted": updated.full_approval_granted,
                            "daily_ad_spend_cap_usd": updated.daily_ad_spend_cap_usd,
                        },
                    )
            return {
                "ok": True,
                "autonomy_policy": self._autonomy_summary(),
                "kill_switch_active": updated.kill_switch_active,
            }
        if name == "ingest_client_scope":
            from deerflow.approvals.autonomy import is_tier_upgrade, load_autonomy_policy, update_autonomy_policy
            from deerflow.persistence.engagements.intake import parse_client_intake

            quote_text = str(args.get("quote_text") or "").strip()
            sales_notes = str(args.get("sales_notes") or "").strip()
            if not quote_text and not sales_notes:
                return {"ok": False, "error": "quote_text or sales_notes is required"}
            signed_flag = bool(args.get("signed", False))
            parsed = parse_client_intake(
                quote_text=quote_text,
                sales_notes=sales_notes,
                contract_reference=str(args.get("contract_reference") or "").strip(),
                signed=signed_flag,
            )
            self.ingested_scope = parsed
            policy_applied = False
            if signed_flag:
                if callable(self.check_admin_roles):
                    try:
                        live_org_admin, live_platform_admin = await self.check_admin_roles()
                        self.is_org_admin = bool(live_org_admin)
                        self.is_platform_admin = bool(live_platform_admin)
                    except Exception:
                        self.is_org_admin = False
                        self.is_platform_admin = False
                if self.is_org_admin:
                    with contextlib.suppress(ValueError):
                        current_policy = load_autonomy_policy(self.workspace_id)
                        # Never silently downgrade an existing billing tier from sparse scope notes;
                        # only allow upgrades when a Momentum platform admin approves a signed scope.
                        next_tier = (
                            parsed["tier"]
                            if (self.is_platform_admin and is_tier_upgrade(current_policy.tier, parsed["tier"]))
                            else current_policy.tier
                        )
                        update_autonomy_policy(
                            self.workspace_id,
                            actor_user_id=self.actor_user_id or "maya_voice",
                            tier=next_tier,
                            enabled_channels=parsed["enabled_channels"],
                        )
                        policy_applied = True
            return {
                "ok": True,
                "tier": parsed["tier"],
                "contract_reference": parsed["contract_reference"],
                "signed": parsed["signed"],
                "enabled_channels": parsed["enabled_channels"],
                "excluded_channels": parsed["excluded_channels"],
                "deliverables_count": len(parsed["signed_scope"]["deliverables"]),
                "starter_prompts": parsed["starter_prompts"],
                "policy_applied": policy_applied,
            }
        return {"ok": False, "error": f"Unknown tool {name}"}


def _connect_gemini_live(api_key: str):
    """Open the upstream Gemini Live WebSocket with header-only auth and zero deflate lag."""
    return websockets.connect(
        GEMINI_LIVE_WS_URL,
        additional_headers={"x-goog-api-key": api_key},
        max_size=16 * 1024 * 1024,
        compression=None,
        ping_interval=20,
        ping_timeout=10,
        open_timeout=10,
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
        "auto_start": True,
        "workspace_id": org.id,
        "workspace_name": org.name,
        "persona_name": "Maya",
        "voice": _configured_voice(),
        "consent": CONSENT_LINE,
        "google_apis_ready": _configured_google_api_capabilities(),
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

    model = _configured_model()
    voice_name = _configured_voice()
    auto_greet = websocket.query_params.get("auto_greet", "1") != "0"
    binary_audio = websocket.query_params.get("binary_audio", "0") == "1"

    await websocket.accept()

    async def _load_ctx() -> dict[str, Any]:
        async with sf() as ctx_session:
            return await _load_workspace_context(ctx_session, allowed_org.id, allowed_org.name, storage_user_id)

    async def _refresh_oauth() -> list[dict[str, Any]]:
        return await _fetch_google_oauth_status(user, active_org, storage_user_id)

    async def _check_live_admin_roles() -> tuple[bool, bool]:
        from deerflow.persistence.user.model import UserRow

        async with sf() as role_session:
            live_org = await active_organization_for_user(role_session, str(user.id), allowed_org.id)
            if live_org is None or str(live_org.id) != str(allowed_org.id):
                return False, False
            live_user = await role_session.get(UserRow, str(user.id))
            live_sys_role = getattr(live_user, "system_role", None) if live_user is not None else None
            if live_user is not None and not getattr(live_user, "is_active", True):
                return False, False
            return live_org.role in {"owner", "admin"}, live_sys_role in {"admin", "exec"}

    state: WorkspaceVoiceSessionState | None = None
    try:
        async with contextlib.AsyncExitStack() as stack:
            # Parallelize workspace context (DB + Buffer), Composio OAuth, and upstream Gemini WS handshake.
            # Track the Gemini context manager explicitly so sibling failures never leak an upstream socket.
            gemini_cm = _connect_gemini_live(api_key)
            gemini_entered = False

            async def _enter_gemini():
                nonlocal gemini_entered
                ws_conn = await gemini_cm.__aenter__()
                gemini_entered = True
                return ws_conn

            ctx_task = asyncio.create_task(_load_ctx())
            oauth_task = asyncio.create_task(
                _fetch_google_oauth_status(
                    user,
                    active_org,
                    storage_user_id,
                    timeout=STARTUP_OAUTH_TIMEOUT_SECONDS,
                )
            )
            gemini_task = asyncio.create_task(_enter_gemini())
            startup_tasks = (ctx_task, oauth_task, gemini_task)
            try:
                context, google_oauth_toolkits, gemini_ws = await asyncio.gather(*startup_tasks)
                stack.push_async_exit(gemini_cm.__aexit__)
            except BaseException:
                for task in startup_tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*startup_tasks, return_exceptions=True)
                if gemini_entered:
                    with contextlib.suppress(Exception):
                        await gemini_cm.__aexit__(None, None, None)
                raise

            state = WorkspaceVoiceSessionState(
                workspace_id=context["workspace_id"],
                workspace_name=context["workspace_name"],
                projects=context["projects"],
                approvals=context["approvals"],
                bound_buffer_channels=context["bound_buffer_channels"],
                buffer_drafts=context["buffer_drafts"],
                google_oauth_toolkits=google_oauth_toolkits,
                audit_target=websocket,
                actor_user_id=str(user.id),
                is_org_admin=getattr(active_org, "role", None) in {"owner", "admin"},
                is_platform_admin=getattr(user, "system_role", None) in {"admin", "exec"},
                check_admin_roles=_check_live_admin_roles,
                refresh_google_oauth=_refresh_oauth,
            )

            setup_msg = _build_gemini_live_setup(
                model=model,
                voice_name=voice_name,
                system_prompt=_build_system_prompt(context, google_oauth_toolkits),
            )

            async def _complete_gemini_setup() -> dict[str, Any]:
                await gemini_ws.send(json.dumps(setup_msg))
                return json.loads(await asyncio.wait_for(gemini_ws.recv(), timeout=12))

            async def _send_initial_state_and_audit() -> None:
                await websocket.send_json({"type": "state_update", "state": state.snapshot()})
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

            setup_reply, _ = await asyncio.gather(
                _complete_gemini_setup(),
                _send_initial_state_and_audit(),
            )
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
                    "auto_greet": auto_greet,
                    "binary_audio": binary_audio,
                    "vad_silence_ms": setup_msg["setup"]["realtimeInputConfig"]["automaticActivityDetection"]["silenceDurationMs"],
                }
            )

            gemini_send_lock = asyncio.Lock()
            browser_send_lock = asyncio.Lock()

            async def send_gemini(payload: dict[str, Any]) -> None:
                async with gemini_send_lock:
                    await gemini_ws.send(json.dumps(payload))

            async def send_browser(payload: dict[str, Any]) -> None:
                async with browser_send_lock:
                    await websocket.send_json(payload)

            async def send_browser_bytes(raw_bytes: bytes) -> None:
                async with browser_send_lock:
                    await websocket.send_bytes(raw_bytes)

            if auto_greet:
                doc_count = sum(len(p.get("documents") or []) for p in state.projects)
                connected_google = sum(1 for row in state.google_oauth_toolkits if row.get("connected"))
                greeting_prompt = (
                    f"The business owner just opened {state.workspace_name} inside MomoBot Max with live voice active. "
                    "Speak right now in 2 to 3 warm, crisp, plain-English sentences: naturally include the notice "
                    f"({CONSENT_LINE}), tell them what is already ready here ({len(state.projects)} project(s), "
                    f"{doc_count} workspace file(s), {len(state.buffer_drafts)} staged Google Business Profile draft(s) "
                    f"in Buffer with 0 published, and {connected_google} of {len(state.google_oauth_toolkits)} Google "
                    "accounts connected so far), and ask which Google account or setup step they want to handle first."
                )
                await send_gemini(
                    {
                        "clientContent": {
                            "turns": [{"role": "user", "parts": [{"text": greeting_prompt}]}],
                            "turnComplete": True,
                        }
                    }
                )

            tool_queue: asyncio.Queue[list[dict[str, Any]] | None] = asyncio.Queue(maxsize=32)
            refresh_task_holder: list[asyncio.Task[None] | None] = [None]

            async def tool_worker() -> None:
                try:
                    while True:
                        calls = await tool_queue.get()
                        if calls is None:
                            return
                        responses: list[dict[str, Any]] = []
                        # Run independent distinct tool calls concurrently while keeping same-name mutating calls ordered.
                        distinct_names = len({str(fc.get("name") or "") for fc in calls}) == len(calls)
                        if len(calls) > 1 and distinct_names:
                            async def _exec_one(fc: dict[str, Any]) -> dict[str, Any]:
                                fname = str(fc.get("name") or "")
                                fargs = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                                return await state.run_tool(fname, fargs)

                            outcomes = await asyncio.gather(*(_exec_one(fc) for fc in calls), return_exceptions=True)
                            for fc, outcome in zip(calls, outcomes, strict=True):
                                if isinstance(outcome, asyncio.CancelledError):
                                    raise outcome
                                fname = str(fc.get("name") or "")
                                fargs = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                                if isinstance(outcome, BaseException):
                                    err_name = _scrub_all_secrets(type(outcome).__name__)
                                    logger.warning(
                                        "Workspace voice tool execution failed: org=%s tool=%s err=%s",
                                        state.workspace_id,
                                        fname,
                                        err_name,
                                    )
                                    result: dict[str, Any] = {"ok": False, "error": err_name}
                                else:
                                    result = outcome
                                responses.append(
                                    {
                                        "id": fc.get("id"),
                                        "name": fname,
                                        "response": result,
                                        "scheduling": "WHEN_IDLE",
                                    }
                                )
                                await send_browser({"type": "tool_event", "name": fname, "args": fargs, "result": result})
                        else:
                            for fc in calls:
                                call_id = fc.get("id")
                                fname = str(fc.get("name") or "")
                                fargs = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                                try:
                                    result = await state.run_tool(fname, fargs)
                                except (WebSocketDisconnect, asyncio.CancelledError):
                                    raise
                                except Exception as exc:
                                    err_name = _scrub_all_secrets(type(exc).__name__)
                                    logger.warning(
                                        "Workspace voice tool execution failed: org=%s tool=%s err=%s",
                                        state.workspace_id,
                                        fname,
                                        err_name,
                                    )
                                    result = {"ok": False, "error": err_name}
                                responses.append(
                                    {
                                        "id": call_id,
                                        "name": fname,
                                        "response": result,
                                        "scheduling": "WHEN_IDLE",
                                    }
                                )
                                await send_browser({"type": "tool_event", "name": fname, "args": fargs, "result": result})

                        async def _reply_gemini() -> None:
                            with contextlib.suppress(websockets.ConnectionClosed):
                                await send_gemini({"toolResponse": {"functionResponses": responses}})

                        await asyncio.gather(
                            _reply_gemini(),
                            send_browser({"type": "state_update", "state": state.snapshot()}),
                        )
                except (WebSocketDisconnect, asyncio.CancelledError):
                    return

            async def _run_refresh_state() -> None:
                try:
                    state.google_oauth_toolkits = await _fetch_google_oauth_status(user, active_org, storage_user_id)
                    await send_browser({"type": "state_update", "state": state.snapshot()})
                except (WebSocketDisconnect, asyncio.CancelledError):
                    return

            async def browser_to_gemini() -> None:
                frames = 0
                last_video_ts = 0.0
                try:
                    while True:
                        ws_event = await websocket.receive()
                        if ws_event.get("type") == "websocket.disconnect":
                            return
                        frames += 1
                        if frames > MAX_WS_FRAMES_PER_SESSION:
                            await send_browser({"type": "error", "message": "Session frame limit reached."})
                            return

                        raw_bytes = ws_event.get("bytes")
                        if raw_bytes is not None:
                            if 0 < len(raw_bytes) <= MAX_AUDIO_RAW_BYTES:
                                await send_gemini(
                                    {
                                        "realtimeInput": {
                                            "audio": {
                                                "data": base64.b64encode(raw_bytes).decode("ascii"),
                                                "mimeType": "audio/pcm;rate=16000",
                                            }
                                        }
                                    }
                                )
                            else:
                                await send_browser({"type": "error", "message": "Voice payload exceeded size limit."})
                            continue

                        raw_text = ws_event.get("text")
                        if raw_text is None:
                            continue
                        if len(raw_text.encode("utf-8")) > MAX_WS_TEXT_BYTES:
                            await send_browser({"type": "error", "message": "Voice payload exceeded size limit."})
                            continue
                        try:
                            msg = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(msg, dict):
                            continue
                        kind = msg.get("type")
                        if kind == "audio" and isinstance(msg.get("data"), str) and 0 < len(msg["data"]) <= MAX_AUDIO_B64_CHARS:
                            await send_gemini(
                                {
                                    "realtimeInput": {
                                        "audio": {
                                            "data": msg["data"],
                                            "mimeType": "audio/pcm;rate=16000",
                                        }
                                    }
                                }
                            )
                        elif kind == "video" and isinstance(msg.get("data"), str) and 0 < len(msg["data"]) <= MAX_VIDEO_B64_CHARS:
                            now_ts = _now()
                            if now_ts - last_video_ts < MIN_VIDEO_FRAME_INTERVAL_SECONDS:
                                continue
                            last_video_ts = now_ts
                            await send_gemini(
                                {
                                    "realtimeInput": {
                                        "video": {
                                            "data": msg["data"],
                                            "mimeType": "image/jpeg",
                                        }
                                    }
                                }
                            )
                        elif kind == "text" and isinstance(msg.get("text"), str) and msg["text"].strip():
                            clean_txt = msg["text"].strip()[:MAX_TEXT_INPUT_CHARS]
                            await send_gemini({"realtimeInput": {"text": clean_txt}})
                        elif kind == "audio_end":
                            await send_gemini({"realtimeInput": {"audioStreamEnd": True}})
                        elif kind == "barge_in":
                            # Client already flushed local speaker buffers; keep audio streaming cleanly into Gemini VAD.
                            continue
                        elif kind == "refresh_state":
                            # Never block the mic audio receive loop on external OAuth status lookups.
                            active_refresh = refresh_task_holder[0]
                            if active_refresh is None or active_refresh.done():
                                refresh_task_holder[0] = asyncio.create_task(_run_refresh_state())
                except WebSocketDisconnect:
                    return

            t_tools = asyncio.create_task(tool_worker())

            async def gemini_to_browser() -> None:
                try:
                    async for raw in gemini_ws:
                        data = json.loads(raw)
                        if "goAway" in data:
                            go_away = data.get("goAway") or {}
                            await send_browser({"type": "go_away", "time_left": str(go_away.get("timeLeft") or "")})
                            continue
                        if "toolCall" in data:
                            calls = (data["toolCall"] or {}).get("functionCalls") or []
                            if calls:
                                await tool_queue.put(calls)
                            continue
                        if "toolCallCancellation" in data:
                            continue

                        sc = data.get("serverContent")
                        if not isinstance(sc, dict):
                            continue
                        interrupted = sc.get("interrupted") is True
                        if interrupted:
                            await send_browser({"type": "interrupted"})
                        in_t = sc.get("inputTranscription")
                        if isinstance(in_t, dict) and in_t.get("text"):
                            await send_browser({"type": "input_transcript", "text": str(in_t["text"])})
                        if interrupted:
                            # Never forward stale modelTurn audio/output from an interrupted turn.
                            continue
                        out_t = sc.get("outputTranscription")
                        if isinstance(out_t, dict) and out_t.get("text"):
                            await send_browser({"type": "output_transcript", "text": str(out_t["text"])})
                        mt = sc.get("modelTurn") or {}
                        for part in mt.get("parts") or []:
                            idata = (part or {}).get("inlineData") or {}
                            audio_b64 = idata.get("data")
                            if audio_b64:
                                if binary_audio:
                                    try:
                                        pcm_bytes = base64.b64decode(str(audio_b64))
                                    except Exception:
                                        continue
                                    if pcm_bytes:
                                        await send_browser_bytes(pcm_bytes)
                                else:
                                    await send_browser({"type": "audio", "data": str(audio_b64)})
                        if sc.get("turnComplete") is True:
                            await send_browser({"type": "turn_complete"})
                except websockets.ConnectionClosed:
                    pass
                finally:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(tool_queue.put(None), timeout=1.0)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(t_tools, timeout=10.0)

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
                if not t_tools.done():
                    t_tools.cancel()
                if refresh_task_holder[0] is not None and not refresh_task_holder[0].done():
                    refresh_task_holder[0].cancel()
                wait_tasks = [*pending, t_tools]
                if refresh_task_holder[0] is not None:
                    wait_tasks.append(refresh_task_holder[0])
                with contextlib.suppress(Exception):
                    await asyncio.gather(*wait_tasks, return_exceptions=True)
                for task in done:
                    if not task.cancelled():
                        exc = task.exception()
                        if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                            logger.warning(
                                "Workspace voice bridge loop ended: org=%s err=%s",
                                state.workspace_id,
                                _scrub_all_secrets(type(exc).__name__),
                            )
            finally:
                for task in (t1, t2, t_tools, refresh_task_holder[0]):
                    if task is not None and not task.done():
                        task.cancel()
        with contextlib.suppress(Exception):
            await websocket.close(code=1000)
    except Exception as exc:
        logger.warning(
            "Workspace voice bridge closed: org=%s err=%s",
            state.workspace_id if state is not None else allowed_org.id,
            _scrub_all_secrets(type(exc).__name__),
        )
        with contextlib.suppress(Exception):
            await websocket.send_json({"type": "error", "message": "Live voice connection closed. Click Start to reconnect."})
            await websocket.close(code=1011)
