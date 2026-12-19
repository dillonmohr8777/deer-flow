"""Upwork MRR Gig Engine + Momentum AI AMA Profile Kit with unbreakable $50/hr floor."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import uuid
from typing import TYPE_CHECKING, Any

from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, utc_now_iso

if TYPE_CHECKING:
    from app.gateway.tools_hub.ghl_engine import GhlEngine
    from app.gateway.tools_hub.rfp_engine import RfpEngine

MIN_HOURLY_RATE_USD = 50.0
MIN_FIXED_BUDGET_WITHOUT_RETAINER_USD = 500.0
BELOW_FLOOR_REJECTION_REASON = "Below $50/hr minimum rate floor"
MAX_IMPORT_TEXT_CHARS = 100_000
MAX_GIG_DESCRIPTION_CHARS = 20_000
MAX_PARSE_LINE_CHARS = 2_000

UPWORK_OAUTH_TOKEN_URL = "https://www.upwork.com/api/v3/oauth2/token"
UPWORK_GRAPHQL_URL = "https://api.upwork.com/graphql"

_UPWORK_NAMESPACE = "upwork"
_PROFILE_KV_KEY = "profile"
_API_KEY_SECRET_KEY = "api_key"
_API_SECRET_KEY = "api_secret"
_ACCESS_TOKEN_KEY = "access_token"
_REFRESH_TOKEN_KEY = "refresh_token"

VALID_GIG_STAGES = {
    "discovered",
    "shortlisted",
    "proposal_drafted",
    "proposal_ready",
    "applied",
    "interviewing",
    "won_mrr",
    "lost",
    "archived",
    "skipped",
}

ACTIVE_GIG_STAGES = {
    "shortlisted",
    "proposal_drafted",
    "proposal_ready",
    "applied",
    "interviewing",
    "won_mrr",
}

VALID_TONES = {"direct", "consultative", "executive", "technical"}

BRAND_ASSETS: dict[str, str] = {
    "logo_horizontal_svg": "/tools/brand/momentum-ai-logo-horizontal.svg",
    "logo_square_png": "/tools/brand/momentum-ai-logo-512.png",
    "mark_dark_png": "/tools/brand/ama-mark-dark.png",
    "wordmark_svg": "/tools/brand/ama-wordmark.svg",
    "horizontal_logo_svg": "/tools/brand/momentum-ai-logo-horizontal.svg",
    "horizontal_logo_dark_svg": "/tools/brand/momentum-ai-logo-horizontal-dark.svg",
    "square_avatar_png": "/tools/brand/momentum-ai-logo-512.png",
    "app_icon_svg": "/tools/brand/momentum-ai-app-icon.svg",
    "ama_mark_dark_png": "/tools/brand/ama-mark-dark.png",
    "ama_mark_light_png": "/tools/brand/ama-mark-light.png",
    "ama_wordmark_svg": "/tools/brand/ama-wordmark.svg",
    "ama_wordmark_dark_svg": "/tools/brand/ama-wordmark-dark.svg",
}

DEFAULT_RETAINER_TIERS: list[dict[str, Any]] = [
    {
        "id": "tier_foundation",
        "name": "Foundation Automation Retainer",
        "monthly_usd": 2500.0,
        "summary": "Core workflow maintenance, GoHighLevel CRM hygiene, API monitoring, and monthly KPI reporting.",
        "deliverables": [
            "Dedicated engineering capacity for workflow tuning and fixes",
            "Monthly pipeline and automation performance audit",
            "Priority Slack and email support with 1-business-day response",
        ],
    },
    {
        "id": "tier_growth",
        "name": "Growth AI and RevOps Retainer",
        "monthly_usd": 5000.0,
        "summary": "Custom AI agents, LinkedIn outbound systems, CRM pipeline builds, and weekly optimization sprints.",
        "deliverables": [
            "New AI workflow and CRM automations shipped every sprint",
            "Outbound sequence optimization and attribution tracking",
            "Bi-weekly strategy call with live metrics review",
        ],
    },
    {
        "id": "tier_partner",
        "name": "Dedicated AI Division Partner",
        "monthly_usd": 8500.0,
        "summary": "Full-stack AI agents, multi-location CRM architecture, web and SEO engineering, and priority SLA.",
        "deliverables": [
            "End-to-end AI agent systems, API integrations, and custom dashboards",
            "Full-stack web and technical SEO implementation",
            "Executive roadmap ownership and same-day production support",
        ],
    },
]

DEFAULT_SPECIALIZED_PROFILES: list[dict[str, Any]] = [
    {
        "id": "ai_agents",
        "slug": "ai_agents",
        "title": "AI Agents & Automation",
        "hourly_rate_usd": 125.0,
        "ideal_mrr_usd": 5000.0,
        "headline": "Production AI Agents, Workflow Automation & Tool Integrations",
        "overview": (
            "Momentum AI designs and deploys production AI agents that connect directly to your CRM, inbox, "
            "databases, and internal APIs. We focus on reliable tool calling, approval controls, audit logs, "
            "and automated test suites so your workflows keep running without babysitting."
        ),
        "skills": ["AI Agent Development", "Python", "FastAPI", "LangGraph", "API Integration", "Workflow Automation"],
    },
    {
        "id": "ghl_revops",
        "slug": "ghl_revops",
        "title": "GoHighLevel CRM & Revenue Ops",
        "hourly_rate_usd": 110.0,
        "ideal_mrr_usd": 3500.0,
        "headline": "GoHighLevel API v2, Pipeline Automation & Multi-Location RevOps",
        "overview": (
            "We build clean GoHighLevel API v2 architectures for agencies and multi-location operators: "
            "Private Integration Tokens, two-way contact and opportunity sync, custom fields, reliable "
            "workflow triggers, and executive reporting dashboards."
        ),
        "skills": ["GoHighLevel", "CRM Automation", "Webhook Engineering", "RevOps", "API Integration", "Pipeline Design"],
    },
    {
        "id": "linkedin_outbound",
        "slug": "linkedin_outbound",
        "title": "LinkedIn & Outbound Growth Systems",
        "hourly_rate_usd": 95.0,
        "ideal_mrr_usd": 3000.0,
        "headline": "LinkedIn Outbound Sequencing, CRM Sync & Lead Pipeline Systems",
        "overview": (
            "We replace brittle browser plugins with structured outbound systems: official LinkedIn API "
            "publishing, multi-step prospect staging, permanent reply and opt-out suppression, and direct "
            "GoHighLevel opportunity sync for predictable B2B pipeline."
        ),
        "skills": ["LinkedIn Lead Generation", "Outbound Sales Ops", "CRM Sync", "B2B Copywriting", "RevOps"],
    },
    {
        "id": "fullstack_web_seo",
        "slug": "fullstack_web_seo",
        "title": "Full-Stack Web & SEO",
        "hourly_rate_usd": 100.0,
        "ideal_mrr_usd": 2500.0,
        "headline": "Next.js, TypeScript, FastAPI & Conversion-Focused Technical SEO",
        "overview": (
            "Momentum AI ships fast, accessible web apps and high-converting landing systems backed by "
            "clean technical SEO, structured data, analytics tracking, and direct CRM lead capture."
        ),
        "skills": ["Next.js", "TypeScript", "Technical SEO", "Conversion Optimization", "PostgreSQL", "Playwright"],
    },
]

DEFAULT_SKILLS: list[str] = [
    "AI Agent Development",
    "GoHighLevel",
    "Python",
    "FastAPI",
    "Next.js",
    "TypeScript",
    "CRM Automation",
    "API Integration",
    "LinkedIn Lead Generation",
    "Technical SEO",
    "Workflow Automation",
    "Webhook Engineering",
    "RevOps",
    "Playwright",
    "SQLite / PostgreSQL",
]

DEFAULT_CASE_STUDIES: list[dict[str, Any]] = [
    {
        "id": "cs_momo_tools",
        "title": "Unified AI Workspace, LinkedIn Outreach, and GoHighLevel API v2 Hub",
        "client_type": "B2B Agency & Operations Teams",
        "track": "ai_agents",
        "outcome": (
            "Replaced third-party outreach seat spend with a multi-tenant workspace hub featuring encrypted vaults, "
            "official API integrations, deterministic outbound safety rules, and direct CRM deal sync."
        ),
        "summary": (
            "Built a multi-tenant AI operations hub with encrypted credential vaults, official API integrations, "
            "deterministic outbound safety rules, and direct CRM deal synchronization."
        ),
        "stack": ["Python", "FastAPI", "Next.js", "TypeScript", "GoHighLevel API v2", "LinkedIn API v2"],
        "deliverables": [
            "Encrypted credential management and per-owner tenant isolation",
            "GoHighLevel API v2 contacts, pipelines, opportunities, and dry-run workflow triggers",
            "Automated end-to-end test suite with zero live-credential leakage",
        ],
    },
    {
        "id": "cs_ghl_revops",
        "title": "Multi-Location GoHighLevel CRM & Lead Attribution Architecture",
        "client_type": "Multi-Location Service Businesses",
        "track": "ghl_revops",
        "outcome": (
            "Standardized lead routing, custom fields, opportunity stages, and webhook sync across client "
            "locations to eliminate dropped inquiries and accelerate follow-up."
        ),
        "summary": (
            "Standardized lead routing, custom fields, opportunity stages, and webhook sync across client "
            "locations to eliminate dropped inquiries and speed up follow-up."
        ),
        "stack": ["GoHighLevel", "Webhooks", "RevOps", "Python", "CRM Automation"],
        "deliverables": [
            "Automated contact upsert and deduplication across web forms and outbound lists",
            "Pipeline stage tracking tied directly to monthly KPI reporting",
            "Clean operator runbooks for non-technical account teams",
        ],
    },
    {
        "id": "cs_web_seo",
        "title": "High-Speed Local Business Web & Technical SEO Conversion Systems",
        "client_type": "Regional & Local Growth Brands",
        "track": "fullstack_web_seo",
        "outcome": (
            "Shipped mobile-first, WCAG-accessible web properties with structured local SEO metadata, "
            "instant CRM lead capture, and ongoing monthly CRO iteration."
        ),
        "summary": (
            "Designed responsive, WCAG-accessible web properties with structured local SEO metadata, "
            "instant lead capture into CRM pipelines, and clear conversion tracking."
        ),
        "stack": ["Next.js", "TypeScript", "Technical SEO", "Playwright", "CRM Integration"],
        "deliverables": [
            "Mobile-first responsive layouts with fast Core Web Vitals",
            "Direct form-to-CRM routing with spam protection",
            "Ongoing monthly CRO and search performance iteration",
        ],
    },
]

_KNOWN_SKILLS: tuple[str, ...] = (
    "GoHighLevel",
    "GHL",
    "AI Agent",
    "LangGraph",
    "OpenAI",
    "Gemini",
    "Python",
    "FastAPI",
    "Next.js",
    "TypeScript",
    "React",
    "LinkedIn",
    "CRM",
    "HubSpot",
    "Salesforce",
    "Automation",
    "Workflow",
    "Webhook",
    "API Integration",
    "n8n",
    "Make",
    "Zapier",
    "SEO",
    "RevOps",
    "Playwright",
    "SQL",
    "Voice AI",
    "Chatbot",
)

_RETAINER_SIGNAL_RE = re.compile(
    r"\b(retainer|ongoing|long[- ]term|monthly|per month|/mo|more than 6 months|3 to 6 months|"
    r"phase 2|continuous|fractional|part[- ]time|full[- ]time|30\+?\s{0,2}hrs?/w|dedicated)\b",
    re.IGNORECASE,
)

_HOURLY_RANGE_RE = re.compile(
    r"\$\s{0,3}([0-9]{1,5}(?:\.[0-9]{1,2})?)\s{0,3}(?:-|to)\s{0,3}\$?\s{0,3}([0-9]{1,5}(?:\.[0-9]{1,2})?)"
    r"(?:\s{0,3}(?:/\s{0,2}hr|/\s{0,2}hour|per\s{1,2}hour|hourly))?",
    re.IGNORECASE,
)
_HOURLY_SINGLE_RE = re.compile(
    r"\$\s{0,3}([0-9]{1,5}(?:\.[0-9]{1,2})?)\s{0,3}(?:/\s{0,2}hr|/\s{0,2}hour|per\s{1,2}hour|hourly)",
    re.IGNORECASE,
)
_FIXED_BUDGET_RE = re.compile(
    r"(?:est\.?\s{1,2}budget|fixed[- ]?price|budget)[:\s-]{1,4}\$\s{0,3}([0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{1,9}(?:\.[0-9]{1,2})?)\s{0,2}([kK])?",
    re.IGNORECASE,
)
_GENERIC_DOLLAR_RE = re.compile(
    r"\$\s{0,3}([0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{1,9}(?:\.[0-9]{1,2})?)\s{0,2}([kK])?",
)
_CLIENT_SPEND_RE = re.compile(
    r"\$\s{0,3}([0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{1,9}(?:\.[0-9]{1,2})?)\s{0,2}([kKmM])?\+?\s{1,3}(?:total\s{1,2})?spent\b",
    re.IGNORECASE,
)
_EST_HOURS_RE = re.compile(
    r"(?<![\d.])(\d{1,5}(?:\.\d{1,2})?)\s{0,3}(?:total\s{1,2})?(?:hours|hrs)\b(?!\s{0,2}/\s{0,2}w)",
    re.IGNORECASE,
)
_HRS_PER_WEEK_RE = re.compile(
    r"(?<!\d)(\d{1,3})(?:\+|(?:\s{0,2}(?:-|to)\s{0,2})(\d{1,3}))?\s{0,3}hrs?\s{0,2}/\s{0,2}(?:week|wk)\b",
    re.IGNORECASE,
)
_CONNECTS_RE = re.compile(
    r"(?<!\d)(\d{1,3})\s{0,3}connects\b|\bconnects[:\s-]{1,4}(\d{1,3})\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"']{1,1000}", re.IGNORECASE)
_RAW_GIG_SPLIT_RE = re.compile(r"\n[ \t]{0,16}-{3,64}[ \t]{0,16}\n")


def _clean_prose(text: str) -> str:
    return text.replace("\u2014", " - ").replace("\u2013", "-")


def _parse_finite_float(raw: Any, field_name: str, *, allow_none: bool = True) -> float | None:
    if raw is None or raw == "":
        if allow_none:
            return None
        raise ToolsError("invalid_number", f"{field_name} is required.", status_code=422)
    if isinstance(raw, bool):
        raise ToolsError("invalid_number", f"{field_name} must be a valid number.", status_code=422)
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ToolsError("invalid_number", f"{field_name} must be a valid number.", status_code=422) from exc
    if not math.isfinite(val):
        raise ToolsError("invalid_number", f"{field_name} must be a finite number.", status_code=422)
    return round(val, 2)


def _enforce_rate_floor(rate: float, label: str = "Hourly rate", *, profile_floor: float = MIN_HOURLY_RATE_USD) -> float:
    effective_floor = max(MIN_HOURLY_RATE_USD, float(profile_floor))
    if not math.isfinite(rate) or rate < effective_floor:
        raise ToolsError(
            "rate_below_floor",
            f"{label} (${rate:.2f}/hr) cannot be below the ${effective_floor:.0f}/hr minimum rate floor.",
            status_code=422,
        )
    return round(rate, 2)


def _parse_money_with_suffix(num_str: str, suffix: str | None) -> float:
    val = float(num_str.replace(",", ""))
    suf = (suffix or "").lower()
    if suf == "k":
        val *= 1000.0
    elif suf == "m":
        val *= 1_000_000.0
    return round(val, 2)


def _coerce_bool(raw: Any, default: bool = False) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("1", "true", "yes", "y", "verified"):
        return True
    if s in ("0", "false", "no", "n", "unverified"):
        return False
    return default


def _coerce_skills(raw: Any, fallback_text: str = "") -> list[str]:
    items: list[str] = []
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
    elif isinstance(raw, str) and raw.strip():
        items = [part.strip() for part in re.split(r"[,;|]", raw) if part.strip()]

    lower_fallback = fallback_text.lower()
    for skill in _KNOWN_SKILLS:
        if skill.lower() in lower_fallback:
            items.append(skill)

    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item[:60])
    return out[:20]


def _pick_specialized_track(title: str, description: str, skills: list[str]) -> str:
    blob = f"{title} {description} {' '.join(skills)}".lower()
    scores = {
        "ai_agents": sum(1 for k in ("ai", "agent", "llm", "openai", "gemini", "langgraph", "rag", "voice", "automation", "python", "fastapi", "n8n", "make") if k in blob),
        "ghl_revops": sum(1 for k in ("gohighlevel", "ghl", "highlevel", "crm", "pipeline", "revops", "hubspot", "webhook", "workflow") if k in blob),
        "linkedin_outbound": sum(1 for k in ("linkedin", "outbound", "lead gen", "prospecting", "cold email", "sequence", "sdr") if k in blob),
        "fullstack_web_seo": sum(1 for k in ("next.js", "nextjs", "react", "typescript", "seo", "website", "landing page", "wordpress", "shopify", "webflow") if k in blob),
    }
    best = max(scores.items(), key=lambda kv: kv[1])
    return best[0] if best[1] > 0 else "ai_agents"


def _parse_raw_gig_block(block: str) -> dict[str, Any]:
    bounded = block[:MAX_GIG_DESCRIPTION_CHARS]
    lines = [line.strip()[:MAX_PARSE_LINE_CHARS] for line in bounded.splitlines() if line.strip()]
    title = ""
    for line in lines:
        cleaned = re.sub(r"^(?:title|job)\s{0,2}:\s{0,2}", "", line, flags=re.IGNORECASE).strip()
        if cleaned and not cleaned.lower().startswith(("http://", "https://", "posted ", "hourly", "fixed-price", "payment ")):
            title = cleaned[:180]
            break
    if not title:
        title = (lines[0][:180] if lines else "Upwork Opportunity")

    lower = bounded.lower()
    hourly_min: float | None = None
    hourly_max: float | None = None
    fixed_budget: float | None = None
    budget_type = "hourly"

    is_hourly_hint = bool(re.search(r"\bhourly\b|/\s{0,2}hr|/\s{0,2}hour|per\s{1,2}hour", lower))
    is_fixed_hint = bool(re.search(r"\bfixed[- ]?price\b|\best\.?\s{1,2}budget\b|\bbudget\s{0,2}[:$-]", lower))

    range_match = _HOURLY_RANGE_RE.search(bounded)
    single_hourly_match = _HOURLY_SINGLE_RE.search(bounded)
    fixed_match = _FIXED_BUDGET_RE.search(bounded)

    range_has_hourly_unit = bool(
        range_match and re.search(r"/\s{0,2}hr|/\s{0,2}hour|per\s{1,2}hour|hourly", range_match.group(0), re.IGNORECASE)
    )
    use_range_as_hourly = bool(
        range_match
        and (
            range_has_hourly_unit
            or is_hourly_hint
            or (not is_fixed_hint and max(float(range_match.group(1)), float(range_match.group(2))) <= 400.0)
        )
    )

    if use_range_as_hourly and range_match:
        budget_type = "hourly"
        v1 = float(range_match.group(1))
        v2 = float(range_match.group(2))
        hourly_min = min(v1, v2)
        hourly_max = max(v1, v2)
    elif single_hourly_match:
        budget_type = "hourly"
        v = float(single_hourly_match.group(1))
        hourly_min = v
        hourly_max = v
    elif fixed_match:
        budget_type = "fixed"
        fixed_budget = _parse_money_with_suffix(fixed_match.group(1), fixed_match.group(2))
    elif is_fixed_hint:
        budget_type = "fixed"
        for m in _GENERIC_DOLLAR_RE.finditer(bounded):
            tail = bounded[m.end() : m.end() + 20].lower()
            if "spent" in tail:
                continue
            fixed_budget = _parse_money_with_suffix(m.group(1), m.group(2))
            break

    spend_match = _CLIENT_SPEND_RE.search(bounded)
    client_spend = _parse_money_with_suffix(spend_match.group(1), spend_match.group(2)) if spend_match else 0.0

    payment_verified = "payment verified" in lower or ("verified" in lower and "unverified" not in lower)

    est_hours_match = _EST_HOURS_RE.search(bounded)
    estimated_hours = float(est_hours_match.group(1)) if est_hours_match else None

    hrs_wk_match = _HRS_PER_WEEK_RE.search(bounded)
    hours_per_week: float | None = None
    if hrs_wk_match:
        low_h = float(hrs_wk_match.group(1))
        high_h = float(hrs_wk_match.group(2)) if hrs_wk_match.group(2) else low_h
        hours_per_week = round((low_h + high_h) / 2.0, 1)
    elif "less than 30 hrs" in lower:
        hours_per_week = 15.0
    elif "30+ hrs" in lower or "more than 30 hrs" in lower:
        hours_per_week = 30.0

    duration = ""
    for pat in ("More than 6 months", "3 to 6 months", "1 to 3 months", "Less than 1 month", "Ongoing", "Retainer"):
        if pat.lower() in lower:
            duration = pat
            break

    connects_required = 12
    conn_match = _CONNECTS_RE.search(bounded)
    if conn_match:
        raw_c = conn_match.group(1) or conn_match.group(2)
        if raw_c:
            connects_required = int(raw_c)

    url_match = _URL_RE.search(bounded)
    url = url_match.group(0).rstrip(".,);") if url_match else ""

    skills_line = ""
    for line in lines:
        if line.lower().startswith("skills:"):
            skills_line = line.split(":", 1)[1].strip()
            break

    skills = _coerce_skills(skills_line, fallback_text=bounded)

    return {
        "title": title,
        "description": bounded.strip(),
        "budget_type": budget_type,
        "hourly_min_usd": hourly_min,
        "hourly_max_usd": hourly_max,
        "fixed_budget_usd": fixed_budget,
        "estimated_hours": estimated_hours,
        "hours_per_week": hours_per_week,
        "duration": duration,
        "client_spend_usd": client_spend,
        "payment_verified": payment_verified,
        "connects_required": connects_required,
        "skills": skills,
        "url": url,
    }


def _parse_hours_per_week(raw: Any) -> tuple[float | None, str]:
    if raw is None or raw == "":
        return None, ""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val) and val > 0:
            return round(val, 1), f"{val:g} hrs/week"
        return None, ""
    text = str(raw).strip()[:200]
    if not text:
        return None, ""
    lower = text.lower()
    if "less than 30" in lower:
        return 15.0, text
    if "30+" in lower or "more than 30" in lower:
        return 30.0, text
    m = _HRS_PER_WEEK_RE.search(text)
    if m:
        low_h = float(m.group(1))
        high_h = float(m.group(2)) if m.group(2) else low_h
        return round((low_h + high_h) / 2.0, 1), text
    nums = re.findall(r"\d{1,3}(?:\.\d{1,2})?", text)
    if nums:
        vals = [float(n) for n in nums[:2]]
        return round(sum(vals) / len(vals), 1), text
    return None, text


def _evaluate_gig(raw: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    title = _clean_prose(str(raw.get("title") or "").strip())
    if not title:
        raise ToolsError("invalid_gig", "Upwork gig title is required.", status_code=400)

    raw_description = str(raw.get("description") or "").strip()
    if len(raw_description) > MAX_GIG_DESCRIPTION_CHARS:
        raise ToolsError(
            "input_too_large",
            f"Gig description exceeds maximum length of {MAX_GIG_DESCRIPTION_CHARS} characters.",
            status_code=422,
        )
    description = _clean_prose(raw_description)
    duration = str(raw.get("duration") or "").strip()
    url = str(raw.get("url") or raw.get("job_url") or "").strip()
    client_name = str(raw.get("client_name") or "").strip()
    client_company = str(raw.get("client_company") or "").strip()
    client_email = str(raw.get("client_email") or "").strip()
    client_rating = _parse_finite_float(raw.get("client_rating"), "client_rating")
    raw_sq = raw.get("screening_questions")
    screening_questions = (
        [_clean_prose(str(q).strip()) for q in raw_sq if str(q).strip()][:10]
        if isinstance(raw_sq, list)
        else []
    )

    hourly_min = _parse_finite_float(
        raw.get("hourly_min_usd") if "hourly_min_usd" in raw else raw.get("hourly_min", raw.get("min_rate")),
        "hourly_min_usd",
    )
    hourly_max = _parse_finite_float(
        raw.get("hourly_max_usd") if "hourly_max_usd" in raw else raw.get("hourly_max", raw.get("max_rate")),
        "hourly_max_usd",
    )
    single_hourly = _parse_finite_float(
        raw.get("hourly_rate_usd") if "hourly_rate_usd" in raw else raw.get("rate_usd"),
        "hourly_rate_usd",
    )
    if single_hourly is not None:
        if hourly_min is None:
            hourly_min = single_hourly
        if hourly_max is None:
            hourly_max = single_hourly

    fixed_budget = _parse_finite_float(
        raw.get("fixed_budget_usd") if "fixed_budget_usd" in raw else raw.get("fixed_budget", raw.get("budget_usd")),
        "fixed_budget_usd",
    )
    estimated_hours = _parse_finite_float(raw.get("estimated_hours"), "estimated_hours")
    hours_per_week_num, hours_per_week_label = _parse_hours_per_week(raw.get("hours_per_week"))
    client_spend = _parse_finite_float(
        raw.get("client_spend_usd") if "client_spend_usd" in raw else raw.get("client_spend", 0.0),
        "client_spend_usd",
    ) or 0.0
    payment_verified = _coerce_bool(raw.get("payment_verified"), default=False)

    connects_required_raw = raw.get("connects_required") if "connects_required" in raw else raw.get("connects", 12)
    try:
        connects_required = max(0, int(float(connects_required_raw or 12)))
    except (TypeError, ValueError):
        connects_required = 12

    connects_spent_raw = raw.get("connects_spent", 0)
    try:
        connects_spent = max(0, int(float(connects_spent_raw or 0)))
    except (TypeError, ValueError):
        connects_spent = 0

    raw_btype = str(raw.get("contract_type") or raw.get("budget_type") or "").strip().lower()
    if raw_btype in ("fixed", "fixed-price", "fixed_price"):
        budget_type = "fixed"
    elif raw_btype == "hourly":
        budget_type = "hourly"
    elif fixed_budget is not None and hourly_min is None and hourly_max is None:
        budget_type = "fixed"
    else:
        budget_type = "hourly"

    skills = _coerce_skills(raw.get("skills"), fallback_text=f"{title}\n{description}")
    specialized_track = _pick_specialized_track(title, description, skills)
    combined_text = f"{title}\n{description}\n{duration}\n{hours_per_week_label}"
    has_retainer_signal = bool(_RETAINER_SIGNAL_RE.search(combined_text))

    floor = max(MIN_HOURLY_RATE_USD, float(profile.get("min_hourly_rate_usd") or MIN_HOURLY_RATE_USD))
    target_rate = max(floor, float(profile.get("target_hourly_rate_usd") or 125.0))

    effective_hourly: float | None = None
    below_rate_floor = False
    rejection_reason = ""
    floor_reason = (
        BELOW_FLOOR_REJECTION_REASON
        if floor <= MIN_HOURLY_RATE_USD
        else f"Below ${floor:.0f}/hr minimum rate floor"
    )

    has_negative_numeric = any(
        val is not None and val < 0
        for val in (hourly_min, hourly_max, fixed_budget, estimated_hours)
    )
    if has_negative_numeric:
        below_rate_floor = True
        rejection_reason = floor_reason
        if budget_type == "hourly":
            neg_rates = [r for r in (hourly_min, hourly_max) if r is not None]
            effective_hourly = min(neg_rates) if neg_rates else None
    elif budget_type == "hourly":
        rates = [r for r in (hourly_min, hourly_max) if r is not None]
        if rates:
            effective_hourly = max(rates)
            if effective_hourly < floor:
                below_rate_floor = True
                rejection_reason = floor_reason
    else:
        if fixed_budget is not None:
            if estimated_hours is not None and estimated_hours > 0:
                effective_hourly = round(fixed_budget / estimated_hours, 2)
                if effective_hourly < floor:
                    below_rate_floor = True
                    rejection_reason = floor_reason
            if not below_rate_floor and fixed_budget < MIN_FIXED_BUDGET_WITHOUT_RETAINER_USD and not has_retainer_signal:
                below_rate_floor = True
                rejection_reason = floor_reason

    external_id = str(raw.get("external_id") or "").strip()
    if not external_id:
        ext_seed = url.lower() if url else f"{title.lower()}|{budget_type}|{hourly_min}|{hourly_max}|{fixed_budget}"
        external_id = hashlib.sha256(ext_seed.encode("utf-8")).hexdigest()[:16]

    if below_rate_floor:
        return {
            "external_id": external_id,
            "title": title[:200],
            "description": description,
            "budget_type": budget_type,
            "contract_type": budget_type,
            "hourly_min_usd": hourly_min,
            "hourly_max_usd": hourly_max,
            "fixed_budget_usd": fixed_budget,
            "estimated_hours": estimated_hours,
            "effective_hourly_usd": effective_hourly,
            "hours_per_week": hours_per_week_label or (f"{hours_per_week_num:g} hrs/week" if hours_per_week_num else ""),
            "hours_per_week_num": hours_per_week_num,
            "duration": duration,
            "has_retainer_signal": has_retainer_signal,
            "client_spend_usd": client_spend,
            "client_rating": client_rating,
            "payment_verified": payment_verified,
            "connects_required": connects_required,
            "connects_spent": connects_spent,
            "skills": skills,
            "screening_questions": screening_questions,
            "specialized_track": specialized_track,
            "url": url,
            "client_name": client_name,
            "client_company": client_company,
            "client_email": client_email,
            "below_rate_floor": True,
            "rejection_reason": rejection_reason,
            "mrr_score": 0,
            "score_breakdown": {
                "retainer_fit": 0,
                "rate_quality": 0,
                "client_quality": 0,
                "connects_roi": 0,
                "stack_match": 0,
            },
            "estimated_monthly_mrr_usd": 0.0,
            "recommended_bid_hourly_usd": None,
            "proposed_rate_usd": None,
            "recommendation": "skip_below_floor",
            "stage": "skipped",
        }

    # Score qualifying gig (>= $50/hr floor) across 5 axes (each 0..20, sum 1..100)
    lower = combined_text.lower()

    # 1. retainer_fit (0..20)
    retainer_fit = 4
    if "more than 6 months" in lower or "6+ months" in lower:
        retainer_fit += 8
    elif "3 to 6 months" in lower:
        retainer_fit += 6
    elif "1 to 3 months" in lower:
        retainer_fit += 4
    if hours_per_week_num is not None:
        if hours_per_week_num >= 25:
            retainer_fit += 4
        elif hours_per_week_num >= 10:
            retainer_fit += 3
    if has_retainer_signal:
        retainer_fit += 4
    retainer_fit = min(20, retainer_fit)

    # 2. rate_quality (0..20)
    if effective_hourly is not None:
        if effective_hourly >= 125:
            rate_quality = 20
        elif effective_hourly >= 95:
            rate_quality = 17
        elif effective_hourly >= 75:
            rate_quality = 14
        else:
            rate_quality = 11
    elif fixed_budget is not None:
        if fixed_budget >= 10_000:
            rate_quality = 20
        elif fixed_budget >= 5_000:
            rate_quality = 17
        elif fixed_budget >= 2_500:
            rate_quality = 14
        elif fixed_budget >= 1_000:
            rate_quality = 11
        else:
            rate_quality = 9
    else:
        rate_quality = 13

    # 3. client_quality (0..20)
    client_quality = 2
    if payment_verified:
        client_quality += 8
    if client_spend >= 50_000:
        client_quality += 10
    elif client_spend >= 10_000:
        client_quality += 8
    elif client_spend >= 1_000:
        client_quality += 5
    elif client_spend > 0:
        client_quality += 3
    if client_rating is not None and client_rating >= 4.7:
        client_quality += 2
    client_quality = min(20, client_quality)

    # Recommended bid hourly (ALWAYS >= floor >= 50.0)
    track_rates = {
        str(sp.get("slug") or sp.get("id")): max(floor, float(sp.get("hourly_rate_usd") or target_rate))
        for sp in (profile.get("specialized_profiles") or [])
        if isinstance(sp, dict)
    }
    track_target = max(floor, track_rates.get(specialized_track, target_rate))
    if budget_type == "hourly" and effective_hourly is not None:
        if effective_hourly >= track_target:
            recommended_bid = track_target
        else:
            recommended_bid = max(floor, effective_hourly)
    else:
        recommended_bid = track_target
    recommended_bid = round(max(MIN_HOURLY_RATE_USD, floor, recommended_bid), 2)

    # Estimated monthly MRR
    if budget_type == "hourly":
        est_monthly_hours = (hours_per_week_num * 4.0) if (hours_per_week_num and hours_per_week_num > 0) else (25.0 if has_retainer_signal else 20.0)
        est_monthly_hours = max(10.0, min(80.0, est_monthly_hours))
        estimated_monthly_mrr = round(recommended_bid * est_monthly_hours, 2)
    else:
        fb = fixed_budget or 2500.0
        if has_retainer_signal:
            estimated_monthly_mrr = round(max(2500.0, min(8500.0, fb * 0.5)), 2)
        elif fb >= 1500.0:
            estimated_monthly_mrr = round(max(1500.0, min(5000.0, fb * 0.4)), 2)
        else:
            estimated_monthly_mrr = round(max(1000.0, fb), 2)

    # 4. connects_roi (0..20)
    if connects_required <= 8:
        connects_roi = 18
    elif connects_required <= 12:
        connects_roi = 15
    elif connects_required <= 16:
        connects_roi = 12
    elif connects_required <= 20:
        connects_roi = 9
    else:
        connects_roi = 6
    if estimated_monthly_mrr >= 3000:
        connects_roi = min(20, connects_roi + 2)

    # 5. stack_match (0..20)
    stack_terms = (
        "ai", "agent", "llm", "gohighlevel", "ghl", "crm", "linkedin", "outbound",
        "automation", "workflow", "python", "fastapi", "next.js", "nextjs", "typescript",
        "api", "webhook", "seo", "voice", "n8n", "make", "zapier", "hubspot", "revops",
    )
    matched_terms = sum(1 for term in stack_terms if term in f"{lower} {' '.join(skills).lower()}")
    stack_match = min(20, 5 + matched_terms * 3)

    mrr_score = max(1, min(100, retainer_fit + rate_quality + client_quality + connects_roi + stack_match))

    if mrr_score >= 75:
        recommendation = "apply_now"
    elif mrr_score >= 58:
        recommendation = "strong_fit"
    elif mrr_score >= 40:
        recommendation = "review"
    else:
        recommendation = "skip"

    raw_stage = str(raw.get("stage") or "discovered").strip().lower()
    stage = raw_stage if raw_stage in VALID_GIG_STAGES else "discovered"

    return {
        "external_id": external_id,
        "title": title[:200],
        "description": description,
        "budget_type": budget_type,
        "contract_type": budget_type,
        "hourly_min_usd": hourly_min,
        "hourly_max_usd": hourly_max,
        "fixed_budget_usd": fixed_budget,
        "estimated_hours": estimated_hours,
        "effective_hourly_usd": effective_hourly,
        "hours_per_week": hours_per_week_label or (f"{hours_per_week_num:g} hrs/week" if hours_per_week_num else ""),
        "hours_per_week_num": hours_per_week_num,
        "duration": duration,
        "has_retainer_signal": has_retainer_signal,
        "client_spend_usd": client_spend,
        "client_rating": client_rating,
        "payment_verified": payment_verified,
        "connects_required": connects_required,
        "connects_spent": connects_spent,
        "skills": skills,
        "screening_questions": screening_questions,
        "specialized_track": specialized_track,
        "url": url,
        "client_name": client_name,
        "client_company": client_company,
        "client_email": client_email,
        "below_rate_floor": False,
        "rejection_reason": "",
        "mrr_score": mrr_score,
        "score_breakdown": {
            "retainer_fit": retainer_fit,
            "rate_quality": rate_quality,
            "client_quality": client_quality,
            "connects_roi": connects_roi,
            "stack_match": stack_match,
        },
        "estimated_monthly_mrr_usd": estimated_monthly_mrr,
        "recommended_bid_hourly_usd": recommended_bid,
        "proposed_rate_usd": recommended_bid,
        "recommendation": recommendation,
        "stage": stage,
    }


class UpworkEngine:
    """Upwork MRR Gig Scout, Hard $50/hr Enforcer, and Momentum AI Profile Kit."""

    def __init__(self, store: ToolsHubStore) -> None:
        self._store = store

    def _default_profile(self) -> dict[str, Any]:
        default_overview = (
            "Momentum AI is the AI engineering division of Momentum Digital and Momentum 360. "
            "We build production AI agents, GoHighLevel API v2 CRM automations, LinkedIn outbound "
            "systems, and high-converting web and SEO infrastructure for operating businesses. "
            "Every project starts with a fast Phase 1 win and transitions into predictable monthly "
            "optimization so your revenue systems compound over time."
        )
        return {
            "agency_name": "Momentum AI",
            "parent_brand": "Momentum Digital / Momentum 360",
            "website_url": "https://agents.needmomentum.com",
            "headline": "AI Agents, GoHighLevel CRM & Revenue Automation Systems",
            "min_hourly_rate_usd": MIN_HOURLY_RATE_USD,
            "hard_floor_hourly_usd": MIN_HOURLY_RATE_USD,
            "target_hourly_rate_usd": 125.0,
            "retainer_floor_usd": 2500.0,
            "retainer_floor_monthly_usd": 2500.0,
            "brand_assets": dict(BRAND_ASSETS),
            "retainer_tiers": [dict(t) for t in DEFAULT_RETAINER_TIERS],
            "overview": default_overview,
            "agency_overview": default_overview,
            "specialized_profiles": [dict(p) for p in DEFAULT_SPECIALIZED_PROFILES],
            "skills": list(DEFAULT_SKILLS),
            "portfolio_cases": [dict(c) for c in DEFAULT_CASE_STUDIES],
            "portfolio_case_studies": [dict(c) for c in DEFAULT_CASE_STUDIES],
            "upwork_client_id": "",
            "upwork_organization_id": "",
            "oauth_token_url": UPWORK_OAUTH_TOKEN_URL,
            "graphql_url": UPWORK_GRAPHQL_URL,
            "updated_at": None,
        }

    def get_profile(self, owner_scope: str) -> dict[str, Any]:
        profile = self._default_profile()
        stored = self._store.get_kv(owner_scope, _UPWORK_NAMESPACE, _PROFILE_KV_KEY)
        if isinstance(stored, dict):
            for key in (
                "agency_name",
                "parent_brand",
                "website_url",
                "headline",
                "retainer_tiers",
                "specialized_profiles",
                "skills",
                "upwork_client_id",
                "upwork_organization_id",
                "updated_at",
            ):
                if key in stored and stored[key] is not None:
                    profile[key] = stored[key]
            overview = stored.get("overview") or stored.get("agency_overview")
            if overview is not None:
                profile["overview"] = str(overview)
                profile["agency_overview"] = str(overview)
            cases = stored.get("portfolio_cases") or stored.get("portfolio_case_studies")
            if isinstance(cases, list):
                profile["portfolio_cases"] = cases
                profile["portfolio_case_studies"] = cases
            if "min_hourly_rate_usd" in stored and stored["min_hourly_rate_usd"] is not None:
                profile["min_hourly_rate_usd"] = max(MIN_HOURLY_RATE_USD, float(stored["min_hourly_rate_usd"]))
            if "target_hourly_rate_usd" in stored and stored["target_hourly_rate_usd"] is not None:
                profile["target_hourly_rate_usd"] = max(
                    profile["min_hourly_rate_usd"],
                    float(stored["target_hourly_rate_usd"]),
                )
            ret_floor = stored.get("retainer_floor_usd")
            if ret_floor is None:
                ret_floor = stored.get("retainer_floor_monthly_usd")
            if ret_floor is not None:
                val = max(0.0, float(ret_floor))
                profile["retainer_floor_usd"] = val
                profile["retainer_floor_monthly_usd"] = val

        api_key = self._store.get_secret(owner_scope, _UPWORK_NAMESPACE, _API_KEY_SECRET_KEY)
        api_secret = self._store.get_secret(owner_scope, _UPWORK_NAMESPACE, _API_SECRET_KEY)
        access_token = self._store.get_secret(owner_scope, _UPWORK_NAMESPACE, _ACCESS_TOKEN_KEY)
        configured = bool((api_key or profile["upwork_client_id"]) and (api_secret or access_token))
        profile["hard_floor_hourly_usd"] = MIN_HOURLY_RATE_USD
        profile["brand_assets"] = dict(BRAND_ASSETS)
        profile["api_configured"] = configured
        profile["upwork_api_configured"] = configured
        profile["has_api_key"] = bool(api_key or profile["upwork_client_id"])
        profile["has_api_secret"] = bool(api_secret)
        profile["has_access_token"] = bool(access_token)
        profile["api_key_masked"] = self._store.mask_secret(api_key or profile["upwork_client_id"] or None)
        profile["api_secret_masked"] = self._store.mask_secret(api_secret)
        profile["upwork_api_secret_masked"] = self._store.mask_secret(api_secret)
        profile["access_token_masked"] = self._store.mask_secret(access_token)
        profile["upwork_access_token_masked"] = self._store.mask_secret(access_token)
        return profile

    def update_profile(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Profile payload must be a JSON object.", status_code=400)

        current = self.get_profile(owner_scope)

        new_min = current["min_hourly_rate_usd"]
        if "min_hourly_rate_usd" in payload and payload["min_hourly_rate_usd"] is not None:
            parsed_min = _parse_finite_float(payload["min_hourly_rate_usd"], "min_hourly_rate_usd", allow_none=False)
            assert parsed_min is not None
            new_min = _enforce_rate_floor(parsed_min, "Minimum hourly rate", profile_floor=MIN_HOURLY_RATE_USD)

        new_target = current["target_hourly_rate_usd"]
        if "target_hourly_rate_usd" in payload and payload["target_hourly_rate_usd"] is not None:
            parsed_target = _parse_finite_float(payload["target_hourly_rate_usd"], "target_hourly_rate_usd", allow_none=False)
            assert parsed_target is not None
            new_target = _enforce_rate_floor(parsed_target, "Target hourly rate", profile_floor=new_min)
        else:
            new_target = max(new_min, new_target)

        retainer_floor = current["retainer_floor_monthly_usd"]
        raw_ret_floor = payload.get("retainer_floor_usd") if "retainer_floor_usd" in payload else payload.get("retainer_floor_monthly_usd")
        if raw_ret_floor is not None:
            parsed_ret = _parse_finite_float(raw_ret_floor, "retainer_floor_usd", allow_none=False)
            assert parsed_ret is not None
            if parsed_ret < 0:
                raise ToolsError("invalid_number", "retainer_floor_usd must be >= 0.", status_code=422)
            retainer_floor = parsed_ret

        specialized_profiles = current["specialized_profiles"]
        if "specialized_profiles" in payload and isinstance(payload["specialized_profiles"], list):
            validated_profiles: list[dict[str, Any]] = []
            for idx, sp in enumerate(payload["specialized_profiles"]):
                if not isinstance(sp, dict):
                    continue
                rate = _parse_finite_float(sp.get("hourly_rate_usd", new_target), "specialized profile hourly_rate_usd", allow_none=False)
                assert rate is not None
                _enforce_rate_floor(rate, f"Specialized profile '{sp.get('title', idx)}' hourly rate", profile_floor=new_min)
                slug = str(sp.get("slug") or sp.get("id") or f"track_{idx + 1}")[:48]
                validated_profiles.append(
                    {
                        "id": slug,
                        "slug": slug,
                        "title": _clean_prose(str(sp.get("title") or "Specialized Track").strip()[:120]),
                        "hourly_rate_usd": rate,
                        "ideal_mrr_usd": float(_parse_finite_float(sp.get("ideal_mrr_usd", retainer_floor), "ideal_mrr_usd") or retainer_floor),
                        "headline": _clean_prose(str(sp.get("headline") or "").strip()[:160]),
                        "overview": _clean_prose(str(sp.get("overview") or "").strip()[:1500]),
                        "skills": _coerce_skills(sp.get("skills")),
                    }
                )
            if validated_profiles:
                specialized_profiles = validated_profiles

        overview_val = payload.get("overview") if "overview" in payload else payload.get("agency_overview", current["agency_overview"])
        cleaned_overview = _clean_prose(str(overview_val or "").strip()[:3000])
        cases_val = (
            payload.get("portfolio_cases")
            if isinstance(payload.get("portfolio_cases"), list)
            else (
                payload.get("portfolio_case_studies")
                if isinstance(payload.get("portfolio_case_studies"), list)
                else current["portfolio_cases"]
            )
        )

        to_store: dict[str, Any] = {
            "agency_name": _clean_prose(str(payload.get("agency_name", current["agency_name"])).strip()[:120]) or "Momentum AI",
            "parent_brand": _clean_prose(str(payload.get("parent_brand", current["parent_brand"])).strip()[:160]),
            "website_url": str(payload.get("website_url", current["website_url"])).strip()[:240],
            "headline": _clean_prose(str(payload.get("headline", current["headline"])).strip()[:160]),
            "overview": cleaned_overview,
            "agency_overview": cleaned_overview,
            "min_hourly_rate_usd": new_min,
            "target_hourly_rate_usd": new_target,
            "retainer_floor_usd": retainer_floor,
            "retainer_floor_monthly_usd": retainer_floor,
            "retainer_tiers": payload.get("retainer_tiers") if isinstance(payload.get("retainer_tiers"), list) else current["retainer_tiers"],
            "specialized_profiles": specialized_profiles,
            "skills": _coerce_skills(payload["skills"]) if "skills" in payload else current["skills"],
            "portfolio_cases": cases_val,
            "portfolio_case_studies": cases_val,
            "upwork_client_id": str(
                payload.get("upwork_client_id", payload.get("client_id", current["upwork_client_id"])) or ""
            ).strip()[:160],
            "upwork_organization_id": str(
                payload.get("upwork_organization_id", payload.get("organization_id", current["upwork_organization_id"])) or ""
            ).strip()[:160],
            "updated_at": utc_now_iso(),
        }

        raw_api_key = payload.get("api_key")
        if raw_api_key is None:
            raw_api_key = payload.get("upwork_api_key")
        if raw_api_key is not None:
            k_val = str(raw_api_key).strip()
            if k_val == "":
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _API_KEY_SECRET_KEY, None)
            elif not k_val.startswith("••••"):
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _API_KEY_SECRET_KEY, k_val)

        raw_secret = payload.get("api_secret")
        if raw_secret is None:
            raw_secret = payload.get("upwork_api_secret")
        if raw_secret is None:
            raw_secret = payload.get("client_secret")
        if raw_secret is not None:
            s_val = str(raw_secret).strip()
            if s_val == "":
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _API_SECRET_KEY, None)
            elif not s_val.startswith("••••"):
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _API_SECRET_KEY, s_val)

        raw_token = payload.get("access_token")
        if raw_token is None:
            raw_token = payload.get("upwork_access_token")
        if raw_token is not None:
            t_val = str(raw_token).strip()
            if t_val == "":
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _ACCESS_TOKEN_KEY, None)
            elif not t_val.startswith("••••"):
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _ACCESS_TOKEN_KEY, t_val)

        raw_refresh = payload.get("refresh_token")
        if raw_refresh is None:
            raw_refresh = payload.get("upwork_refresh_token")
        if raw_refresh is not None:
            r_val = str(raw_refresh).strip()
            if r_val == "":
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _REFRESH_TOKEN_KEY, None)
            elif not r_val.startswith("••••"):
                self._store.set_secret(owner_scope, _UPWORK_NAMESPACE, _REFRESH_TOKEN_KEY, r_val)

        self._store.set_kv(owner_scope, _UPWORK_NAMESPACE, _PROFILE_KV_KEY, to_store)
        self._store.audit(
            owner_scope,
            "upwork",
            "update_profile",
            {
                "min_hourly_rate_usd": new_min,
                "target_hourly_rate_usd": new_target,
            },
        )
        return self.get_profile(owner_scope)

    def _hydrate_gig(self, row: Any) -> dict[str, Any]:
        payload = json.loads(str(row["payload_json"] or "{}"))
        if not isinstance(payload, dict):
            payload = {}
        below_floor = bool(row["below_rate_floor"])
        btype = str(payload.get("contract_type") or payload.get("budget_type") or "hourly")
        proposal = payload.get("proposal") if isinstance(payload.get("proposal"), dict) else None
        ghl_sync = payload.get("ghl_sync") if isinstance(payload.get("ghl_sync"), dict) else None
        linked_rfp_id = payload.get("linked_rfp_id")
        return {
            "id": str(row["id"]),
            "external_id": str(row["external_id"]),
            "title": str(row["title"]),
            "description": str(payload.get("description") or ""),
            "budget_type": btype,
            "contract_type": btype,
            "hourly_min_usd": payload.get("hourly_min_usd"),
            "hourly_max_usd": payload.get("hourly_max_usd"),
            "fixed_budget_usd": payload.get("fixed_budget_usd"),
            "estimated_hours": payload.get("estimated_hours"),
            "effective_hourly_usd": payload.get("effective_hourly_usd"),
            "hours_per_week": payload.get("hours_per_week") or "",
            "hours_per_week_num": payload.get("hours_per_week_num"),
            "duration": str(payload.get("duration") or ""),
            "has_retainer_signal": bool(payload.get("has_retainer_signal", False)),
            "client_spend_usd": float(payload.get("client_spend_usd") or 0.0),
            "client_rating": payload.get("client_rating"),
            "payment_verified": bool(payload.get("payment_verified", False)),
            "connects_required": int(payload.get("connects_required") or 12),
            "connects_spent": int(row["connects_spent"]),
            "skills": payload.get("skills") if isinstance(payload.get("skills"), list) else [],
            "screening_questions": payload.get("screening_questions") if isinstance(payload.get("screening_questions"), list) else [],
            "specialized_track": str(payload.get("specialized_track") or "ai_agents"),
            "url": str(payload.get("url") or ""),
            "client_name": str(payload.get("client_name") or ""),
            "client_company": str(payload.get("client_company") or ""),
            "client_email": str(payload.get("client_email") or ""),
            "below_rate_floor": below_floor,
            "rejection_reason": str(payload.get("rejection_reason") or (BELOW_FLOOR_REJECTION_REASON if below_floor else "")),
            "mrr_score": 0 if below_floor else int(row["mrr_score"]),
            "score_breakdown": payload.get("score_breakdown") or {
                "retainer_fit": 0,
                "rate_quality": 0,
                "client_quality": 0,
                "connects_roi": 0,
                "stack_match": 0,
            },
            "estimated_monthly_mrr_usd": 0.0 if below_floor else float(row["estimated_monthly_mrr_usd"]),
            "recommended_bid_hourly_usd": None if below_floor else payload.get("recommended_bid_hourly_usd"),
            "proposed_rate_usd": None if below_floor else payload.get("proposed_rate_usd"),
            "proposed_mrr_usd": payload.get("proposed_mrr_usd"),
            "recommendation": "skip_below_floor" if below_floor else str(payload.get("recommendation") or "review"),
            "stage": "skipped" if below_floor else str(row["stage"]),
            "notes": str(payload.get("notes") or ""),
            "proposal": proposal,
            "proposal_text": str(proposal.get("cover_letter") or "") if proposal else "",
            "screening_answers": proposal.get("screening_answers") if (proposal and isinstance(proposal.get("screening_answers"), list)) else [],
            "loom_outline": proposal.get("loom_outline") if (proposal and isinstance(proposal.get("loom_outline"), list)) else [],
            "linked_rfp_id": linked_rfp_id,
            "rfp_id": linked_rfp_id,
            "ghl_sync": ghl_sync,
            "ghl_opportunity_id": ghl_sync.get("opportunity_id") if ghl_sync else None,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _persist_gig(self, owner_scope: str, gig: dict[str, Any], *, is_new: bool) -> dict[str, Any]:
        now = utc_now_iso()
        if is_new:
            gig["created_at"] = now
        gig["updated_at"] = now

        payload = {
            key: gig.get(key)
            for key in (
                "description",
                "budget_type",
                "contract_type",
                "hourly_min_usd",
                "hourly_max_usd",
                "fixed_budget_usd",
                "estimated_hours",
                "effective_hourly_usd",
                "hours_per_week",
                "hours_per_week_num",
                "duration",
                "has_retainer_signal",
                "client_spend_usd",
                "client_rating",
                "payment_verified",
                "connects_required",
                "skills",
                "screening_questions",
                "specialized_track",
                "url",
                "client_name",
                "client_company",
                "client_email",
                "rejection_reason",
                "score_breakdown",
                "recommended_bid_hourly_usd",
                "proposed_rate_usd",
                "proposed_mrr_usd",
                "recommendation",
                "notes",
                "proposal",
                "linked_rfp_id",
                "ghl_sync",
            )
        }
        payload_json = json.dumps(payload, separators=(",", ":"))

        with self._store.connect() as conn:
            if is_new:
                conn.execute(
                    """
                    INSERT INTO upwork_gigs (
                        id, owner_scope, external_id, title, stage,
                        mrr_score, below_rate_floor, estimated_monthly_mrr_usd,
                        connects_spent, payload_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gig["id"],
                        owner_scope,
                        gig["external_id"],
                        gig["title"],
                        gig["stage"],
                        int(gig["mrr_score"]),
                        1 if gig["below_rate_floor"] else 0,
                        float(gig["estimated_monthly_mrr_usd"]),
                        int(gig["connects_spent"]),
                        payload_json,
                        gig["created_at"],
                        gig["updated_at"],
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE upwork_gigs
                    SET external_id = ?, title = ?, stage = ?, mrr_score = ?,
                        below_rate_floor = ?, estimated_monthly_mrr_usd = ?,
                        connects_spent = ?, payload_json = ?, updated_at = ?
                    WHERE id = ? AND owner_scope = ?
                    """,
                    (
                        gig["external_id"],
                        gig["title"],
                        gig["stage"],
                        int(gig["mrr_score"]),
                        1 if gig["below_rate_floor"] else 0,
                        float(gig["estimated_monthly_mrr_usd"]),
                        int(gig["connects_spent"]),
                        payload_json,
                        gig["updated_at"],
                        gig["id"],
                        owner_scope,
                    ),
                )
                if cur.rowcount == 0:
                    raise ToolsError("gig_not_found", f"Upwork gig {gig['id']} not found.", status_code=404)
        return self.get_gig(owner_scope, gig["id"])

    def list_gigs(
        self,
        owner_scope: str,
        stage: str | None = None,
        qualified_only: bool = False,
    ) -> dict[str, Any]:
        clauses = ["owner_scope = ?"]
        params: list[Any] = [owner_scope]
        if stage:
            cleaned_stage = str(stage).strip().lower()
            if cleaned_stage == "apply_now":
                pass  # handled post-hydration on recommendation
            elif cleaned_stage in VALID_GIG_STAGES:
                clauses.append("stage = ?")
                params.append(cleaned_stage)
            else:
                raise ToolsError("invalid_stage", f"Unknown Upwork gig stage: {stage}", status_code=400)
        if qualified_only:
            clauses.append("below_rate_floor = 0")

        sql = f"""
            SELECT * FROM upwork_gigs
            WHERE {' AND '.join(clauses)}
            ORDER BY below_rate_floor ASC, mrr_score DESC, updated_at DESC
        """
        with self._store.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        gigs = [self._hydrate_gig(row) for row in rows]
        if stage and str(stage).strip().lower() == "apply_now":
            gigs = [g for g in gigs if g["recommendation"] == "apply_now" and not g["below_rate_floor"]]

        profile = self.get_profile(owner_scope)
        return {
            "gigs": gigs,
            "total": len(gigs),
            "min_hourly_rate_usd": profile["min_hourly_rate_usd"],
            "hard_floor_hourly_usd": MIN_HOURLY_RATE_USD,
            "metrics": self.get_metrics(owner_scope),
        }

    def get_gig(self, owner_scope: str, gig_id: str) -> dict[str, Any]:
        with self._store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM upwork_gigs WHERE id = ? AND owner_scope = ?",
                (gig_id, owner_scope),
            ).fetchone()
        if row is None:
            raise ToolsError("gig_not_found", f"Upwork gig {gig_id} not found.", status_code=404)
        return self._hydrate_gig(row)

    def import_gigs(
        self,
        owner_scope: str,
        gigs: list[dict[str, Any]] | None = None,
        raw_text: str | None = None,
        csv_text: str | None = None,
    ) -> dict[str, Any]:
        profile = self.get_profile(owner_scope)
        candidates: list[dict[str, Any]] = []

        if isinstance(gigs, list):
            for item in gigs:
                if isinstance(item, dict):
                    candidates.append(item)

        if raw_text is not None:
            raw_text_str = str(raw_text)
            if len(raw_text_str) > MAX_IMPORT_TEXT_CHARS:
                raise ToolsError(
                    "input_too_large",
                    f"raw_text exceeds maximum length of {MAX_IMPORT_TEXT_CHARS} characters.",
                    status_code=422,
                )
            if raw_text_str.strip():
                blocks = [b.strip() for b in _RAW_GIG_SPLIT_RE.split(raw_text_str.strip()) if b.strip()]
                for block in blocks:
                    candidates.append(_parse_raw_gig_block(block))

        if csv_text is not None:
            csv_text_str = str(csv_text)
            if len(csv_text_str) > MAX_IMPORT_TEXT_CHARS:
                raise ToolsError(
                    "input_too_large",
                    f"csv_text exceeds maximum length of {MAX_IMPORT_TEXT_CHARS} characters.",
                    status_code=422,
                )
            if csv_text_str.strip():
                reader = csv.DictReader(io.StringIO(csv_text_str.strip()))
                for row in reader:
                    if not isinstance(row, dict):
                        continue
                    cleaned = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
                    if cleaned.get("title"):
                        candidates.append(cleaned)

        if not candidates:
            raise ToolsError(
                "empty_import",
                "Provide at least one structured gig, raw job listing text, or CSV row to import.",
                status_code=400,
            )

        with self._store.connect() as conn:
            existing_rows = conn.execute(
                "SELECT external_id FROM upwork_gigs WHERE owner_scope = ?",
                (owner_scope,),
            ).fetchall()
        existing_ext_ids = {str(r["external_id"]) for r in existing_rows if r["external_id"]}

        imported: list[dict[str, Any]] = []
        skipped_duplicates = 0
        qualified_count = 0
        below_floor_count = 0

        for candidate in candidates:
            evaluated = _evaluate_gig(candidate, profile)
            if evaluated["external_id"] in existing_ext_ids:
                skipped_duplicates += 1
                continue
            existing_ext_ids.add(evaluated["external_id"])
            evaluated["id"] = f"gig_{uuid.uuid4().hex[:12]}"
            evaluated["notes"] = _clean_prose(str(candidate.get("notes") or "").strip())
            evaluated["proposal"] = None
            evaluated["linked_rfp_id"] = None
            evaluated["ghl_sync"] = None
            evaluated["proposed_mrr_usd"] = evaluated["estimated_monthly_mrr_usd"] if not evaluated["below_rate_floor"] else None
            stored = self._persist_gig(owner_scope, evaluated, is_new=True)
            imported.append(stored)
            if stored["below_rate_floor"]:
                below_floor_count += 1
            else:
                qualified_count += 1

        self._store.audit(
            owner_scope,
            "upwork",
            "import_gigs",
            {
                "imported": len(imported),
                "qualified": qualified_count,
                "below_floor_filtered": below_floor_count,
                "skipped_duplicates": skipped_duplicates,
            },
        )
        return {
            "imported": len(imported),
            "qualified": qualified_count,
            "skipped_below_floor": below_floor_count,
            "below_floor_filtered": below_floor_count,
            "skipped_duplicates": skipped_duplicates,
            "gigs": imported,
            "metrics": self.get_metrics(owner_scope),
        }

    def generate_proposal(
        self,
        owner_scope: str,
        gig_id: str,
        retainer_hook: bool = True,
        tone: str = "direct",
        custom_angle: str = "",
    ) -> dict[str, Any]:
        gig = self.get_gig(owner_scope, gig_id)
        if gig["below_rate_floor"]:
            raise ToolsError(
                "rate_below_floor",
                "Cannot generate a proposal for a gig below the $50/hr minimum rate floor.",
                status_code=422,
            )

        profile = self.get_profile(owner_scope)
        floor = max(MIN_HOURLY_RATE_USD, float(profile["min_hourly_rate_usd"]))
        bid_rate = max(
            floor,
            float(gig.get("proposed_rate_usd") or gig.get("recommended_bid_hourly_usd") or profile["target_hourly_rate_usd"]),
        )
        bid_rate = _enforce_rate_floor(bid_rate, "Proposal bid hourly rate", profile_floor=floor)

        norm_tone = str(tone or "direct").strip().lower()
        if norm_tone not in VALID_TONES:
            norm_tone = "direct"

        track_map = {
            str(sp.get("slug") or sp.get("id")): sp
            for sp in profile.get("specialized_profiles", [])
            if isinstance(sp, dict)
        }
        track = track_map.get(gig["specialized_track"]) or (profile["specialized_profiles"][0] if profile.get("specialized_profiles") else {})
        track_title = str(track.get("title") or "AI Agents and Automation")

        retainer_monthly = round(
            max(
                float(profile.get("retainer_floor_monthly_usd") or 2500.0),
                float(gig.get("estimated_monthly_mrr_usd") or 2500.0),
            ),
            2,
        )
        skill_list = ", ".join(gig["skills"][:5]) if gig["skills"] else "AI automation, CRM workflows, and API integration"
        angle = _clean_prose(str(custom_angle or "").strip())

        if norm_tone == "executive":
            opener = (
                f"We reviewed your brief for \"{gig['title']}\". Momentum AI specializes in {track_title}, "
                f"and this maps directly to systems we ship in production across {skill_list}."
            )
        elif norm_tone == "technical":
            opener = (
                f"For \"{gig['title']}\", we would architect a modular, testable implementation using {skill_list} "
                f"with encrypted secret handling, strict API validation, and clear error recovery from day one."
            )
        elif norm_tone == "consultative":
            opener = (
                f"Your post for \"{gig['title']}\" caught our attention because most teams hit the exact same bottleneck "
                f"when scaling {skill_list}. Here is how we would structure this cleanly from day one."
            )
        else:
            opener = (
                f"We can ship \"{gig['title']}\" cleanly without bloated discovery. "
                f"Momentum AI builds production {track_title} systems using {skill_list}."
            )

        phase1_line = (
            f"Phase 1 (Quick Win, Weeks 1-2 at ${bid_rate:,.0f}/hr): Lock the core architecture, ship the first working "
            "integration or automation into your live environment, and verify end-to-end reliability with clear test checks."
        )
        if retainer_hook:
            phase2_line = (
                f"Phase 2 (Ongoing Optimization Retainer, starting around ${retainer_monthly:,.0f}/mo): Once Phase 1 is "
                "live and proving ROI, we keep expanding workflows, monitoring uptime, and shipping monthly improvements "
                "on a predictable recurring cadence."
            )
        else:
            phase2_line = (
                "Handoff: Complete documentation, clean architecture notes, and a recorded walkthrough so your team "
                "owns every asset cleanly."
            )

        paragraphs = [opener, phase1_line, phase2_line]
        if angle:
            paragraphs.append(f"Specific angle for your setup: {angle}")
        paragraphs.append(
            "Next step: If helpful, we can record a 60-second Loom walking through the exact Phase 1 build plan, "
            "or hop on a quick 15-minute scope call this week.\n\nMomentum AI Team"
        )
        cover_letter = _clean_prose("\n\n".join(paragraphs))

        custom_qs = gig.get("screening_questions") if isinstance(gig.get("screening_questions"), list) else []
        if custom_qs:
            screening_answers = [
                {
                    "question": _clean_prose(str(q)),
                    "answer": _clean_prose(
                        f"Momentum AI handles this directly using {skill_list}. We verify the integration in a focused "
                        f"Phase 1 sprint (${bid_rate:,.0f}/hr) with full documentation and optional monthly retainer support."
                    ),
                }
                for q in custom_qs
            ]
        else:
            screening_answers = [
                {
                    "question": "What relevant experience do you have with this stack?",
                    "answer": _clean_prose(
                        f"Momentum AI runs production builds across {skill_list}. Every deployment includes encrypted credential "
                        "handling, clean error boundaries, and automated verification before cutover."
                    ),
                },
                {
                    "question": "How do you structure timeline and pricing?",
                    "answer": _clean_prose(
                        f"We start with a focused Phase 1 sprint at ${bid_rate:,.0f}/hr to deliver a working milestone in 1 to 2 weeks, "
                        f"followed by an optional monthly optimization retainer (from ${profile['retainer_floor_monthly_usd']:,.0f}/mo) once value is proven."
                    ),
                },
                {
                    "question": "How quickly can you start?",
                    "answer": (
                        "We can start discovery within 48 hours of kickoff, map existing accounts and APIs in Day 1-2, "
                        "and deliver the first testable workflow inside the first week."
                    ),
                },
            ]

        loom_outline = [
            f"0:00-0:15: Call out '{gig['title']}' and name the core operational bottleneck to fix first.",
            f"0:15-0:30: Sketch the 2-week Phase 1 architecture across {skill_list} and show how data flows safely.",
            f"0:30-0:45: Explain how Phase 1 transitions into a predictable ${retainer_monthly:,.0f}/mo optimization cadence.",
            "0:45-1:00: Offer a clear next step: 15-minute technical scoping call with zero fluff.",
        ]
        cleaned_loom = [_clean_prose(step) for step in loom_outline]

        proposal = {
            "cover_letter": cover_letter,
            "screening_answers": screening_answers,
            "loom_outline": cleaned_loom,
            "bid_hourly_usd": bid_rate,
            "retainer_pitch_monthly_usd": retainer_monthly,
            "retainer_hook": bool(retainer_hook),
            "tone": norm_tone,
            "generated_at": utc_now_iso(),
        }

        gig["proposal"] = proposal
        gig["proposed_rate_usd"] = bid_rate
        gig["proposed_mrr_usd"] = retainer_monthly
        if gig["stage"] in ("discovered", "shortlisted"):
            gig["stage"] = "proposal_drafted"

        updated = self._persist_gig(owner_scope, gig, is_new=False)
        self._store.audit(
            owner_scope,
            "upwork",
            "generate_proposal",
            {
                "gig_id": gig_id,
                "bid_hourly_usd": bid_rate,
                "retainer_hook": bool(retainer_hook),
            },
        )
        return {
            "gig_id": gig_id,
            "proposal_text": cover_letter,
            "recommended_bid_hourly_usd": bid_rate,
            "estimated_monthly_mrr_usd": retainer_monthly,
            "screening_answers": screening_answers,
            "loom_outline": cleaned_loom,
            "proposal": proposal,
            "gig": updated,
        }

    def update_gig(self, owner_scope: str, gig_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Gig update payload must be a JSON object.", status_code=400)

        gig = self.get_gig(owner_scope, gig_id)
        profile = self.get_profile(owner_scope)
        floor = max(MIN_HOURLY_RATE_USD, float(profile["min_hourly_rate_usd"]))

        if "proposed_rate_usd" in payload and payload["proposed_rate_usd"] is not None:
            parsed_rate = _parse_finite_float(payload["proposed_rate_usd"], "proposed_rate_usd", allow_none=False)
            assert parsed_rate is not None
            gig["proposed_rate_usd"] = _enforce_rate_floor(parsed_rate, "Proposed hourly rate", profile_floor=floor)

        if "proposed_mrr_usd" in payload and payload["proposed_mrr_usd"] is not None:
            parsed_mrr = _parse_finite_float(payload["proposed_mrr_usd"], "proposed_mrr_usd", allow_none=False)
            assert parsed_mrr is not None
            if parsed_mrr < 0:
                raise ToolsError("invalid_number", "proposed_mrr_usd must be >= 0.", status_code=422)
            gig["proposed_mrr_usd"] = parsed_mrr

        if "connects_spent" in payload and payload["connects_spent"] is not None:
            try:
                cs = int(payload["connects_spent"])
            except (TypeError, ValueError) as exc:
                raise ToolsError("invalid_number", "connects_spent must be a non-negative integer.", status_code=400) from exc
            if cs < 0:
                raise ToolsError("invalid_number", "connects_spent must be >= 0.", status_code=400)
            gig["connects_spent"] = cs

        if "stage" in payload and payload["stage"] is not None:
            new_stage = str(payload["stage"]).strip().lower()
            if new_stage not in VALID_GIG_STAGES:
                raise ToolsError("invalid_stage", f"Unsupported gig stage: {new_stage}", status_code=400)
            if gig["below_rate_floor"] and new_stage in ACTIVE_GIG_STAGES:
                raise ToolsError(
                    "rate_below_floor",
                    "Cannot advance a gig below the $50/hr minimum rate floor into an active pipeline stage.",
                    status_code=422,
                )
            gig["stage"] = new_stage

        for field, max_len in (
            ("notes", 2000),
            ("client_name", 140),
            ("client_company", 160),
            ("client_email", 180),
            ("url", 500),
        ):
            if field in payload and payload[field] is not None:
                gig[field] = _clean_prose(str(payload[field]).strip()[:max_len])

        if "proposal" in payload and isinstance(payload["proposal"], dict):
            if gig["below_rate_floor"]:
                raise ToolsError(
                    "rate_below_floor",
                    "Cannot attach a proposal to a gig below the $50/hr minimum rate floor.",
                    status_code=422,
                )
            prop = dict(gig.get("proposal") or {})
            for k, v in payload["proposal"].items():
                if k == "bid_hourly_usd" and v is not None:
                    parsed_bid = _parse_finite_float(v, "bid_hourly_usd", allow_none=False)
                    assert parsed_bid is not None
                    prop[k] = _enforce_rate_floor(parsed_bid, "Proposal bid hourly rate", profile_floor=floor)
                elif isinstance(v, str):
                    prop[k] = _clean_prose(v)
                else:
                    prop[k] = v
            gig["proposal"] = prop

        if any(k in payload for k in ("proposal_text", "screening_answers", "loom_outline")):
            if gig["below_rate_floor"]:
                raise ToolsError(
                    "rate_below_floor",
                    "Cannot edit proposal fields on a gig below the $50/hr minimum rate floor.",
                    status_code=422,
                )
            prop = dict(gig.get("proposal") or {})
            if "proposal_text" in payload and payload["proposal_text"] is not None:
                prop["cover_letter"] = _clean_prose(str(payload["proposal_text"]))
            if "screening_answers" in payload and isinstance(payload["screening_answers"], list):
                prop["screening_answers"] = payload["screening_answers"]
            if "loom_outline" in payload and isinstance(payload["loom_outline"], list):
                prop["loom_outline"] = [_clean_prose(str(s)) for s in payload["loom_outline"]]
            gig["proposal"] = prop

        updated = self._persist_gig(owner_scope, gig, is_new=False)
        self._store.audit(owner_scope, "upwork", "update_gig", {"gig_id": gig_id, "stage": updated["stage"]})
        return updated

    def delete_gig(self, owner_scope: str, gig_id: str) -> dict[str, Any]:
        with self._store.connect() as conn:
            cur = conn.execute(
                "DELETE FROM upwork_gigs WHERE id = ? AND owner_scope = ?",
                (gig_id, owner_scope),
            )
            if cur.rowcount == 0:
                raise ToolsError("gig_not_found", f"Upwork gig {gig_id} not found.", status_code=404)
        self._store.audit(owner_scope, "upwork", "delete_gig", {"gig_id": gig_id})
        return {"deleted": True, "id": gig_id, "gig_id": gig_id}

    def promote_to_rfp(
        self,
        owner_scope: str,
        gig_id: str,
        rfp_engine: RfpEngine,
    ) -> dict[str, Any]:
        gig = self.get_gig(owner_scope, gig_id)
        if gig["below_rate_floor"]:
            raise ToolsError(
                "rate_below_floor",
                "Cannot promote a gig below the $50/hr minimum rate floor into an RFP.",
                status_code=422,
            )

        profile = self.get_profile(owner_scope)
        bid_rate = max(
            MIN_HOURLY_RATE_USD,
            float(profile["min_hourly_rate_usd"]),
            float(gig.get("proposed_rate_usd") or gig.get("recommended_bid_hourly_usd") or profile["target_hourly_rate_usd"]),
        )
        phase1_price = (
            float(gig["fixed_budget_usd"])
            if (gig["budget_type"] == "fixed" and gig.get("fixed_budget_usd"))
            else round(bid_rate * 25.0, 2)
        )
        monthly_mrr = round(
            max(float(profile["retainer_floor_monthly_usd"]), float(gig.get("estimated_monthly_mrr_usd") or 2500.0)),
            2,
        )

        budget_hint = (
            f"${gig['fixed_budget_usd']:,.0f} fixed + ${monthly_mrr:,.0f}/mo retainer"
            if gig["budget_type"] == "fixed" and gig.get("fixed_budget_usd")
            else f"${bid_rate:,.0f}/hr (est. ${monthly_mrr:,.0f}/mo retainer)"
        )
        raw_rfp_lines = [
            f"Opportunity Title: {gig['title']}",
            f"Budget Signal: {budget_hint}",
            f"Duration: {gig['duration'] or 'Ongoing'}",
            f"Skills: {', '.join(gig['skills'])}",
            "",
            "Client Brief:",
            gig["description"] or f"Deliver {gig['title']} with Phase 1 launch and Phase 2 ongoing retainer support.",
            "",
            "Mandatory Requirements:",
            f"- Deliver core {gig['title']} scope at ${bid_rate:,.0f}/hr minimum agency standard.",
            "- Include clean documentation, security controls, and acceptance verification.",
            "- Structure Phase 2 monthly retainer optimization plan.",
        ]

        rfp = rfp_engine.create_rfp(
            owner_scope,
            {
                "title": gig["title"],
                "client_name": gig.get("client_name") or "Upwork Client",
                "client_company": gig.get("client_company") or "Upwork Prospect",
                "client_email": gig.get("client_email") or "",
                "budget_hint": budget_hint,
                "raw_rfp_text": "\n".join(raw_rfp_lines),
                "source": "upwork",
                "source_ref_id": gig_id,
                "pricing_items": [
                    {
                        "name": f"Phase 1: {gig['title']} Implementation",
                        "description": f"Initial build and verification sprint anchored at ${bid_rate:,.0f}/hr.",
                        "type": "one_time",
                        "quantity": 1,
                        "unit_price_usd": phase1_price,
                    },
                    {
                        "name": "Phase 2: Monthly AI and RevOps Optimization Retainer",
                        "description": "Ongoing workflow expansion, monitoring, and performance reporting.",
                        "type": "monthly_mrr",
                        "quantity": 1,
                        "unit_price_usd": monthly_mrr,
                    },
                ],
            },
        )

        gig["linked_rfp_id"] = rfp["id"]
        if gig["stage"] == "discovered":
            gig["stage"] = "shortlisted"
        updated = self._persist_gig(owner_scope, gig, is_new=False)
        self._store.audit(owner_scope, "upwork", "promote_to_rfp", {"gig_id": gig_id, "rfp_id": rfp["id"]})
        return {
            "gig_id": gig_id,
            "rfp_id": rfp["id"],
            "rfp": rfp,
            "gig": updated,
        }

    async def push_gig_to_ghl(
        self,
        owner_scope: str,
        gig_id: str,
        ghl: GhlEngine,
        pipeline_id: str | None = None,
        stage_id: str | None = None,
    ) -> dict[str, Any]:
        gig = self.get_gig(owner_scope, gig_id)
        if gig["below_rate_floor"]:
            raise ToolsError(
                "rate_below_floor",
                "Cannot push a gig below the $50/hr minimum rate floor to GoHighLevel.",
                status_code=422,
            )

        contact_name = gig.get("client_name") or gig.get("client_company") or f"Upwork Lead: {gig['title'][:60]}"
        contact_payload: dict[str, Any] = {
            "name": contact_name,
            "email": gig.get("client_email") or "",
            "company_name": gig.get("client_company") or "Upwork Client",
            "website": gig.get("url") or "",
            "source": "MomoBot Upwork MRR",
            "tags": ["upwork", "momentum-ai", gig["specialized_track"], f"upwork-{gig['stage']}"],
        }
        upsert_res = await ghl.upsert_contact(owner_scope, contact_payload)
        contact_id = upsert_res["contact_id"]

        six_month_mrr = round(float(gig["estimated_monthly_mrr_usd"]) * 6.0, 2)
        fixed_val = float(gig.get("fixed_budget_usd") or 0.0)
        monetary_value = max(six_month_mrr, fixed_val)

        opp_payload: dict[str, Any] = {
            "contact_id": contact_id,
            "name": f"Upwork MRR: {gig['title']}",
            "monetary_value": monetary_value,
            "status": "won" if gig["stage"] == "won_mrr" else "open",
            "source": "MomoBot Upwork MRR",
        }
        if pipeline_id:
            opp_payload["pipeline_id"] = pipeline_id
        if stage_id:
            opp_payload["stage_id"] = stage_id

        opp_res = await ghl.create_opportunity(owner_scope, opp_payload)
        gig["ghl_sync"] = {
            "contact_id": contact_id,
            "opportunity_id": opp_res["opportunity_id"],
            "synced_at": utc_now_iso(),
        }
        updated = self._persist_gig(owner_scope, gig, is_new=False)
        self._store.audit(
            owner_scope,
            "upwork",
            "push_gig_to_ghl",
            {
                "gig_id": gig_id,
                "contact_id": contact_id,
                "opportunity_id": opp_res["opportunity_id"],
            },
        )
        return {
            "ok": True,
            "gig_id": gig_id,
            "contact_id": contact_id,
            "opportunity_id": opp_res["opportunity_id"],
            "contact": upsert_res["contact"],
            "opportunity": opp_res["opportunity"],
            "gig": updated,
            "detail": f"Pushed Upwork gig '{gig['title']}' to GoHighLevel opportunity {opp_res['opportunity_id']}.",
        }

    def get_metrics(self, owner_scope: str) -> dict[str, Any]:
        with self._store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM upwork_gigs WHERE owner_scope = ?",
                (owner_scope,),
            ).fetchall()
        gigs = [self._hydrate_gig(row) for row in rows]
        profile = self.get_profile(owner_scope)

        qualified = [g for g in gigs if not g["below_rate_floor"]]
        below_floor = [g for g in gigs if g["below_rate_floor"]]
        active_qualified = [g for g in qualified if g["stage"] not in ("archived", "skipped", "lost")]
        won = [g for g in qualified if g["stage"] == "won_mrr"]

        return {
            "min_hourly_rate_usd": profile["min_hourly_rate_usd"],
            "hard_floor_hourly_usd": MIN_HOURLY_RATE_USD,
            "total_gigs": len(gigs),
            "qualified_gigs": len(qualified),
            "skipped_below_floor": len(below_floor),
            "below_floor_filtered": len(below_floor),
            "apply_now_count": sum(1 for g in qualified if g["recommendation"] == "apply_now"),
            "applied_count": sum(1 for g in qualified if g["stage"] == "applied"),
            "interviewing_count": sum(1 for g in qualified if g["stage"] == "interviewing"),
            "won_mrr_count": len(won),
            "projected_monthly_mrr_usd": round(sum(float(g["estimated_monthly_mrr_usd"]) for g in active_qualified), 2),
            "won_monthly_mrr_usd": round(sum(float(g["estimated_monthly_mrr_usd"]) for g in won), 2),
            "connects_spent": sum(int(g["connects_spent"]) for g in gigs),
        }
