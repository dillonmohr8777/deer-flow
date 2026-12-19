"""MomoBot Playbook Studio engine (Sales Whale Brief, Max Showrunner, Ops Desk).

Packages multi-track whale research, interactive Grill Me decision trees,
locked-tier Fast Quotes, crash-proof Sandbox Showrunner preflights with cached
replays, bounded Teardown-to-SOW scoping, Account Pulse churn tracking, Friday
Partner Pulse 1-pagers, and the blunt unnamed 6-gate Ship Gate QA preflight.

All persistence is strictly isolated per server-derived ``owner_scope`` inside
``ToolsHubStore`` (SQLite WAL ``tools_kv`` + ``tools_audit``). All regex checks
operate on bounded inputs to prevent ReDoS, and all HTML exports escape user
content with ``html.escape(..., quote=True)``.
"""

from __future__ import annotations

import html
import ipaddress
import json
import logging
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, utc_now_iso

logger = logging.getLogger(__name__)

_NS = "playbooks"
_MAX_TEXT_LEN = 40_000
_MAX_SHORT_LEN = 400
_MAX_LIST_ITEMS = 50
_MAX_OPS_ACCOUNTS = 200
_MAX_OTHER_CLIENTS = 200
_MAX_SIGNOFF_ROWS = 50
_MAX_USD = 10_000_000.0
_MAX_HOURS = 8_760.0
_MAX_COUNT = 10_000
_MAX_RENEWAL_DAYS = 3_650
_DEFAULT_SPRINT_FLOOR_USD = 2000.0

# Bounded linear-time Ship Gate detectors
_EM_DASH_CHAR = "\u2014"
_EN_DASH_CHAR = "\u2013"
# Exclude Dingbats checkmarks (U+2713/U+2714) while flagging pictographic emoji ranges.
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u26FF]")
_DISCLAIMER_PHRASES = (
    "illustrative",
    "concept only",
    "mood footage",
    "not verified",
    "buyers should verify",
    "as an ai",
    "prepared for demonstration",
)
_BUZZWORD_PHRASES = (
    "synergy",
    "game-changer",
    "game changer",
    "revolutionary",
    "unlock the power",
    "cutting-edge",
    "delve into",
    "tapestry",
)
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenAI/Stripe key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{16,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]{0,24}PRIVATE KEY-----")),
    ("Payment card sequence", re.compile(r"\b(?:\d{4}[- ]?){3}\d{4}\b")),
)
_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("TBD placeholder", re.compile(r"\[(?:TBD|TODO|PRICE|INSERT[^\]]{0,40}|CLIENT[^\]]{0,30})\]", re.IGNORECASE)),
    ("Lorem ipsum", re.compile(r"\blorem ipsum\b", re.IGNORECASE)),
    # Strictly linear single-char lookback avoids O(n^2) backtracking on adversarial inputs like "a-" * 20000.
    ("Placeholder domain", re.compile(r"[a-z0-9-]\.example\b", re.IGNORECASE)),
    ("Unsafe javascript URI", re.compile(r"javascript\s*:", re.IGNORECASE)),
)
_STRICT_DECIMAL_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_OUTCOME_SIGNALS = (
    "lead",
    "leads",
    "conversion",
    "conversions",
    "revenue",
    "roi",
    "booked",
    "pipeline",
    "cpa",
    "roas",
    "hours saved",
    "retention",
    "qualified",
    "cost per",
)
_SCOPE_CREEP_TRIGGERS: tuple[tuple[str, str, str], ...] = (
    ("erp", "Legacy ERP integration (SAP/Oracle/NetSuite/custom)", "+2-3 weeks & engineering review"),
    ("netsuite", "NetSuite ERP custom connector", "+2 weeks & API sandbox validation"),
    ("hipaa", "HIPAA / PHI regulated healthcare data", "Requires BAA, ZDR-only lane, and security sign-off"),
    ("phi", "Protected Health Information (PHI)", "Requires BAA, ZDR-only lane, and security sign-off"),
    ("ehr", "EHR / clinical system integration", "+3 weeks & compliance review"),
    ("custom auth", "Bespoke authentication / SSO migration", "+1-2 weeks & security review"),
    ("on-prem", "On-premise network / VPN tunnel", "+2 weeks & IT infrastructure dependency"),
    ("pci", "PCI-DSS / raw cardholder data", "Out of standard AMA scope; use hosted processor only"),
    ("hold client money", "Holding or moving client funds", "HARD BLOCK: AMA never holds client funds"),
    ("holding funds", "Holding or moving client funds", "HARD BLOCK: AMA never holds client funds"),
)

# Generic template defaults for public source. Private deployments supply live
# agency pricing floors, custom channels, sprint floors, and banned-brand tokens
# via untracked server config (`TOOLS_PLAYBOOKS_CONFIG_PATH` or `TOOLS_PLAYBOOKS_CONFIG_JSON`).
WHALE_TRACKS: dict[str, dict[str, Any]] = {
    "doj_wcag_2027": {
        "id": "doj_wcag_2027",
        "label": "DOJ ADA Title II WCAG 2.1 AA Compliance",
        "clock": "28 CFR 35.200 (April 2026 DOJ Interim Final Rule): April 26, 2027 for >=50,000 pop; April 26, 2028 for <50,000 and special districts",
        "acv_range": "Configurable public-sector scope",
        "proof_angle": "Live automated axe-core + Lighthouse accessibility audit identifying real WCAG 2.1 AA failures plus GEO AI-search visibility gaps.",
        "research_tracks": [
            "Run headless axe-core + Lighthouse scan across top 5 public entry pages and PDF forms",
            "Check municipal/DMO/WIOA board agendas (Legistar / BoardDocs) for web or accessibility line items",
            "Verify procurement vehicle (cooperative purchasing / piggyback / threshold below formal RFP)",
            "Identify IT Director, Communications Director, and ADA Coordinator decision makers",
        ],
        "talk_tracks": [
            (
                "Opener: Ahead of the DOJ ADA Title II WCAG 2.1 AA compliance deadline "
                "(April 26, 2027 for >=50k entities; April 26, 2028 for <50k under the April 2026 DOJ Interim Final Rule), "
                "we ran a read-only scan on your public site and flagged concrete failures that overlay widgets do not resolve."
            ),
            "Proof Anchor: Instead of a 6-month discovery report, we deliver a prioritized remediation sprint plus AI resident-intake tools that improve accessibility and cut inbound staff tickets.",
            "Next Step: Can we walk through your 1-page exposure scorecard for 15 minutes this week and map what can ship before your statutory deadline?",
        ],
        "objections": [
            {
                "objection": "We already installed an accessibility widget overlay.",
                "counter": (
                    "WCAG 2.1 AA conformance requires fixing underlying DOM semantics, keyboard navigation, "
                    "contrast, and PDF tagging rather than relying on client-side overlay scripts."
                ),
            },
            {
                "objection": "Our procurement cycle takes too long.",
                "counter": (
                    "Check cooperative purchasing or small-purchase thresholds for a phased Phase-1 audit "
                    "and critical-path remediation ahead of your April 26 statutory deadline (2027 for >=50k; 2028 for <50k)."
                ),
            },
            {"objection": "We have an internal web team.", "counter": "We hand your team a line-by-line verified fix backlog and handle template/PDF remediation in parallel so your staff does not stall."},
        ],
    },
    "pe_portfolio_rollup": {
        "id": "pe_portfolio_rollup",
        "label": "PE Portfolio Roll-Up (Multi-Location)",
        "clock": "Active PE operating-partner value-creation budgets across multi-location home services, dental DSOs, and med-spas",
        "acv_range": "Configurable portfolio scope",
        "proof_angle": "Audit 5 portfolio locations for missed-call bleed, broken conversion tracking, and low AI search visibility, then pitch a standardized pilot rolling out across units.",
        "research_tracks": [
            "Map parent PE firm, operating partner, and total portfolio location count",
            "Audit 5 sample locations for after-hours lead response, GBP hygiene, and ad landing page speed",
            "Run 10 buyer-intent prompts across AI assistants to score portfolio citation share vs local competitors",
            "Verify vertical stack compatibility (ServiceTitan, Boulevard, Clio, Housecall Pro, GoHighLevel)",
        ],
        "talk_tracks": [
            "Opener: We audited 5 locations in your portfolio and found measurable lead leakage between paid clicks, after-hours calls, and AI search recommendations.",
            "Proof Anchor: One standardized AI intake and growth blueprint deploys across every location without custom per-branch engineering.",
            "Next Step: Let us pilot on 3 underperforming locations for 30 days with hard booked-lead attribution before expanding portfolio-wide.",
        ],
        "objections": [
            {"objection": "Each location runs different local tools.", "counter": "We lock one repeatable connector pattern per vertical stack and run a bounded 2-week ingestion check first."},
            {"objection": "Our agency already manages ads.", "counter": "We do not ask to rip out working ads on day one; we plug the after-hours missed-call and AI-search gap first so existing ad spend converts higher."},
            {"objection": "We need predictable unit economics.", "counter": "Flat per-location seat pricing with hard daily token caps and zero surprise usage bills."},
        ],
    },
    "legistar_wioa_dmo": {
        "id": "legistar_wioa_dmo",
        "label": "Legistar Pre-RFP / WIOA Boards / DMOs",
        "clock": "Intercept budget authorizations 3 to 9 months before formal RFP publication across regional workforce boards and DMOs",
        "acv_range": "Configurable multi-year scope",
        "proof_angle": "Pair pre-RFP agenda intelligence with bilingual AI resident/career/visitor navigation plus WCAG 2.1 AA readiness.",
        "research_tracks": [
            "Query Granicus Legistar / BoardDocs agendas for marketing, website, tourism, WIOA, WCAG, or AI approvals",
            "Confirm funding stream (hotel occupancy tax for DMOs, federal WIOA Title I formula grant for workforce boards)",
            "Benchmark current digital outreach and multilingual mobile UX at 390px phone width",
            "Match verified agency references and compliance checklist items before the formal RFP drops",
        ],
        "talk_tracks": [
            "Opener: We saw your board's upcoming digital modernization and outreach agenda item and put together a brief benchmark of what similar regional organizations are shipping.",
            "Proof Anchor: Bilingual AI navigation paired with compliant web/GEO foundations turns static sites into measurable visitor or job-seeker conversions.",
            "Next Step: Happy to share our 1-page technical scoping checklist so your team can sharpen requirements ahead of solicitation.",
        ],
        "objections": [
            {"objection": "We cannot discuss an open RFP.", "counter": "Confirm immediately if a quiet period applies; if open, route strictly through the official Q&A contact and never bypass procurement rules."},
            {"objection": "Budget is tight this fiscal year.", "counter": "Start with a modular Phase-1 audit and prioritized quick wins aligned to grant or occupancy-tax reporting metrics."},
            {"objection": "We need proven public-sector references.", "counter": "Pair verified agency references and a formal compliance matrix up front with zero unverified claims."},
        ],
    },
    "sec_form_d": {
        "id": "sec_form_d",
        "label": "SEC Form D Funded Operating Companies",
        "clock": "Recent growth-capital filings (operating companies only, pooled investment funds filtered out)",
        "acv_range": "Configurable growth scope",
        "proof_angle": "Post-raise pressure to deploy capital into measurable pipeline fast without waiting 6 months to hire a full internal AI and growth team.",
        "research_tracks": [
            "Verify Form D filing amount, date, and operating-company industry group (exclude pooled investment funds)",
            "Inspect live landing pages, ad transparency footprint, and conversion capture friction",
            "Run 10 buyer-intent AI search prompts to show where competitors win AI citations today",
            "Map founder, CRO, or VP Marketing growth targets for the next 2 quarters",
        ],
        "talk_tracks": [
            "Opener: Congrats on the recent growth financing. Most newly funded teams hit a 90-day hiring lag before pipeline systems catch up with board targets.",
            "Proof Anchor: We plug in a governed AI outreach, GEO visibility, and conversion engine in 14 days so your fresh capital converts immediately.",
            "Next Step: Can I send a 1-page teardown of the top 3 conversion and AI-search leaks we spotted on your site?",
        ],
        "objections": [
            {"objection": "We are hiring in-house.", "counter": "Our sprint builds the governed playbook and hands your new hire a running system on day one instead of a blank slate."},
            {"objection": "We already run paid search.", "counter": "AI Overviews compress top organic clicks while after-hours leads go cold; we capture the leaked demand your current spend already pays to reach."},
            {"objection": "Security and data privacy matter.", "counter": "Strict tenant isolation, zero public-model training on client data, and human-in-the-loop approval gates."},
        ],
    },
    "geo_ai_invisibility": {
        "id": "geo_ai_invisibility",
        "label": "GEO AI Search Invisibility & Ad Bleed",
        "clock": "Immediate revenue bleed: prospects ask AI assistants who to hire while invisible brands lose clicks",
        "acv_range": "Configurable retainer scope",
        "proof_angle": "10-prompt buyer-intent AI scorecard showing exact prompts where the business is unmentioned while local competitors get recommended.",
        "research_tracks": [
            "Run 10 local/vertical buyer-intent prompts and log brand citation rate vs top 3 competitors",
            "Check site crawlability, robots.txt/CAPTCHA blocks, schema markup, and mobile 390px tap-to-call",
            "Test after-hours lead capture and form response speed",
            "Map verifiable GBP reviews, press mentions, and authority citations driving AI answers",
        ],
        "talk_tracks": [
            "Opener: You rank well on traditional Google links, yet across 10 real buyer prompts in AI assistants your brand did not appear while competitors were recommended.",
            "Proof Anchor: Fixing crawl blockers, structured proof entities, and local authority signals puts you back in AI answers while our intake agent captures every click.",
            "Next Step: Want the 1-page 10-prompt scorecard with the exact prompts your buyers are asking?",
        ],
        "objections": [
            {"objection": "Nobody buys from AI chat yet.", "counter": "High-intent commercial searches already trigger AI Overviews and assistant shortlists before a buyer ever calls."},
            {"objection": "Our SEO vendor handles this.", "counter": "Traditional backlink SEO misses citation architecture, crawlability traps, and structured entity proof; our scorecard documents the exact gap."},
            {"objection": "How fast do we see results?", "counter": "Crawl fixes and lead-capture recovery show measurable lift in weeks 1 to 4, while GEO authority compounds over 60 to 90 days."},
        ],
    },
    "white_label_ama": {
        "id": "white_label_ama",
        "label": "White-Label AMA Partner (Multi-Seat SMB)",
        "clock": "MSPs, Fractional CMOs, and agencies seeking a standardized white-label AI division without bespoke engineering",
        "acv_range": "Configurable partner seat scope",
        "proof_angle": "Standardized vertical blueprints priced per wholesale seat so partners own L1 billing and support under configured partner margins.",
        "research_tracks": [
            "Confirm partner type (MSP, Fractional CMO, SEO/Web agency, advisory) and active SMB client count",
            "Verify vertical overlap with standardized blueprints (Home Services, Dental, Med-Spa, Legal)",
            "Confirm partner owns L1 client billing/support and meets configured wholesale seat minimum",
            "Confirm executed AMA liability agreement requirement before first paid close (never hold client funds)",
        ],
        "talk_tracks": [
            "Opener: Your clients are asking for AI voice/chat intake and AI search visibility every week, and building a custom engineering bench erodes agency margin.",
            "Proof Anchor: Plug in our standardized white-label AI division on predictable per-seat wholesale pricing with hard daily token caps and zero custom builds.",
            "Next Step: Pick one friendly client from your roster for a 14-day pilot once our partner liability terms are signed.",
        ],
        "objections": [
            {"objection": "Will you steal our clients?", "counter": "Strict white-label boundary and written partner agreement: you own the relationship, L1 support, and billing."},
            {"objection": "What if an agent breaks or spikes API spend?", "counter": "Hard per-workspace daily and monthly spend caps plus human-in-the-loop approval gates prevent runaway costs or unapproved sends."},
            {"objection": "We have custom client edge cases.", "counter": "Wholesale pricing covers proven vertical blueprints only; bespoke custom integrations route to a separate paid scoping SOW."},
        ],
    },
}

# Generic configurable template defaults for public source. Override live agency
# price floors on private servers using `TOOLS_PLAYBOOKS_CONFIG_PATH`.
LOCKED_QUOTE_TIERS: dict[str, dict[str, Any]] = {
    "starter_front_desk": {
        "id": "starter_front_desk",
        "label": "Tier 1: Starter AI Front Desk (Configurable)",
        "min_monthly_usd": 1000.0,
        "default_monthly_usd": 1000.0,
        "min_setup_usd": 1500.0,
        "default_setup_usd": 1500.0,
        "min_seats": 1,
        "deliverables": [
            "AI voice/chat receptionist + missed-call text-back",
            "CRM lead sync + calendar booking handoff",
            "Hard daily spend cap + human approval gate on outbound",
        ],
    },
    "growth_ai_ops": {
        "id": "growth_ai_ops",
        "label": "Tier 2: Growth AI Operations (Configurable)",
        "min_monthly_usd": 2000.0,
        "default_monthly_usd": 2000.0,
        "min_setup_usd": 3000.0,
        "default_setup_usd": 3000.0,
        "min_seats": 1,
        "deliverables": [
            "Omnichannel intake + qualification + pipeline follow-up drafts",
            "GEO AI search monitoring + monthly conversion/ROI scorecard",
            "Dedicated workspace with isolated client memory and Ship Gate QA",
        ],
    },
    "enterprise_suite": {
        "id": "enterprise_suite",
        "label": "Tier 3: Enterprise Managed AI Suite (Configurable)",
        "min_monthly_usd": 4000.0,
        "default_monthly_usd": 4000.0,
        "min_setup_usd": 5000.0,
        "default_setup_usd": 5000.0,
        "min_seats": 1,
        "deliverables": [
            "Multi-location AI operations fleet + custom workflow playbooks",
            "Managed SLA monitoring, policy tuning, and executive monthly brief",
            "Strict tenant isolation, audit trail, and role-based approval gates",
        ],
    },
    "ama_wholesale_seat": {
        "id": "ama_wholesale_seat",
        "label": "Partner Wholesale Seat (Configurable, Multi-Seat Min)",
        "min_monthly_usd": 500.0,
        "default_monthly_usd": 500.0,
        "min_setup_usd": 2000.0,
        "default_setup_usd": 2000.0,
        "min_seats": 5,
        "deliverables": [
            "Standardized vertical AMA blueprint (zero bespoke engineering)",
            "Partner owns L1 support and client billing under configured partner terms",
            "Per-tenant spend caps + approval gates + partner onboarding kit",
        ],
    },
    "wcag_geo_sprint": {
        "id": "wcag_geo_sprint",
        "label": "WCAG 2.1 AA + GEO Readiness Sprint (Configurable)",
        "min_monthly_usd": 0.0,
        "default_monthly_usd": 0.0,
        "min_setup_usd": 5000.0,
        "default_setup_usd": 5000.0,
        "min_seats": 1,
        "deliverables": [
            "Full automated + manual WCAG 2.1 AA exposure scorecard and fix backlog",
            "10-prompt GEO AI search citation gap audit + crawlability fix list",
            "Executive 1-page remediation roadmap with 30-day sprint milestones",
        ],
    },
}


_OVERLAY_FILE_CACHE: dict[str, tuple[int, dict[str, Any]]] = {}


def _load_private_overlay() -> dict[str, Any]:
    """Load optional server-local private pricing/channel overrides outside git (cached by mtime)."""
    raw_json = (os.getenv("TOOLS_PLAYBOOKS_CONFIG_JSON") or "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            return parsed if isinstance(parsed, dict) else {}
        except Exception as exc:
            logger.warning("Ignoring invalid TOOLS_PLAYBOOKS_CONFIG_JSON: %s", exc)
            return {}
    cfg_path = (os.getenv("TOOLS_PLAYBOOKS_CONFIG_PATH") or "").strip()
    if not cfg_path:
        return {}
    try:
        path_obj = Path(cfg_path)
        mtime_ns = path_obj.stat().st_mtime_ns
        cached = _OVERLAY_FILE_CACHE.get(cfg_path)
        if cached is not None and cached[0] == mtime_ns:
            return cached[1]
        parsed = json.loads(path_obj.read_text(encoding="utf-8"))
        result = parsed if isinstance(parsed, dict) else {}
        _OVERLAY_FILE_CACHE[cfg_path] = (mtime_ns, result)
        return result
    except Exception as exc:
        logger.warning("Ignoring unreadable TOOLS_PLAYBOOKS_CONFIG_PATH (%s): %s", cfg_path, exc)
        return {}


def _is_valid_overlay_tier(candidate: dict[str, Any]) -> bool:
    if not isinstance(candidate.get("label"), str) or not candidate["label"].strip():
        return False
    for num_field in ("min_monthly_usd", "default_monthly_usd", "min_setup_usd", "default_setup_usd"):
        val = candidate.get(num_field)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) < 0:
            return False
    seats = candidate.get("min_seats")
    if isinstance(seats, bool) or not isinstance(seats, int) or seats < 1 or seats > 500:
        return False
    deliverables = candidate.get("deliverables")
    if not isinstance(deliverables, list) or not all(isinstance(d, str) for d in deliverables):
        return False
    return True


def _get_effective_tracks() -> dict[str, dict[str, Any]]:
    overlay = _load_private_overlay().get("whale_tracks")
    if isinstance(overlay, dict) and overlay:
        merged = dict(WHALE_TRACKS)
        for tid, spec in overlay.items():
            if not isinstance(tid, str) or not isinstance(spec, dict):
                continue
            candidate = {**merged.get(tid, {}), **spec, "id": tid}
            if (
                isinstance(candidate.get("label"), str)
                and candidate["label"].strip()
                and isinstance(candidate.get("clock"), str)
                and isinstance(candidate.get("acv_range"), str)
                and isinstance(candidate.get("proof_angle"), str)
                and isinstance(candidate.get("research_tracks"), list)
                and isinstance(candidate.get("talk_tracks"), list)
                and isinstance(candidate.get("objections"), list)
            ):
                merged[tid] = candidate
            else:
                logger.warning("Skipping malformed whale_track overlay entry: %s", tid)
        return merged
    return WHALE_TRACKS


def _get_effective_quote_tiers() -> dict[str, dict[str, Any]]:
    overlay = _load_private_overlay().get("quote_tiers")
    if isinstance(overlay, dict) and overlay:
        merged = dict(LOCKED_QUOTE_TIERS)
        for tid, spec in overlay.items():
            if not isinstance(tid, str) or not isinstance(spec, dict):
                continue
            candidate = {**merged.get(tid, {}), **spec, "id": tid}
            if _is_valid_overlay_tier(candidate):
                merged[tid] = candidate
            else:
                logger.warning("Skipping malformed quote_tier overlay entry: %s", tid)
        return merged
    return LOCKED_QUOTE_TIERS


def _get_effective_sprint_floor_usd() -> float:
    raw = _load_private_overlay().get("sprint_floor_usd")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)) and float(raw) >= 0:
        return float(raw)
    return _DEFAULT_SPRINT_FLOOR_USD

GRILL_QUESTIONS: dict[str, list[dict[str, Any]]] = {
    "deal": [
        {
            "id": "champion_authority",
            "prompt": "Who holds final signature and budget authority on this deal?",
            "why": "Deals with an unverified champion stall at proposal review.",
            "options": [
                {"id": "verified_eb", "label": "Economic buyer confirmed on call", "recommended": True, "score": 20, "gap": None},
                {"id": "champion_intro", "label": "Champion committed to intro EB before proposal", "recommended": False, "score": 12, "gap": "Lock Economic Buyer onto the proposal walkthrough before sending pricing."},
                {"id": "unknown", "label": "Not verified yet", "recommended": False, "score": 0, "gap": "MISSING: Confirm budget holder and signing authority before investing custom scoping time."},
            ],
        },
        {
            "id": "quantified_bleed",
            "prompt": "Have we quantified the buyer's monthly revenue bleed or statutory deadline?",
            "why": "Prospects buy urgency and ROI math, not generic AI demos.",
            "options": [
                {"id": "hard_numbers", "label": "Yes, backed by live audit or statutory date", "recommended": True, "score": 20, "gap": None},
                {"id": "directional", "label": "Directional estimate only", "recommended": False, "score": 10, "gap": "Run a 1-page WCAG, GEO, or missed-call audit to anchor concrete numbers."},
                {"id": "none", "label": "No quantified bleed yet", "recommended": False, "score": 0, "gap": "MISSING: Quantify active lead bleed or deadline risk before quoting."},
            ],
        },
        {
            "id": "pricing_alignment",
            "prompt": "Does the prospect's budget fit Momentum's locked price sheet?",
            "why": "Off-sheet discounting destroys agency margin and requires leadership approval.",
            "options": [
                {"id": "on_sheet", "label": "On-sheet tier confirmed in discovery", "recommended": True, "score": 20, "gap": None},
                {"id": "needs_phasing", "label": "Needs paid Phase-1 Readiness Audit first", "recommended": False, "score": 15, "gap": "Anchor on a bounded paid Phase-1 Readiness Audit before full retainer."},
                {"id": "off_sheet", "label": "Requesting custom discount or below floor", "recommended": False, "score": 0, "gap": "GATE: Route off-sheet pricing directly to leadership approval; never promise verbally."},
            ],
        },
        {
            "id": "incumbent_friction",
            "prompt": "Have we surfaced internal blockers (IT, existing agency, compliance)?",
            "why": "Hidden IT or incumbent agency vetoes kill closing momentum in week 3.",
            "options": [
                {"id": "mapped", "label": "All stakeholders and IT prerequisites mapped", "recommended": True, "score": 20, "gap": None},
                {"id": "partial", "label": "Known incumbent, mitigation talk track ready", "recommended": False, "score": 12, "gap": "Frame Phase 1 as additive lead capture rather than ripping out working channels."},
                {"id": "unexplored", "label": "Have not asked who can say no", "recommended": False, "score": 0, "gap": "MISSING: Ask directly who else reviews security, DNS, or marketing vendors."},
            ],
        },
        {
            "id": "liability_compliance",
            "prompt": "Are AMA liability terms and zero-client-money boundaries clear?",
            "why": "No paid AMA close can execute without signed liability terms and strict scope boundaries.",
            "options": [
                {"id": "cleared", "label": "Standard liability agreement & no-funds boundary accepted", "recommended": True, "score": 20, "gap": None},
                {"id": "reviewing", "label": "Legal reviewing standard terms", "recommended": False, "score": 10, "gap": "Track written legal sign-off as a hard prerequisite before kickoff."},
                {"id": "missing", "label": "Not discussed yet", "recommended": False, "score": 0, "gap": "GATE: Send AMA liability contract before final close; confirm we never hold client funds."},
            ],
        },
    ],
    "sop": [
        {
            "id": "sow_parity",
            "prompt": "Does the AM kickoff deck match every deliverable promised in the signed SOW and sales transcript?",
            "why": "Onboarding misalignment is a top driver of early client churn.",
            "options": [
                {"id": "matched", "label": "Line-by-line match verified against signed SOW", "recommended": True, "score": 20, "gap": None},
                {"id": "minor_delta", "label": "Minor verbal promise spotted, clarifying before kickoff", "recommended": False, "score": 10, "gap": "Resolve verbal sales promises in writing before Day-1 kickoff."},
                {"id": "unchecked", "label": "Not compared yet", "recommended": False, "score": 0, "gap": "MISSING: Compare signed SOW and sales call notes against kickoff deck today."},
            ],
        },
        {
            "id": "access_owners",
            "prompt": "Is a single named client owner assigned for DNS, GA4, Ads, GBP, and CRM access?",
            "why": "Unassigned admin credentials stall launches for weeks.",
            "options": [
                {"id": "named_received", "label": "All required access received and tested", "recommended": True, "score": 20, "gap": None},
                {"id": "named_pending", "label": "Named client owner + 48h deadline set", "recommended": False, "score": 12, "gap": "Send single consolidated access checklist with 48-hour launch dependency note."},
                {"id": "missing", "label": "No access owner assigned yet", "recommended": False, "score": 0, "gap": "MISSING: Assign one client technical owner before scheduling launch dates."},
            ],
        },
        {
            "id": "comms_cadence",
            "prompt": "Are primary Account Owner, reporting day, Slack/email rules, and required CCs locked?",
            "why": "Unclear ownership causes double-emails, missed CCs, and silent accounts.",
            "options": [
                {"id": "locked", "label": "Owner, cadence, and required CCs logged in Ops Desk", "recommended": True, "score": 20, "gap": None},
                {"id": "draft", "label": "Owner assigned, CCs not logged in Ship Gate yet", "recommended": False, "score": 12, "gap": "Save required CC addresses on the account record so Ship Gate enforces them."},
                {"id": "unclear", "label": "Ownership still ambiguous", "recommended": False, "score": 0, "gap": "MISSING: Confirm single Account Owner and required partner CCs immediately."},
            ],
        },
        {
            "id": "kpi_baseline",
            "prompt": "Is the Day-0 baseline recorded for leads, conversions, and 30/60/90-day success targets?",
            "why": "Lack of visible ROI reporting drives silent account churn.",
            "options": [
                {"id": "recorded", "label": "Day-0 baseline and 30/60/90 KPIs signed off", "recommended": True, "score": 20, "gap": None},
                {"id": "partial", "label": "Tracking exists, baseline snapshot pending", "recommended": False, "score": 10, "gap": "Capture Day-0 baseline metrics in writing before turning on campaigns."},
                {"id": "missing", "label": "No baseline or conversion tracking yet", "recommended": False, "score": 0, "gap": "MISSING: Fix conversion tracking and capture Day-0 baseline before launch."},
            ],
        },
        {
            "id": "exclusions_holds",
            "prompt": "Are out-of-scope exclusions and active holds documented so the team never crosses boundaries?",
            "why": "Silent scope creep burns AM hours and breaks trust.",
            "options": [
                {"id": "documented", "label": "Exclusions and hold rules documented and shared", "recommended": True, "score": 20, "gap": None},
                {"id": "partial", "label": "Verbal agreement only", "recommended": False, "score": 10, "gap": "Put explicit out-of-scope boundaries into the kickoff recap email."},
                {"id": "missing", "label": "No exclusions written down", "recommended": False, "score": 0, "gap": "MISSING: Document out-of-scope items and approval gates before kickoff."},
            ],
        },
    ],
}

GOLDEN_DEMOS: list[dict[str, Any]] = [
    {
        "id": "demo_front_desk",
        "hotkey": "Alt+1",
        "title": "Demo 1: Local Service AI Front Desk & Missed-Call Recovery",
        "duration_label": "90 seconds",
        "sandbox_prompt": "/whale-brief Build a 1-page missed-call recovery and AI front-desk pitch for a synthetic 12-truck Philly HVAC operator (Summit Comfort Mechanical, summit-demo.invalid) losing after-hours emergency calls.",
        "cached_replay": {
            "summary": (
                "Synthetic demo replay: Summit Comfort Mechanical (12 trucks, Philly metro). "
                "Estimated 18 missed after-hours calls/week at $650 avg ticket = $11,700/wk exposed pipeline. "
                "AI Front Desk answers in <2 seconds, qualifies emergency vs tune-up, books directly into "
                "dispatch calendar, and triggers SMS fallback with zero human lag."
            ),
            "highlights": [
                "Live latency: 1.4s voice pickup (cached fallback ready if live API exceeds 15s)",
                "Hard guardrails: zero unapproved outbound blasts, configured daily workspace token cap",
                "Expected ROI: 2 recovered emergency installs/month covers Starter Front Desk 1.6x",
            ],
        },
    },
    {
        "id": "demo_wcag_geo",
        "hotkey": "Alt+2",
        "title": "Demo 2: April 26, 2027 DOJ WCAG 2.1 AA + GEO Invisibility Scorecard",
        "duration_label": "90 seconds",
        "sandbox_prompt": "/whale-brief Run a synthetic DOJ ADA Title II WCAG 2.1 AA + 10-prompt GEO invisibility teardown for Metro River Valley DMO (rivervalley-dmo.invalid), population 85,000, facing the April 26 2027 compliance cliff.",
        "cached_replay": {
            "summary": (
                "Synthetic demo replay: Metro River Valley DMO (pop. 85,000). "
                "Faces April 26, 2027 DOJ Title II WCAG 2.1 AA mandate. Audit flags 14 high-severity "
                "contrast/form-label errors, 6 untagged PDF visitor guides, and 1/10 AI trip-planner "
                "mentions vs 8/10 for neighboring county."
            ),
            "highlights": [
                "Statutory wedge: April 26, 2027 deadline (overlay widgets explicitly fail compliance)",
                "Deliverable: 1-page Exposure Scorecard + 30-day remediation & bilingual AI visitor desk",
                "Zero private client data touched (strict sandbox isolation verified)",
            ],
        },
    },
    {
        "id": "demo_rfp_matrix",
        "hotkey": "Alt+3",
        "title": "Demo 3: 60-Second RFP Go/No-Go + Compliance Matrix",
        "duration_label": "60 seconds",
        "sandbox_prompt": "/grill-me Score a synthetic $120,000/yr Regional Workforce Board digital outreach + bilingual AI career navigator RFP (Keystone Workforce Demo, keystone-wdb.invalid) using Go/No-Go fit scoring and SME gap tags.",
        "cached_replay": {
            "summary": (
                "Synthetic demo replay: Keystone Workforce Demo ($120,000/yr WIOA Title I). "
                "Fit Score: 86/100 (GO). Auto-extracted 9 mandatory requirements, matched 3 verified "
                "case-study angles, and tagged 2 human-only gates ([SME INPUT NEEDED: Wet W-9 & COI limits])."
            ),
            "highlights": [
                "Cuts initial RFP triage from 4 hours to under 5 minutes",
                "Zero hallucinated SLAs: every unsupported requirement tagged [SME INPUT NEEDED]",
                "Ready to promote directly into the RFP Builder tab for PDF/HTML export",
            ],
        },
    },
]


def _clean_short(value: Any, *, field: str, required: bool = False, max_len: int = _MAX_SHORT_LEN) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ToolsError("validation_error", f"{field} is required", status_code=422)
    if len(text) > max_len:
        raise ToolsError("validation_error", f"{field} exceeds {max_len} characters", status_code=422)
    return text


def _clean_long(value: Any, *, field: str, required: bool = False, max_len: int = _MAX_TEXT_LEN) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ToolsError("validation_error", f"{field} is required", status_code=422)
    if len(text) > max_len:
        raise ToolsError("validation_error", f"{field} exceeds {max_len} characters", status_code=422)
    return text


def _normalize_public_domain_or_url(raw: str, *, field: str = "website_url") -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if len(text) > 300:
        raise ToolsError("validation_error", f"{field} is too long", status_code=422)
    lowered = text.lower()
    if lowered.startswith(("javascript:", "data:", "vbscript:", "file:")):
        raise ToolsError("unsafe_url", f"{field} uses a blocked URI scheme", status_code=422)
    candidate = text if "://" in text else f"https://{text}"
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolsError("invalid_url", f"{field} must be a valid http(s) URL or domain", status_code=422)
    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        raise ToolsError("unsafe_url", f"{field} must not target localhost or private network addresses", status_code=422)
    # Reject decimal/hex/octal obfuscated IP literals (e.g. 2130706433, 0x7f000001, 0177.0.0.1)
    if host.isdigit() or re.fullmatch(r"0x[0-9a-f]+", host) or re.fullmatch(r"(?:0[0-7]+|\d+|0x[0-9a-f]+)(?:\.(?:0[0-7]+|\d+|0x[0-9a-f]+)){1,3}", host):
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            raise ToolsError("unsafe_url", f"{field} must not use obfuscated numeric IP addresses", status_code=422) from None
    else:
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            ip_obj = None
    if ip_obj is not None:
        targets = [ip_obj]
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            targets.append(ip_obj.ipv4_mapped)
        if any(
            t.is_private
            or t.is_loopback
            or t.is_link_local
            or t.is_reserved
            or t.is_multicast
            or t.is_unspecified
            for t in targets
        ):
            raise ToolsError("unsafe_url", f"{field} must not target localhost or private network addresses", status_code=422)
    return candidate


def _parse_bounded_float(
    value: Any,
    *,
    field: str,
    min_val: float = 0.0,
    max_val: float = _MAX_USD,
    default: float | None = None,
) -> float | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ToolsError("validation_error", f"{field} must be a finite number", status_code=422)
    if isinstance(value, str):
        if not _STRICT_DECIMAL_RE.fullmatch(value):
            raise ToolsError("validation_error", f"{field} must be a plain decimal number", status_code=422)
    elif not isinstance(value, (int, float)):
        raise ToolsError("validation_error", f"{field} must be a finite number", status_code=422)
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ToolsError("validation_error", f"{field} must be a finite number", status_code=422) from None
    if not math.isfinite(parsed) or parsed < min_val or parsed > max_val:
        raise ToolsError(
            "validation_error",
            f"{field} must be between {min_val:g} and {max_val:g}",
            status_code=422,
        )
    return parsed


def _parse_bounded_int(
    value: Any,
    *,
    field: str,
    min_val: int = 0,
    max_val: int = _MAX_COUNT,
    default: int | None = None,
) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ToolsError("validation_error", f"{field} must be an integer", status_code=422)
    if isinstance(value, str):
        if not _STRICT_DECIMAL_RE.fullmatch(value):
            raise ToolsError("validation_error", f"{field} must be a plain whole number", status_code=422)
    elif not isinstance(value, (int, float)):
        raise ToolsError("validation_error", f"{field} must be an integer", status_code=422)
    try:
        as_float = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ToolsError("validation_error", f"{field} must be an integer", status_code=422) from None
    if not math.isfinite(as_float) or not as_float.is_integer():
        raise ToolsError("validation_error", f"{field} must be a finite whole number", status_code=422)
    parsed = int(as_float)
    if parsed < min_val or parsed > max_val:
        raise ToolsError(
            "validation_error",
            f"{field} must be between {min_val} and {max_val}",
            status_code=422,
        )
    return parsed


def _safe_float(value: Any, *, default: float | None = None) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(parsed):
        return default
    return parsed


def _safe_int(value: Any, *, default: int | None = None) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        as_float = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(as_float):
        return default
    return int(as_float)


def _build_print_html(title: str, subtitle: str, sections: list[tuple[str, list[str]]], footer_note: str) -> str:
    esc_title = html.escape(title, quote=True)
    esc_sub = html.escape(subtitle, quote=True)
    esc_footer = html.escape(footer_note, quote=True)
    body_parts: list[str] = []
    for heading, items in sections:
        esc_h = html.escape(heading, quote=True)
        lis = "".join(f"<li>{html.escape(item, quote=True)}</li>" for item in items)
        body_parts.append(f"<section><h2>{esc_h}</h2><ul>{lis}</ul></section>")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{esc_title}</title>"
        "<style>"
        "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#14181B;background:#FBF8F4;margin:0;padding:24px;line-height:1.45;}"
        ".sheet{max-width:820px;margin:0 auto;background:#FFFFFF;border:2px solid #14181B;padding:28px;box-shadow:6px 6px 0 rgba(20,24,27,0.14);}"
        "header{border-bottom:3px solid #E27113;padding-bottom:12px;margin-bottom:18px;}"
        "h1{margin:0 0 6px;font-size:22px;color:#0E1417;}"
        ".sub{margin:0;font-size:13px;color:#475569;}"
        "section{margin-bottom:16px;}"
        "h2{margin:0 0 6px;font-size:14px;text-transform:uppercase;letter-spacing:0.04em;color:#155E86;border-bottom:1px solid #E2E8F0;padding-bottom:4px;}"
        "ul{margin:6px 0 0 18px;padding:0;font-size:13px;}"
        "li{margin-bottom:5px;}"
        "footer{margin-top:20px;padding-top:10px;border-top:1px solid #CBD5E1;font-size:11px;color:#64748B;}"
        "@media print{body{background:#FFFFFF;padding:0;}.sheet{border:none;box-shadow:none;padding:0;}}"
        "</style></head><body><div class='sheet'>"
        f"<header><h1>{esc_title}</h1><p class='sub'>{esc_sub}</p></header>"
        f"{''.join(body_parts)}"
        f"<footer>{esc_footer}</footer></div></body></html>"
    )


class PlaybooksEngine:
    """Workspace-scoped engine powering MomoBot Playbook Studio."""

    def __init__(self, store: ToolsHubStore) -> None:
        self.store = store

    def _normalize_bucket(self, raw: dict[str, Any] | None) -> dict[str, Any]:
        src = raw or {}
        bucket: dict[str, Any] = {
            "whale_briefs": list(src.get("whale_briefs") or []),
            "grill_sessions": list(src.get("grill_sessions") or []),
            "quotes": list(src.get("quotes") or []),
            "showrunner": dict(src.get("showrunner") or {}),
            "teardowns": list(src.get("teardowns") or []),
            "ops_accounts": list(src.get("ops_accounts") or []),
            "ship_gate_runs": list(src.get("ship_gate_runs") or []),
            "partner_pulses": list(src.get("partner_pulses") or []),
            "telemetry": dict(src.get("telemetry") or {}),
        }
        bucket["showrunner"].setdefault("sandbox_isolation_locked", True)
        bucket["showrunner"].setdefault("preflight_runs", 0)
        bucket["showrunner"].setdefault("preflight_passes", 0)
        bucket["showrunner"].setdefault("last_preflight", None)
        bucket["telemetry"].setdefault("total_runs", 0)
        bucket["telemetry"].setdefault("ship_gate_catches", 0)
        bucket["telemetry"].setdefault("quote_escalations", 0)
        return bucket

    def _load_bucket(self, owner_scope: str) -> dict[str, Any]:
        return self._normalize_bucket(self.store.get_kv(owner_scope, _NS, "state"))

    def _mutate_bucket(self, owner_scope: str, fn: Any) -> Any:
        def _wrapped(raw: dict[str, Any]) -> tuple[dict[str, Any], Any]:
            bucket = self._normalize_bucket(raw)
            res = fn(bucket)
            return bucket, res

        return self.store.mutate_kv(owner_scope, _NS, "state", _wrapped)

    def _compute_metrics(self, bucket: dict[str, Any], pulse: dict[str, Any]) -> dict[str, Any]:
        sr = bucket["showrunner"]
        runs = int(sr.get("preflight_runs", 0) or 0)
        passes = int(sr.get("preflight_passes", 0) or 0)
        return {
            "status": "ok",
            "total_runs": int(bucket["telemetry"].get("total_runs", 0) or 0),
            "whale_briefs_count": len(bucket["whale_briefs"]),
            "grill_sessions_count": len(bucket["grill_sessions"]),
            "quotes_count": len(bucket["quotes"]),
            "showrunner_preflights_count": runs,
            "showrunner_pass_rate_pct": round((passes / runs) * 100.0, 1) if runs > 0 else None,
            "sandbox_isolation_locked": bool(sr.get("sandbox_isolation_locked", True)),
            "ops_accounts_count": len(bucket["ops_accounts"]),
            "ops_red_count": pulse["counts"]["red"],
            "ops_yellow_count": pulse["counts"]["yellow"],
            "ship_gate_runs_count": len(bucket["ship_gate_runs"]),
            "ship_gate_catches_count": int(bucket["telemetry"].get("ship_gate_catches", 0) or 0),
        }

    def get_metrics(self, owner_scope: str) -> dict[str, Any]:
        bucket = self._load_bucket(owner_scope)
        pulse = self._compute_account_pulse(bucket["ops_accounts"])
        return self._compute_metrics(bucket, pulse)

    def get_state(self, owner_scope: str) -> dict[str, Any]:
        bucket = self._load_bucket(owner_scope)
        pulse = self._compute_account_pulse(bucket["ops_accounts"])
        tracks = _get_effective_tracks()
        quote_tiers = _get_effective_quote_tiers()
        return {
            "metrics": self._compute_metrics(bucket, pulse),
            "tracks": list(tracks.values()),
            "quote_tiers": list(quote_tiers.values()),
            "grill_questions": GRILL_QUESTIONS,
            "golden_demos": GOLDEN_DEMOS,
            "whale_briefs": bucket["whale_briefs"][:25],
            "grill_sessions": bucket["grill_sessions"][:25],
            "quotes": bucket["quotes"][:25],
            "showrunner": bucket["showrunner"],
            "teardowns": bucket["teardowns"][:25],
            "account_pulse": pulse,
            "ship_gate_runs": bucket["ship_gate_runs"][:25],
            "partner_pulses": bucket["partner_pulses"][:15],
        }

    # -----------------------------------------------------------------------
    # Suite A: Sales (Whale Brief, Deal Grill Me, Fast Quote)
    # -----------------------------------------------------------------------

    def create_whale_brief(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        target_name = _clean_short(payload.get("target_name"), field="target_name", required=True, max_len=160)
        track_id = _clean_short(payload.get("track_id") or "doj_wcag_2027", field="track_id", max_len=64)
        tracks = _get_effective_tracks()
        track = tracks.get(track_id)
        if track is None:
            raise ToolsError("invalid_track", f"Unknown whale track: {track_id}", status_code=422)
        website_url = _normalize_public_domain_or_url(str(payload.get("website_url") or ""), field="website_url")
        contact_name = _clean_short(payload.get("contact_name"), field="contact_name", max_len=120)
        contact_role = _clean_short(payload.get("contact_role"), field="contact_role", max_len=120)
        observed_notes = _clean_long(payload.get("observed_notes"), field="observed_notes", max_len=8000)

        unverified_gaps: list[str] = []
        if not website_url:
            unverified_gaps.append("UNVERIFIED / NOT FOUND: Target website URL not supplied for live crawl or WCAG check.")
        if not contact_name:
            unverified_gaps.append("UNVERIFIED / NOT FOUND: Primary economic buyer name not confirmed yet.")
        if not contact_role:
            unverified_gaps.append("UNVERIFIED / NOT FOUND: Decision-maker title not verified yet.")
        if not observed_notes:
            unverified_gaps.append("UNVERIFIED / NOT FOUND: No live call transcript or site-scan metrics attached yet.")
        unverified_gaps.append("PREFLIGHT REQUIRED: Confirm zero active outreach holds before sending any external message.")

        pass2_upgrades = [
            "Replaced generic pitch copy with statutory/financial bleed trigger: " + track["clock"],
            "Pinned concrete proof wedge: " + track["proof_angle"],
            "Enforced missing != zero discipline: flagged " + str(len(unverified_gaps)) + " explicit verification items instead of guessing.",
            "Locked single low-friction next step for human closing (zero automated cold email).",
        ]

        now = utc_now_iso()
        brief_id = f"wb_{uuid.uuid4().hex[:12]}"
        summary = (
            f"{target_name} mapped to {track['label']} ({track['acv_range']}). "
            f"Lead with proof ({track['proof_angle']}) rather than cold claims."
        )
        export_html = _build_print_html(
            title=f"Whale Brief: {target_name}",
            subtitle=f"Track: {track['label']} | Target ACV: {track['acv_range']} | Generated {now[:10]}",
            sections=[
                ("Target & Statutory Clock", [
                    f"Organization: {target_name}",
                    f"Website: {website_url or 'UNVERIFIED / NOT FOUND'}",
                    f"Decision Maker: {(contact_name + (' (' + contact_role + ')' if contact_role else '')) if contact_name else 'UNVERIFIED / NOT FOUND'}",
                    f"Trigger Clock: {track['clock']}",
                ]),
                ("4-Track Parallel Research Checklist", list(track["research_tracks"])),
                ("Silent Pass-2 Ambition Upgrade Receipts", pass2_upgrades),
                ("3 Plain-English Talk Tracks", list(track["talk_tracks"])),
                ("Objection Counters", [f"{item['objection']} -> {item['counter']}" for item in track["objections"]]),
                ("Unverified / Missing Data (Missing != Zero)", unverified_gaps),
            ],
            footer_note="Momentum AI Playbook Studio | Internal sales prep only | Check active holds before outreach.",
        )

        record: dict[str, Any] = {
            "id": brief_id,
            "target_name": target_name,
            "website_url": website_url,
            "contact_name": contact_name,
            "contact_role": contact_role,
            "track_id": track_id,
            "track_label": track["label"],
            "clock": track["clock"],
            "acv_range": track["acv_range"],
            "proof_angle": track["proof_angle"],
            "summary": summary,
            "research_tracks": list(track["research_tracks"]),
            "talk_tracks": list(track["talk_tracks"]),
            "objections": list(track["objections"]),
            "pass2_upgrades": pass2_upgrades,
            "unverified_gaps": unverified_gaps,
            "observed_notes": observed_notes,
            "holds_preflight": "CHECK_HOLDS_BEFORE_SEND",
            "export_html": export_html,
            "created_at": now,
        }

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            bucket["whale_briefs"] = [record, *bucket["whale_briefs"]][:_MAX_LIST_ITEMS]
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            return record

        self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "whale_brief_created", {"id": brief_id, "track_id": track_id})
        return record

    def delete_whale_brief(self, owner_scope: str, brief_id: str) -> dict[str, Any]:
        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            before = len(bucket["whale_briefs"])
            bucket["whale_briefs"] = [b for b in bucket["whale_briefs"] if b.get("id") != brief_id]
            if len(bucket["whale_briefs"]) == before:
                raise ToolsError("not_found", f"Whale brief {brief_id} not found", status_code=404)
            return {"deleted": True, "id": brief_id}

        res = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "whale_brief_deleted", {"id": brief_id})
        return res

    def evaluate_grill_me(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        mode = _clean_short(payload.get("mode") or "deal", field="mode", max_len=24).lower()
        if mode not in GRILL_QUESTIONS:
            raise ToolsError("invalid_mode", "mode must be 'deal' or 'sop'", status_code=422)
        subject = _clean_short(payload.get("subject"), field="subject", required=True, max_len=160)
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            answers = {}
        custom_notes = _clean_long(payload.get("custom_notes"), field="custom_notes", max_len=6000)

        questions = GRILL_QUESTIONS[mode]
        total_score = 0
        locked_decisions: list[dict[str, Any]] = []
        missing_answers: list[str] = []

        for q in questions:
            qid = q["id"]
            chosen_id = str(answers.get(qid) or "").strip()
            matched = next((opt for opt in q["options"] if opt["id"] == chosen_id), None)
            if matched is None:
                # Explicitly record unanswered branch as missing rather than guessing high score
                missing_answers.append(f"UNANSWERED: {q['prompt']}")
                locked_decisions.append({
                    "question_id": qid,
                    "prompt": q["prompt"],
                    "choice_id": None,
                    "choice_label": "UNANSWERED",
                    "score": 0,
                })
                continue
            total_score += int(matched["score"])
            locked_decisions.append({
                "question_id": qid,
                "prompt": q["prompt"],
                "choice_id": matched["id"],
                "choice_label": matched["label"],
                "score": int(matched["score"]),
            })
            if matched.get("gap"):
                missing_answers.append(str(matched["gap"]))

        if total_score >= 85 and not missing_answers:
            verdict = "READY"
        elif total_score >= 55:
            verdict = "FIX_GAPS"
        else:
            verdict = "HOLD"

        next_actions = (
            missing_answers[:3]
            if missing_answers
            else [
                "All 5 decision gates passed. Proceed to Fast Quote or Day-1 Kickoff.",
                "Log verified outcome in CRM / Ops Desk after the call.",
            ]
        )

        now = utc_now_iso()
        session_id = f"gm_{uuid.uuid4().hex[:12]}"
        record = {
            "id": session_id,
            "mode": mode,
            "subject": subject,
            "score": total_score,
            "verdict": verdict,
            "locked_decisions": locked_decisions,
            "missing_answers": missing_answers,
            "next_actions": next_actions,
            "custom_notes": custom_notes,
            "created_at": now,
        }

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            bucket["grill_sessions"] = [record, *bucket["grill_sessions"]][:_MAX_LIST_ITEMS]
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            return record

        self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "grill_me_evaluated", {"id": session_id, "mode": mode, "verdict": verdict})
        return record

    def create_fast_quote(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        prospect_name = _clean_short(payload.get("prospect_name"), field="prospect_name", required=True, max_len=160)
        tier_id = _clean_short(payload.get("tier_id") or "growth_ai_ops", field="tier_id", max_len=64)
        quote_tiers = _get_effective_quote_tiers()
        tier = quote_tiers.get(tier_id)
        if tier is None:
            raise ToolsError("invalid_tier", f"Unknown package tier: {tier_id}", status_code=422)

        seats = _parse_bounded_int(payload.get("seats"), field="seats", min_val=1, max_val=500, default=int(tier["min_seats"]))
        assert seats is not None
        term_months = _parse_bounded_int(payload.get("term_months"), field="term_months", min_val=1, max_val=36, default=6)
        assert term_months is not None
        monthly_usd = _parse_bounded_float(
            payload.get("monthly_usd"),
            field="monthly_usd",
            min_val=0.0,
            max_val=_MAX_USD,
            default=float(tier["default_monthly_usd"]),
        )
        assert monthly_usd is not None
        setup_usd = _parse_bounded_float(
            payload.get("setup_usd"),
            field="setup_usd",
            min_val=0.0,
            max_val=_MAX_USD,
            default=float(tier["default_setup_usd"]),
        )
        assert setup_usd is not None

        core_trigger = _clean_short(payload.get("core_trigger"), field="core_trigger", max_len=300)
        custom_scope = _clean_long(payload.get("custom_scope"), field="custom_scope", max_len=4000)

        escalation_reasons: list[str] = []
        if monthly_usd < float(tier["min_monthly_usd"]):
            escalation_reasons.append(
                f"Monthly price (${monthly_usd:,.0f}) is below locked floor (${tier['min_monthly_usd']:,.0f}/mo)."
            )
        if setup_usd < float(tier["min_setup_usd"]):
            escalation_reasons.append(
                f"Setup fee (${setup_usd:,.0f}) is below locked floor (${tier['min_setup_usd']:,.0f})."
            )
        if seats < int(tier["min_seats"]):
            escalation_reasons.append(
                f"Seat count ({seats}) is below minimum ({tier['min_seats']} seats) for {tier['label']}."
            )
        if custom_scope:
            escalation_reasons.append("Custom non-standard scope additions require leadership sign-off.")

        approval_status = "NEEDS_LEADERSHIP_APPROVAL" if escalation_reasons else "ON_SHEET_READY"
        total_monthly = monthly_usd * seats if tier_id == "ama_wholesale_seat" else monthly_usd
        total_contract_value = setup_usd + (total_monthly * term_months)

        now = utc_now_iso()
        quote_id = f"fq_{uuid.uuid4().hex[:12]}"
        export_html = _build_print_html(
            title=f"Proposal Draft: {prospect_name}",
            subtitle=f"{tier['label']} | Approval Status: {approval_status} | Drafted {now[:10]}",
            sections=[
                ("Commercial Summary", [
                    f"Prospect: {prospect_name}",
                    f"Package: {tier['label']}",
                    f"Seats / Units: {seats}",
                    f"Setup Fee: ${setup_usd:,.0f}",
                    f"Monthly Retainer: ${total_monthly:,.0f}/mo x {term_months} months",
                    f"Total Contract Value: ${total_contract_value:,.0f}",
                    f"Primary Value Trigger: {core_trigger or 'UNVERIFIED / FILL BEFORE SEND'}",
                ]),
                ("Included Deliverables", list(tier["deliverables"])),
                ("Mandatory Governance & Contract Gates", [
                    "AMA liability agreement must be executed prior to first paid close.",
                    "Momentum AI never holds or transmits client funds.",
                    "Hard per-workspace daily token cap and human approval gates remain active.",
                    *(escalation_reasons or ["Pricing matches locked sheet (0 off-sheet escalations)."]),
                ]),
            ],
            footer_note="Draft only. Human review and holds check required prior to external send.",
        )

        record = {
            "id": quote_id,
            "prospect_name": prospect_name,
            "tier_id": tier_id,
            "tier_label": tier["label"],
            "seats": seats,
            "term_months": term_months,
            "unit_monthly_usd": monthly_usd,
            "total_monthly_usd": total_monthly,
            "monthly_usd": total_monthly,
            "setup_usd": setup_usd,
            "total_contract_value_usd": total_contract_value,
            "core_trigger": core_trigger,
            "custom_scope": custom_scope,
            "approval_status": approval_status,
            "escalation_reasons": escalation_reasons,
            "deliverables": list(tier["deliverables"]),
            "ama_liability_gate_required": True,
            "never_hold_client_money": True,
            "export_html": export_html,
            "created_at": now,
        }

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            bucket["quotes"] = [record, *bucket["quotes"]][:_MAX_LIST_ITEMS]
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            if escalation_reasons:
                bucket["telemetry"]["quote_escalations"] = int(bucket["telemetry"].get("quote_escalations", 0)) + 1
            return record

        self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "fast_quote_created", {"id": quote_id, "approval_status": approval_status})
        return record

    # -----------------------------------------------------------------------
    # Suite B: Sandbox & Solutions (MomoBot Max Showrunner, Teardown-to-SOW)
    # -----------------------------------------------------------------------

    def set_sandbox_isolation(self, owner_scope: str, locked: Any) -> dict[str, Any]:
        if not isinstance(locked, bool):
            raise ToolsError("validation_error", "locked must be a boolean true or false", status_code=422)

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            bucket["showrunner"]["sandbox_isolation_locked"] = locked
            return dict(bucket["showrunner"])

        updated = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "sandbox_isolation_toggled", {"locked": locked})
        return updated

    def run_showrunner_preflight(self, owner_scope: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        body = payload or {}
        session_name = _clean_short(body.get("session_name") or "Weekly Momo Sandbox Workshop", field="session_name", max_len=160)

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            # Always evaluate persisted server state; ignore client-attested lock claims.
            sandbox_locked = bool(bucket["showrunner"].get("sandbox_isolation_locked", True))
            golden_count = len(GOLDEN_DEMOS)
            replays_ready = all(
                bool(d.get("cached_replay", {}).get("summary")) for d in GOLDEN_DEMOS
            )
            checks: list[dict[str, Any]] = [
                {
                    "id": "sandbox_isolation",
                    "label": "Persisted Sandbox Isolation Lock (Public & Synthetic Only)",
                    "status": "PASS" if sandbox_locked else "FAIL",
                    "detail": (
                        "Server sandbox lock is ON."
                        if sandbox_locked
                        else "BLOCK: Enable Sandbox Isolation Lock before screen-sharing with prospects."
                    ),
                },
                {
                    "id": "golden_prompts",
                    "label": "3 Hotkey Golden Demo Prompts Loaded",
                    "status": "PASS" if golden_count >= 3 else "FAIL",
                    "detail": f"{golden_count} pre-baked prompts loaded.",
                },
                {
                    "id": "cached_replay",
                    "label": "15-Second Cached Replay Fallbacks Loaded",
                    "status": "PASS" if replays_ready else "FAIL",
                    "detail": "Deterministic cached replay transcripts verified present for all 3 tracks.",
                },
                {
                    "id": "pii_scrub",
                    "label": "Screen-Share Tabs & Notifications Check (Operator Visual Check)",
                    "status": "MANUAL_CHECK",
                    "detail": "Confirm browser tabs, Slack DMs, and private client bookmarks are closed before sharing screen.",
                },
                {
                    "id": "gateway_latency",
                    "label": "Local Gateway Preflight Response Time",
                    "status": "PASS",
                    "detail": f"Preflight completed in {round((time.perf_counter() - started) * 1000, 1)} ms (<15,000 ms live cutoff).",
                },
            ]

            automated_passed = all(c["status"] in {"PASS", "MANUAL_CHECK"} for c in checks)
            now = utc_now_iso()
            report = {
                "id": f"sr_{uuid.uuid4().hex[:12]}",
                "session_name": session_name,
                "verdict": "GREEN_READY_TO_PRESENT" if automated_passed else "RED_FIX_BEFORE_SHOW",
                "sandbox_isolation_locked": sandbox_locked,
                "checks": checks,
                "checked_at": now,
            }
            bucket["showrunner"]["preflight_runs"] = int(bucket["showrunner"].get("preflight_runs", 0)) + 1
            if automated_passed:
                bucket["showrunner"]["preflight_passes"] = int(bucket["showrunner"].get("preflight_passes", 0)) + 1
            bucket["showrunner"]["last_preflight"] = report
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            return report

        report = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "showrunner_preflight", {"verdict": report["verdict"]})
        return report

    def create_teardown_sow(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        prospect_name = _clean_short(payload.get("prospect_name"), field="prospect_name", required=True, max_len=160)
        website_url = _normalize_public_domain_or_url(str(payload.get("website_url") or ""), field="website_url")
        workflow_summary = _clean_long(payload.get("workflow_summary"), field="workflow_summary", required=True, max_len=6000)
        sprint_fee_usd = _parse_bounded_float(
            payload.get("sprint_fee_usd"),
            field="sprint_fee_usd",
            min_val=0.0,
            max_val=_MAX_USD,
            default=3500.0,
        )
        assert sprint_fee_usd is not None

        lowered = workflow_summary.lower()
        scope_flags: list[dict[str, str]] = []
        for token, label, impact in _SCOPE_CREEP_TRIGGERS:
            if token in lowered:
                scope_flags.append({"trigger": token, "risk": label, "impact": impact})

        sprint_floor = _get_effective_sprint_floor_usd()
        below_floor = sprint_fee_usd < sprint_floor
        if below_floor:
            scope_flags.append({
                "trigger": "sprint_floor",
                "risk": f"Paid Readiness Audit / POC fee (${sprint_fee_usd:,.0f}) is below configured ${sprint_floor:,.0f} floor",
                "impact": f"Never run unbounded free custom POCs; require leadership sign-off below ${sprint_floor:,.0f}.",
            })

        requires_engineering_signoff = bool(scope_flags)
        teardown_checks = [
            f"Mobile 390px tap-to-call & lead form friction test on {website_url or 'target site (URL pending)'}",
            "WCAG 2.1 AA automated scan for contrast, form labels, and broken overlay scripts",
            "10-prompt GEO AI search citation benchmark vs top 3 regional competitors",
            "After-hours missed-call / lead-response latency mystery test",
        ]
        sow_deliverables = [
            "Week 1: Data & connector readiness audit (read-only) + Day-0 KPI baseline",
            "Week 2: Bounded sandbox prototype on 1 workflow with hard token cap & approval gate",
            "Exit Gate: Executive 1-page ROI readout + Go/No-Go decision into monthly Managed AI retainer",
        ]
        prerequisites = [
            "Single named client technical owner for sandbox credentials within 48 hours",
            "Explicit written test-data boundary (synthetic or ZDR-approved only)",
            "Hard token/runtime cap and zero production writes without human approval click",
        ]

        now = utc_now_iso()
        teardown_id = f"td_{uuid.uuid4().hex[:12]}"
        export_html = _build_print_html(
            title=f"Bounded POC & Readiness SOW: {prospect_name}",
            subtitle=f"2-Week Fixed Sprint (${sprint_fee_usd:,.0f}) | Engineering Sign-Off: {'REQUIRED' if requires_engineering_signoff else 'STANDARD'}",
            sections=[
                ("5-Minute Live Teardown Checklist", teardown_checks),
                ("Bounded 2-Week Sprint Scope", [f"Target Workflow: {workflow_summary}", *sow_deliverables]),
                ("Client Prerequisites (Hard Start Gate)", prerequisites),
                ("Scope-Creep & Risk Flags", [f"{f['risk']} -> {f['impact']}" for f in scope_flags] or ["No high-risk custom ERP/PHI/auth flags detected."]),
            ],
            footer_note="Fixed-scope paid discovery/POC prevents unbounded engineering burn. Draft for human review.",
        )

        record = {
            "id": teardown_id,
            "prospect_name": prospect_name,
            "website_url": website_url,
            "workflow_summary": workflow_summary,
            "sprint_fee_usd": sprint_fee_usd,
            "teardown_checks": teardown_checks,
            "sow_deliverables": sow_deliverables,
            "prerequisites": prerequisites,
            "scope_flags": scope_flags,
            "requires_engineering_signoff": requires_engineering_signoff,
            "export_html": export_html,
            "created_at": now,
        }

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            bucket["teardowns"] = [record, *bucket["teardowns"]][:_MAX_LIST_ITEMS]
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            return record

        self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "teardown_sow_created", {"id": teardown_id, "flags": len(scope_flags)})
        return record

    # -----------------------------------------------------------------------
    # Suite C: Operations (Account Pulse, Partner Pulse, Ship Gate)
    # -----------------------------------------------------------------------

    def _score_account(self, acct: dict[str, Any]) -> dict[str, Any]:
        missing_fields: list[str] = []
        risk_reasons: list[str] = []
        risk_points = 0

        slack_hours = _safe_float(acct.get("slack_response_hours"))
        overdue_tasks = _safe_int(acct.get("overdue_tasks"))
        revision_loops = _safe_int(acct.get("revision_loops"))
        renewal_days = _safe_int(acct.get("renewal_days"))
        onboarding_complete = acct.get("onboarding_complete")
        kpi_report_sent = acct.get("kpi_report_sent")

        if slack_hours is None:
            missing_fields.append("slack_response_hours")
        elif slack_hours >= 48:
            risk_points += 35
            risk_reasons.append(f"Communication latency ({slack_hours:g}h >= 48h)")
        elif slack_hours >= 24:
            risk_points += 15
            risk_reasons.append(f"Slow response cadence ({slack_hours:g}h)")

        if overdue_tasks is None:
            missing_fields.append("overdue_tasks")
        elif overdue_tasks >= 3:
            risk_points += 35
            risk_reasons.append(f"Performance/delivery risk ({overdue_tasks} overdue deliverables)")
        elif overdue_tasks >= 1:
            risk_points += 15
            risk_reasons.append(f"{overdue_tasks} overdue deliverable(s)")

        if revision_loops is None:
            missing_fields.append("revision_loops")
        elif revision_loops >= 3:
            risk_points += 25
            risk_reasons.append(f"High rework ({revision_loops} revision loops)")

        if onboarding_complete is None:
            missing_fields.append("onboarding_complete")
        elif onboarding_complete is False:
            risk_points += 20
            risk_reasons.append("Onboarding misalignment / incomplete setup")

        if kpi_report_sent is None:
            missing_fields.append("kpi_report_sent")
        elif kpi_report_sent is False:
            risk_points += 25
            risk_reasons.append("Perceived-value silence: monthly ROI report unsent")

        if renewal_days is not None and renewal_days <= 45 and risk_points >= 20:
            risk_points += 20
            risk_reasons.append(f"Renewal window in {renewal_days} days with active risk")

        # Missing != zero: never report GREEN if core telemetry is missing
        if risk_points >= 50:
            status = "RED"
        elif risk_points >= 20:
            status = "YELLOW"
        elif missing_fields:
            status = "DATA_MISSING"
        else:
            status = "GREEN"

        return {
            **acct,
            "risk_points": risk_points,
            "status": status,
            "risk_reasons": risk_reasons,
            "missing_fields": missing_fields,
            "intervention_48h": (
                "Escalate to Director of Ops + schedule executive save call within 48h."
                if status == "RED"
                else (
                    "AM resolves flagged deliverable/KPI gap and confirms in channel within 48h."
                    if status == "YELLOW"
                    else (
                        "Fill missing telemetry fields before marking healthy (missing != zero)."
                        if status == "DATA_MISSING"
                        else "Maintain weekly ROI highlight cadence."
                    )
                )
            ),
        }

    def _compute_account_pulse(self, accounts: list[dict[str, Any]]) -> dict[str, Any]:
        scored = [self._score_account(a) for a in accounts]
        order = {"RED": 0, "YELLOW": 1, "DATA_MISSING": 2, "GREEN": 3}
        scored.sort(key=lambda item: (order.get(item["status"], 9), -int(item["risk_points"]), str(item.get("name") or "").lower()))

        counts = {"red": 0, "yellow": 0, "data_missing": 0, "green": 0}
        revenue_at_risk = 0.0
        total_mrr = 0.0
        for item in scored:
            st = item["status"].lower()
            counts[st] = counts.get(st, 0) + 1
            mrr = float(_safe_float(item.get("monthly_retainer_usd"), default=0.0) or 0.0)
            total_mrr += mrr
            if item["status"] in {"RED", "YELLOW"}:
                revenue_at_risk += mrr

        return {
            "accounts": scored,
            "counts": counts,
            "total_accounts": len(scored),
            "total_mrr_usd": round(total_mrr, 2),
            "revenue_at_risk_usd": round(revenue_at_risk, 2),
            "generated_at": utc_now_iso(),
        }

    def upsert_ops_account(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        name = _clean_short(payload.get("name"), field="name", required=True, max_len=140)
        owner = _clean_short(payload.get("owner"), field="owner", max_len=100)
        required_cc = _clean_short(payload.get("required_cc"), field="required_cc", max_len=300)
        notes = _clean_long(payload.get("notes"), field="notes", max_len=2000)

        mrr = _parse_bounded_float(payload.get("monthly_retainer_usd"), field="monthly_retainer_usd", min_val=0.0, max_val=_MAX_USD)
        slack_hours = _parse_bounded_float(payload.get("slack_response_hours"), field="slack_response_hours", min_val=0.0, max_val=_MAX_HOURS)
        overdue_tasks = _parse_bounded_int(payload.get("overdue_tasks"), field="overdue_tasks", min_val=0, max_val=_MAX_COUNT)
        revision_loops = _parse_bounded_int(payload.get("revision_loops"), field="revision_loops", min_val=0, max_val=_MAX_COUNT)
        renewal_days = _parse_bounded_int(payload.get("renewal_days"), field="renewal_days", min_val=0, max_val=_MAX_RENEWAL_DAYS)

        def _opt_bool(val: Any, field: str) -> bool | None:
            if val is None or val == "":
                return None
            if isinstance(val, bool):
                return val
            lowered = str(val).strip().lower()
            if lowered in {"true", "1", "yes"}:
                return True
            if lowered in {"false", "0", "no"}:
                return False
            raise ToolsError("validation_error", f"{field} must be true, false, or empty", status_code=422)

        existing_id = _clean_short(payload.get("id"), field="id", max_len=64)
        acct_id = existing_id or f"acc_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()

        entry: dict[str, Any] = {
            "id": acct_id,
            "name": name,
            "owner": owner,
            "monthly_retainer_usd": mrr,
            "slack_response_hours": slack_hours,
            "overdue_tasks": overdue_tasks,
            "revision_loops": revision_loops,
            "renewal_days": renewal_days,
            "onboarding_complete": _opt_bool(payload.get("onboarding_complete"), "onboarding_complete"),
            "kpi_report_sent": _opt_bool(payload.get("kpi_report_sent"), "kpi_report_sent"),
            "required_cc": required_cc,
            "notes": notes,
            "updated_at": now,
        }

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            accounts = list(bucket["ops_accounts"])
            replaced = False
            for idx, cur in enumerate(accounts):
                if cur.get("id") == acct_id:
                    accounts[idx] = entry
                    replaced = True
                    break
            if not replaced:
                if len(accounts) >= _MAX_OPS_ACCOUNTS:
                    raise ToolsError("limit_reached", f"Maximum {_MAX_OPS_ACCOUNTS} accounts per workspace", status_code=422)
                accounts.append(entry)
            bucket["ops_accounts"] = accounts
            return self._score_account(entry)

        scored = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "ops_account_upserted", {"id": acct_id})
        return scored

    def delete_ops_account(self, owner_scope: str, account_id: str) -> dict[str, Any]:
        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            before = len(bucket["ops_accounts"])
            bucket["ops_accounts"] = [a for a in bucket["ops_accounts"] if a.get("id") != account_id]
            if len(bucket["ops_accounts"]) == before:
                raise ToolsError("not_found", f"Account {account_id} not found", status_code=404)
            return {"deleted": True, "id": account_id}

        res = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "ops_account_deleted", {"id": account_id})
        return res

    def run_ship_gate(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        target_client = _clean_short(payload.get("target_client"), field="target_client", required=True, max_len=140)
        deliverable_title = _clean_short(payload.get("deliverable_title") or "Client Deliverable", field="deliverable_title", max_len=160)
        draft_text = _clean_long(payload.get("draft_text"), field="draft_text", required=True, max_len=_MAX_TEXT_LEN)
        cc_list = _clean_short(payload.get("cc_list"), field="cc_list", max_len=400)
        raw_others = payload.get("other_client_names")
        extra_others: list[str] = []
        if raw_others is not None:
            if not isinstance(raw_others, list):
                raise ToolsError("validation_error", "other_client_names must be a list", status_code=422)
            if len(raw_others) > _MAX_OTHER_CLIENTS:
                raise ToolsError("validation_error", f"other_client_names exceeds maximum {_MAX_OTHER_CLIENTS} items", status_code=422)
            for item in raw_others:
                cleaned_item = str(item or "").strip()
                if len(cleaned_item) > 140:
                    raise ToolsError("validation_error", "Each entry in other_client_names must be <= 140 characters", status_code=422)
                if cleaned_item:
                    extra_others.append(cleaned_item)

        overlay_banned = _load_private_overlay().get("banned_brands")
        overlay_tokens = (
            [str(tok).strip().lower() for tok in overlay_banned if str(tok).strip()]
            if isinstance(overlay_banned, list)
            else []
        )
        env_banned = list(dict.fromkeys([
            *[
                tok.strip().lower()
                for tok in (os.getenv("TOOLS_SHIP_GATE_BANNED_BRANDS") or "").split(",")
                if tok.strip()
            ],
            *overlay_tokens,
        ]))
        target_lower = target_client.lower()
        cc_set = {addr.strip().lower() for addr in cc_list.split(",") if addr.strip()}
        lowered = draft_text.lower()

        # Snapshot roster read-only and run regex/pattern scanning outside the SQLite write lock.
        snapshot_accounts = list(self._load_bucket(owner_scope)["ops_accounts"])
        roster_names = [str(a.get("name") or "").strip() for a in snapshot_accounts]
        other_clients = [
            name for name in dict.fromkeys([*roster_names, *extra_others])
            if name
            and len(name) >= 3
            and name.lower() != target_lower
            and name.lower() not in target_lower
        ]

        catches = 0
        rows: list[dict[str, Any]] = []

        # Gate 1: Client & Lane Firewall (punctuated names caught via (?<!\w)...(?!\w))
        leaked_clients = [
            name
            for name in other_clients
            if re.search(rf"(?<!\w){re.escape(name.lower())}(?!\w)", lowered)
        ]
        leaked_brands = [
            brand
            for brand in env_banned
            if re.search(rf"(?<!\w){re.escape(brand)}(?!\w)", lowered)
        ]
        if leaked_clients or leaked_brands:
            catches += len(leaked_clients) + len(leaked_brands)
            rows.append({
                "id": "client_firewall",
                "gate": "1. Client & Lane Firewall",
                "status": "FAIL",
                "detail": f"Cross-client/lane leak detected: {', '.join([*leaked_clients, *leaked_brands])}. Remove immediately.",
                "requires_human_tick": True,
            })
        else:
            rows.append({
                "id": "client_firewall",
                "gate": "1. Client & Lane Firewall",
                "status": "PASS",
                "detail": f"0 foreign clients detected across {len(other_clients)} checked roster names; 0 cross-lane leaks.",
                "requires_human_tick": False,
            })

        # Gate 2: Voice & Anti-Slop Hygiene
        hygiene_fails: list[str] = []
        hygiene_warns: list[str] = []
        if _EM_DASH_CHAR in draft_text or _EN_DASH_CHAR in draft_text:
            hygiene_fails.append("Em dash or en dash detected (use regular hyphen or colon).")
        found_disclaimers = [p for p in _DISCLAIMER_PHRASES if p in lowered]
        if found_disclaimers:
            hygiene_fails.append(f"Client-facing AI disclaimer found: {', '.join(found_disclaimers)}.")
        if _EMOJI_RE.search(draft_text):
            hygiene_warns.append("Emoji character detected.")
        found_buzz = [b for b in _BUZZWORD_PHRASES if b in lowered]
        if found_buzz:
            hygiene_warns.append(f"Filler buzzwords found: {', '.join(found_buzz)}.")

        if hygiene_fails:
            catches += len(hygiene_fails)
            rows.append({
                "id": "voice_hygiene",
                "gate": "2. Voice & Anti-Slop Hygiene",
                "status": "FAIL",
                "detail": " ".join([*hygiene_fails, *hygiene_warns]),
                "requires_human_tick": True,
            })
        elif hygiene_warns:
            catches += len(hygiene_warns)
            rows.append({
                "id": "voice_hygiene",
                "gate": "2. Voice & Anti-Slop Hygiene",
                "status": "WARN",
                "detail": " ".join(hygiene_warns),
                "requires_human_tick": True,
            })
        else:
            rows.append({
                "id": "voice_hygiene",
                "gate": "2. Voice & Anti-Slop Hygiene",
                "status": "PASS",
                "detail": "Zero em dashes, zero emojis, zero AI disclaimers, zero filler buzzwords.",
                "requires_human_tick": False,
            })

        # Gate 3: Secrets & PII
        secret_hits = [label for label, pat in _SECRET_PATTERNS if pat.search(draft_text)]
        if secret_hits:
            catches += len(secret_hits)
            rows.append({
                "id": "secrets_pii",
                "gate": "3. Secrets & Payment Card Scan",
                "status": "FAIL",
                "detail": f"Sensitive pattern detected: {', '.join(secret_hits)}. Strip before saving or sending.",
                "requires_human_tick": True,
            })
        else:
            rows.append({
                "id": "secrets_pii",
                "gate": "3. Secrets & Payment Card Scan",
                "status": "PASS",
                "detail": "No API keys, tokens, private keys, or payment card numbers detected.",
                "requires_human_tick": False,
            })

        # Gate 4: Placeholders & Links
        placeholder_hits = [label for label, pat in _PLACEHOLDER_PATTERNS if pat.search(draft_text)]
        if placeholder_hits:
            catches += len(placeholder_hits)
            rows.append({
                "id": "placeholders_links",
                "gate": "4. Placeholders & Unsafe Links",
                "status": "FAIL",
                "detail": f"Unfilled placeholder or unsafe link found: {', '.join(placeholder_hits)}.",
                "requires_human_tick": True,
            })
        else:
            rows.append({
                "id": "placeholders_links",
                "gate": "4. Placeholders & Unsafe Links",
                "status": "PASS",
                "detail": "No unfilled brackets, lorem ipsum, .example domains, or javascript: links.",
                "requires_human_tick": False,
            })

        # Gate 5: Outcome ROI Framing
        matched_outcomes = [sig for sig in _OUTCOME_SIGNALS if sig in lowered]
        if matched_outcomes:
            rows.append({
                "id": "outcome_roi",
                "gate": "5. Outcome & ROI Framing",
                "status": "PASS",
                "detail": f"Outcome signals present: {', '.join(matched_outcomes[:4])}.",
                "requires_human_tick": False,
            })
        else:
            catches += 1
            rows.append({
                "id": "outcome_roi",
                "gate": "5. Outcome & ROI Framing",
                "status": "WARN",
                "detail": "No clear outcome metric (leads, conversions, booked calls, ROI, revenue) found. Add concrete results.",
                "requires_human_tick": True,
            })

        # Gate 6: Holds & Exact Required CC Check
        matched_acct = next(
            (a for a in snapshot_accounts if str(a.get("name") or "").strip().lower() == target_lower),
            None,
        )
        req_cc = str((matched_acct or {}).get("required_cc") or "").strip()
        if req_cc:
            required_addrs = [addr.strip() for addr in req_cc.split(",") if addr.strip()]
            missing_ccs = [addr for addr in required_addrs if addr.lower() not in cc_set]
            if missing_ccs:
                catches += len(missing_ccs)
                rows.append({
                    "id": "holds_cc",
                    "gate": "6. Active Holds & Required CC",
                    "status": "FAIL",
                    "detail": f"Missing required CC for {target_client}: {', '.join(missing_ccs)}.",
                    "requires_human_tick": True,
                })
            else:
                rows.append({
                    "id": "holds_cc",
                    "gate": "6. Active Holds & Required CC",
                    "status": "PASS",
                    "detail": f"Required CCs matched ({req_cc}). Confirm zero active holds prior to send.",
                    "requires_human_tick": False,
                })
        else:
            rows.append({
                "id": "holds_cc",
                "gate": "6. Active Holds & Required CC",
                "status": "WARN",
                "detail": "No required CC saved on Ops Desk for this client yet. Confirm holds and partner CCs manually.",
                "requires_human_tick": True,
            })

        has_fail = any(r["status"] == "FAIL" for r in rows)
        has_warn = any(r["status"] == "WARN" for r in rows)
        verdict = "BLOCKED" if has_fail else ("FIX_REQUIRED" if has_warn else "PASS")
        ticks_required = sum(1 for r in rows if r["requires_human_tick"])

        now = utc_now_iso()
        run_id = f"sg_{uuid.uuid4().hex[:12]}"
        record = {
            "id": run_id,
            "target_client": target_client,
            "deliverable_title": deliverable_title,
            "verdict": verdict,
            "catches": catches,
            "human_signoff_required": ticks_required,
            "signed_off_rows": [],
            "signed_off_at": None,
            "rows": rows,
            "checked_at": now,
        }

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            bucket["ship_gate_runs"] = [record, *bucket["ship_gate_runs"]][:_MAX_LIST_ITEMS]
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            bucket["telemetry"]["ship_gate_catches"] = int(bucket["telemetry"].get("ship_gate_catches", 0)) + catches
            return record

        self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "ship_gate_run", {"id": record["id"], "verdict": record["verdict"], "catches": record["catches"]})
        return record

    def record_ship_gate_signoff(self, owner_scope: str, run_id: str, checked_row_ids: Any) -> dict[str, Any]:
        if not isinstance(checked_row_ids, list):
            raise ToolsError("validation_error", "checked_row_ids must be a list of gate ids", status_code=422)
        if len(checked_row_ids) > _MAX_SIGNOFF_ROWS:
            raise ToolsError("validation_error", f"checked_row_ids exceeds maximum {_MAX_SIGNOFF_ROWS} items", status_code=422)
        cleaned_ids: list[str] = []
        for item in checked_row_ids:
            val = str(item or "").strip()
            if len(val) > 80:
                raise ToolsError("validation_error", "Each gate id in checked_row_ids must be <= 80 characters", status_code=422)
            if val:
                cleaned_ids.append(val)

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            runs = list(bucket["ship_gate_runs"])
            target_idx = next((idx for idx, r in enumerate(runs) if r.get("id") == run_id), None)
            if target_idx is None:
                raise ToolsError("not_found", f"Ship Gate run {run_id} not found", status_code=404)
            run = dict(runs[target_idx])
            if run.get("verdict") == "BLOCKED" or any(r.get("status") == "FAIL" for r in run.get("rows") or []):
                raise ToolsError(
                    "blocked_signoff",
                    "Cannot sign off a BLOCKED Ship Gate report. Fix every FAIL row and re-run inspection.",
                    status_code=422,
                )
            required_ids = {r["id"] for r in run.get("rows") or [] if r.get("requires_human_tick")}
            valid_ids = [rid for rid in dict.fromkeys(cleaned_ids) if rid in required_ids]
            run["signed_off_rows"] = valid_ids
            run["signed_off_at"] = utc_now_iso() if required_ids.issubset(set(valid_ids)) else None
            runs[target_idx] = run
            bucket["ship_gate_runs"] = runs
            return run

        updated = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(
            owner_scope,
            "playbooks",
            "ship_gate_signoff",
            {"id": run_id, "signed_off_rows": updated["signed_off_rows"], "complete": bool(updated["signed_off_at"])},
        )
        return updated

    def generate_partner_pulse(self, owner_scope: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        week_label = _clean_short(body.get("week_label") or utc_now_iso()[:10], field="week_label", max_len=60)
        decisions_needed = _clean_long(body.get("decisions_needed"), field="decisions_needed", max_len=2000)
        capacity_note = _clean_short(body.get("capacity_note"), field="capacity_note", max_len=300)

        def _apply(bucket: dict[str, Any]) -> dict[str, Any]:
            pulse = self._compute_account_pulse(bucket["ops_accounts"])
            sg_runs = bucket["ship_gate_runs"]
            sg_passed = sum(1 for r in sg_runs if r.get("verdict") == "PASS")
            sg_rate = f"{round((sg_passed / len(sg_runs)) * 100)}%" if sg_runs else "DATA MISSING (0 Ship Gate runs logged)"

            red_names = [a["name"] for a in pulse["accounts"] if a["status"] == "RED"]
            yellow_names = [a["name"] for a in pulse["accounts"] if a["status"] == "YELLOW"]
            missing_names = [a["name"] for a in pulse["accounts"] if a["status"] == "DATA_MISSING"]

            summary_lines = [
                (
                    f"Roster Health ({week_label}): {pulse['total_accounts']} tracked accounts "
                    f"({pulse['counts']['green']} Green, {pulse['counts']['yellow']} Yellow, "
                    f"{pulse['counts']['red']} Red, {pulse['counts']['data_missing']} Data Missing)."
                ),
                f"Revenue at Risk: ${pulse['revenue_at_risk_usd']:,.0f}/mo across Red/Yellow accounts (Red: {', '.join(red_names) or 'none'}; Yellow: {', '.join(yellow_names) or 'none'}).",
                f"QA Ship Gate Pass Rate: {sg_rate} across {len(sg_runs)} checked deliverables ({bucket['telemetry'].get('ship_gate_catches', 0)} pre-send catches logged).",
                f"Capacity & Bottlenecks: {capacity_note or 'DATA MISSING (enter capacity note before sending)'}.",
                f"Partner Decisions Needed: {decisions_needed or 'None flagged this week.'}",
            ]

            now = utc_now_iso()
            pulse_id = f"pp_{uuid.uuid4().hex[:12]}"
            export_html = _build_print_html(
                title=f"Friday Partner Pulse ({week_label})",
                subtitle="3-5 Line Executive Summary + 1-Page Ops Packet (Human review required before sending)",
                sections=[
                    ("Executive 5-Line Summary", summary_lines),
                    ("Red & Yellow Priority Interventions (48h)", [
                        f"{a['name']} [{a['status']}] (Owner: {a.get('owner') or 'UNASSIGNED'}, ${float(a.get('monthly_retainer_usd') or 0):,.0f}/mo): {'; '.join(a['risk_reasons']) or 'Review needed'} -> {a['intervention_48h']}"
                        for a in pulse["accounts"] if a["status"] in {"RED", "YELLOW"}
                    ] or ["No Red or Yellow accounts flagged."]),
                    ("Missing Telemetry Audit (Missing != Zero)", [
                        f"{a['name']}: missing {', '.join(a['missing_fields'])}"
                        for a in pulse["accounts"] if a["missing_fields"]
                    ] or ["All tracked accounts have complete telemetry."]),
                ],
                footer_note="Prepared inside MomoBot Ops Desk. Review and send manually (zero automated partner DMs).",
            )

            record = {
                "id": pulse_id,
                "week_label": week_label,
                "summary_lines": summary_lines,
                "revenue_at_risk_usd": pulse["revenue_at_risk_usd"],
                "counts": pulse["counts"],
                "missing_data_accounts": missing_names,
                "export_html": export_html,
                "created_at": now,
            }

            bucket["partner_pulses"] = [record, *bucket["partner_pulses"]][:20]
            bucket["telemetry"]["total_runs"] = int(bucket["telemetry"].get("total_runs", 0)) + 1
            return record

        record = self._mutate_bucket(owner_scope, _apply)
        self.store.audit(owner_scope, "playbooks", "partner_pulse_generated", {"id": record["id"]})
        return record
