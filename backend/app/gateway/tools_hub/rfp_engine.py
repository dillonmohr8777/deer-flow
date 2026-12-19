"""RFP & Proposal Builder engine with deterministic Go/No-Go scoring, compliance matrix, pricing/MRR, and print-ready exports."""

from __future__ import annotations

import html
import json
import math
import re
import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, utc_now_iso

if TYPE_CHECKING:
    from app.gateway.tools_hub.ghl_engine import GhlEngine

BRAND_LOGO_HORIZONTAL_SVG = "/tools/brand/momentum-ai-logo-horizontal.svg"
MAX_RAW_RFP_TEXT_CHARS = 100_000
MAX_ANALYSIS_LINE_CHARS = 2_000

VALID_RFP_STATUSES = {
    "draft",
    "intake",
    "analyzing",
    "drafting",
    "in_review",
    "review",
    "submitted",
    "won",
    "lost",
    "no_bid",
}

VALID_SECTION_KEYS = (
    "executive_summary",
    "understanding_and_scope",
    "technical_architecture",
    "delivery_timeline",
    "proof_and_case_studies",
    "terms_and_risk_mitigation",
)

SECTION_LABELS: dict[str, str] = {
    "executive_summary": "Executive Summary",
    "understanding_and_scope": "Understanding and Scope",
    "technical_architecture": "Technical Architecture",
    "delivery_timeline": "Delivery Timeline",
    "proof_and_case_studies": "Proof and Case Studies",
    "terms_and_risk_mitigation": "Terms and Risk Mitigation",
}

VALID_COMPLIANCE_STATUSES = {"compliant", "partial", "gap", "tbd"}
VALID_PRIORITIES = {"mandatory", "preferred", "informational"}

_SCOPE_KEYWORDS: tuple[tuple[str, int], ...] = (
    ("ai agent", 4),
    ("artificial intelligence", 3),
    ("automation", 3),
    ("workflow", 3),
    ("gohighlevel", 4),
    ("ghl", 4),
    ("crm", 3),
    ("linkedin", 3),
    ("outbound", 3),
    ("lead generation", 3),
    ("revops", 3),
    ("pipeline", 2),
    ("api", 2),
    ("integration", 2),
    ("webhook", 2),
    ("dashboard", 2),
    ("analytics", 2),
    ("reporting", 2),
    ("seo", 3),
    ("website", 2),
    ("web app", 2),
    ("next.js", 2),
    ("python", 2),
    ("fastapi", 2),
    ("chatbot", 2),
    ("voice agent", 3),
    ("hubspot", 2),
    ("salesforce", 2),
    ("marketing", 2),
)

_MRR_KEYWORDS: tuple[tuple[str, int], ...] = (
    ("monthly retainer", 6),
    ("retainer", 5),
    ("monthly", 4),
    ("ongoing", 4),
    ("managed service", 5),
    ("managed", 3),
    ("optimization", 3),
    ("sla", 3),
    ("support", 2),
    ("maintenance", 3),
    ("phase 2", 4),
    ("multi-location", 4),
    ("franchise", 4),
    ("continuous", 3),
    ("per month", 4),
    ("/mo", 4),
    ("annual", 2),
)

_MANDATORY_RE = re.compile(
    r"\b(must|shall|mandatory|required|require|compliance|sla|encrypted|audit|security|deliverable|deadline)\b",
    re.IGNORECASE,
)
_PREFERRED_RE = re.compile(
    r"\b(should|preferred|desired|nice to have|bonus|ideally|optional)\b",
    re.IGNORECASE,
)
_EVAL_WEIGHT_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9&/,_ -]{0,59}[A-Za-z0-9])[ \t(:\-]{1,4}(\d{1,2})\s?%",
)
_LINE_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•]{1,6}|\d{1,6}[.)]|REQ[-_ ]?\d{1,6}[:.\s-]{0,4})\s{0,6}", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_US_DATE_RE = re.compile(
    r"\b((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s{1,3}\d{1,2},?\s{1,3}20\d{2})\b",
    re.IGNORECASE,
)
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/20\d{2})\b")
_MONEY_RE = re.compile(
    r"\$\s{0,3}([0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{1,9}(?:\.[0-9]{1,2})?)\s{0,2}([kKmM])?(?:\s{0,2}(?:/\s{0,2}mo(?:nth)?|per\s{1,2}month|monthly))?",
    re.IGNORECASE,
)


def _validate_raw_rfp_text_size(raw_text: str) -> str:
    if len(raw_text) > MAX_RAW_RFP_TEXT_CHARS:
        raise ToolsError(
            "input_too_large",
            f"raw_rfp_text exceeds maximum length of {MAX_RAW_RFP_TEXT_CHARS} characters.",
            status_code=422,
        )
    return raw_text


def _strip_banned_punctuation(text: str) -> str:
    """Keep generated copy crisp and free of em dashes."""
    return text.replace("\u2014", " - ").replace("\u2013", "-")


def _coerce_finite_float(value: Any, field_name: str, default: float = 0.0, *, min_value: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ToolsError("invalid_number", f"Invalid numeric value for {field_name}.", status_code=400) from exc
    if not math.isfinite(parsed) or parsed < min_value:
        raise ToolsError("invalid_number", f"{field_name} must be a finite number >= {min_value}.", status_code=400)
    return round(parsed, 2)


def _categorize_requirement(text: str) -> str:
    lower = text.lower()
    if any(k in lower for k in ("security", "encrypt", "auth", "soc", "hipaa", "rbac", "audit", "privacy", "gdpr")):
        return "security"
    if any(k in lower for k in ("crm", "gohighlevel", "ghl", "hubspot", "salesforce", "pipeline", "opportunity")):
        return "crm_revops"
    if any(k in lower for k in ("ai", "agent", "llm", "automation", "workflow", "voice", "bot")):
        return "ai_automation"
    if any(k in lower for k in ("api", "webhook", "integrat", "sync", "oauth")):
        return "integration"
    if any(k in lower for k in ("web", "seo", "landing", "cms", "site", "performance")):
        return "web_seo"
    if any(k in lower for k in ("report", "dashboard", "metric", "analytics", "kpi")):
        return "reporting"
    if any(k in lower for k in ("support", "sla", "training", "retainer", "maintenance")):
        return "support"
    return "general"


def _extract_requirements(raw_text: str) -> list[dict[str, Any]]:
    lines = [line.strip()[:MAX_ANALYSIS_LINE_CHARS] for line in raw_text.splitlines()]
    candidates: list[str] = []
    for line in lines:
        if not line:
            continue
        cleaned = _LINE_BULLET_PREFIX_RE.sub("", line).strip()
        if len(cleaned) < 12:
            continue
        if cleaned.startswith("#") or cleaned.endswith(":"):
            continue
        is_bullet = cleaned != line
        if is_bullet or _MANDATORY_RE.search(cleaned) or _PREFERRED_RE.search(cleaned):
            candidates.append(cleaned)

    if not candidates and raw_text.strip():
        sentences = re.split(r"(?<=[.!?])\s+", raw_text[:20_000].strip())
        for sent in sentences:
            s = sent.strip()[:MAX_ANALYSIS_LINE_CHARS]
            if len(s) >= 16:
                candidates.append(s)

    seen: set[str] = set()
    requirements: list[dict[str, Any]] = []
    for text in candidates:
        norm = re.sub(r"\s+", " ", text.lower())
        if norm in seen:
            continue
        seen.add(norm)
        if _MANDATORY_RE.search(text):
            priority = "mandatory"
        elif _PREFERRED_RE.search(text):
            priority = "preferred"
        else:
            priority = "informational"
        requirements.append(
            {
                "req_id": f"REQ-{len(requirements) + 1:03d}",
                "text": _strip_banned_punctuation(text[:400]),
                "priority": priority,
                "category": _categorize_requirement(text),
            }
        )
        if len(requirements) >= 30:
            break
    return requirements


def _extract_evaluation_criteria(raw_text: str) -> list[dict[str, Any]]:
    criteria: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in raw_text.splitlines():
        stripped = line.strip()[:MAX_ANALYSIS_LINE_CHARS]
        if not stripped or "%" not in stripped:
            continue
        cleaned = _LINE_BULLET_PREFIX_RE.sub("", stripped).strip()
        match = _EVAL_WEIGHT_RE.match(cleaned)
        if not match:
            continue
        name = _strip_banned_punctuation(match.group(1).strip(" -:"))
        weight = int(match.group(2))
        if not name or weight <= 0 or weight > 100:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        criteria.append(
            {
                "criterion": name,
                "weight_pct": weight,
                "notes": "Extracted from RFP evaluation rubric.",
            }
        )
    if not criteria:
        criteria = [
            {"criterion": "Technical and Scope Fit", "weight_pct": 35, "notes": "Alignment to mandatory functional requirements."},
            {"criterion": "Delivery Speed and Execution Plan", "weight_pct": 25, "notes": "Clear milestones, testing, and handoff plan."},
            {"criterion": "Commercial Value and MRR ROI", "weight_pct": 25, "notes": "Transparent pricing and measurable ongoing return."},
            {"criterion": "Security, Reliability, and Support", "weight_pct": 15, "notes": "Access control, error handling, and post-launch SLA."},
        ]
    return criteria


def _extract_deliverables(raw_text: str, requirements: list[dict[str, Any]]) -> list[str]:
    deliverables: list[str] = []
    seen: set[str] = set()
    in_deliverables_block = False
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()[:MAX_ANALYSIS_LINE_CHARS]
        if not line:
            in_deliverables_block = False
            continue
        if re.match(r"^(?:#{1,6}\s{0,4})?(?:key\s{1,2})?deliverables\b", line, flags=re.IGNORECASE):
            in_deliverables_block = True
            continue
        if re.match(r"^#{1,6}\s", line):
            in_deliverables_block = False
            continue
        cleaned = _LINE_BULLET_PREFIX_RE.sub("", line).strip()
        if in_deliverables_block and len(cleaned) >= 8:
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                deliverables.append(_strip_banned_punctuation(cleaned[:240]))
        elif re.search(
            r"\b(deliver|build|implement|deploy|integrate|migrate|dashboard|workflow|pipeline|training|documentation)\b",
            cleaned,
            flags=re.IGNORECASE,
        ) and len(cleaned) >= 12:
            key = cleaned.lower()
            if key not in seen and len(deliverables) < 10:
                seen.add(key)
                deliverables.append(_strip_banned_punctuation(cleaned[:240]))

    if not deliverables:
        for req in requirements[:5]:
            deliverables.append(req["text"][:200])
    return deliverables[:12]


def _parse_deadline(raw_text: str, fallback_due_date: str) -> tuple[str | None, int | None]:
    deadline_str = fallback_due_date.strip() if fallback_due_date else ""
    if not deadline_str:
        for pattern in (_ISO_DATE_RE, _US_DATE_RE, _SLASH_DATE_RE):
            match = pattern.search(raw_text)
            if match:
                deadline_str = match.group(1)
                break
    if not deadline_str:
        rel = re.search(r"\bdue\s+in\s+(\d{1,2})\s+days?\b", raw_text, flags=re.IGNORECASE)
        if rel:
            days = int(rel.group(1))
            return f"Due in {days} days", days
        return None, None

    parsed_date: date | None = None
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%m/%d/%Y"):
        try:
            parsed_date = datetime.strptime(deadline_str.replace(",", ", ").replace("  ", " "), fmt).date()
            break
        except ValueError:
            continue
    if parsed_date is not None:
        days_left = (parsed_date - date.today()).days
        return parsed_date.isoformat(), days_left
    return deadline_str, None


def _extract_budget_signals(raw_text: str, budget_hint: str) -> dict[str, Any]:
    combined = f"{budget_hint}\n{raw_text}"
    amounts: list[float] = []
    mrr_amounts: list[float] = []
    mentions: list[str] = []

    for match in _MONEY_RE.finditer(combined):
        raw_num = match.group(1).replace(",", "")
        suffix = (match.group(2) or "").lower()
        try:
            val = float(raw_num)
        except ValueError:
            continue
        if suffix == "k":
            val *= 1000.0
        elif suffix == "m":
            val *= 1_000_000.0
        if val <= 0:
            continue
        snippet = match.group(0).strip()
        if snippet not in mentions:
            mentions.append(snippet)
        full_lower = snippet.lower()
        if "/mo" in full_lower or "month" in full_lower:
            mrr_amounts.append(round(val, 2))
        else:
            amounts.append(round(val, 2))

    return {
        "min_usd": min(amounts) if amounts else None,
        "max_usd": max(amounts) if amounts else None,
        "monthly_mrr_signal_usd": max(mrr_amounts) if mrr_amounts else None,
        "mentions": mentions[:10],
    }


def _compute_analysis(raw_text: str, budget_hint: str, due_date: str) -> dict[str, Any]:
    text = raw_text or ""
    lower = f"{budget_hint}\n{text}".lower()

    requirements = _extract_requirements(text)
    evaluation_criteria = _extract_evaluation_criteria(text)
    deliverables = _extract_deliverables(text, requirements)
    submission_deadline, days_until_deadline = _parse_deadline(text, due_date)
    budget_signals = _extract_budget_signals(text, budget_hint)

    # 1. Scope alignment (0..30)
    scope_hits = sum(weight for kw, weight in _SCOPE_KEYWORDS if kw in lower)
    scope_alignment = min(30, 8 + scope_hits) if text.strip() else 10

    # 2. Budget viability (0..25)
    max_budget = budget_signals["max_usd"]
    mrr_signal = budget_signals["monthly_mrr_signal_usd"]
    if (max_budget is not None and max_budget >= 25_000) or (mrr_signal is not None and mrr_signal >= 3_000):
        budget_viability = 25
    elif (max_budget is not None and max_budget >= 10_000) or (mrr_signal is not None and mrr_signal >= 2_000):
        budget_viability = 21
    elif (max_budget is not None and max_budget >= 5_000) or (mrr_signal is not None and mrr_signal >= 1_500):
        budget_viability = 16
    elif max_budget is not None and max_budget >= 2_500:
        budget_viability = 11
    elif max_budget is not None or mrr_signal is not None:
        budget_viability = 4
    else:
        budget_viability = 14

    # 3. Timeline feasibility (0..20)
    urgent_phrase = any(k in lower for k in ("48 hours", "24 hours", "tomorrow", "urgent asap", "due today"))
    if urgent_phrase or (days_until_deadline is not None and days_until_deadline <= 5):
        timeline_feasibility = 6
    elif days_until_deadline is not None and days_until_deadline <= 12:
        timeline_feasibility = 13
    elif days_until_deadline is not None:
        timeline_feasibility = 19
    elif any(k in lower for k in ("phased", "quarter", "6 weeks", "8 weeks", "12 weeks", "3 months", "6 months")):
        timeline_feasibility = 18
    else:
        timeline_feasibility = 14

    # 4. MRR expansion potential (0..25)
    mrr_hits = sum(weight for kw, weight in _MRR_KEYWORDS if kw in lower)
    if mrr_signal is not None and mrr_signal >= 1_500:
        mrr_hits += 8
    mrr_expansion_potential = min(25, 6 + mrr_hits)

    # 5. Risk flags and penalty (0..25)
    risk_flags: list[dict[str, Any]] = []
    if urgent_phrase or (days_until_deadline is not None and days_until_deadline <= 5):
        risk_flags.append(
            {
                "severity": "high",
                "code": "tight_timeline",
                "message": "Submission or launch window is very tight (5 days or fewer). Confirm scope boundaries early.",
            }
        )
    if max_budget is not None and max_budget < 3_000 and (mrr_signal is None or mrr_signal < 1_500):
        risk_flags.append(
            {
                "severity": "high",
                "code": "low_budget",
                "message": f"Stated budget (${max_budget:,.0f}) is below standard delivery economics. Repackage into a tighter Phase 1 + retainer.",
            }
        )
    if any(k in lower for k in ("unlimited revisions", "unlimited scope", "fixed fee regardless", "all future changes included")):
        risk_flags.append(
            {
                "severity": "high",
                "code": "unbounded_scope",
                "message": "RFP contains unbounded revision or scope language. Add explicit change-order language.",
            }
        )
    if any(k in lower for k in ("unlimited liability", "liquidated damages", "performance bond", "pay-when-paid")):
        risk_flags.append(
            {
                "severity": "high",
                "code": "heavy_commercial_terms",
                "message": "Contractual terms include elevated liability or bond obligations. Review legal caps before bidding.",
            }
        )
    if any(k in lower for k in ("hipaa", "fedramp", "itar", "cjis", "pci-dss", "phi")):
        risk_flags.append(
            {
                "severity": "medium",
                "code": "regulated_compliance",
                "message": "Regulated data or compliance framework mentioned. Confirm hosting, BAA, and zero-retention architecture.",
            }
        )
    if max_budget is None and mrr_signal is None:
        risk_flags.append(
            {
                "severity": "low",
                "code": "budget_unspecified",
                "message": "No explicit budget range found in RFP text. Anchor pricing with tiered options.",
            }
        )
    if submission_deadline is None:
        risk_flags.append(
            {
                "severity": "low",
                "code": "deadline_unspecified",
                "message": "No submission deadline detected. Confirm target decision date with the buyer.",
            }
        )
    if len(text.strip()) < 60:
        risk_flags.append(
            {
                "severity": "low",
                "code": "thin_rfp_context",
                "message": "RFP intake text is short. Capture full requirements or discovery notes before final pricing.",
            }
        )

    severity_penalty = {"high": 8, "medium": 4, "low": 2}
    risk_penalty = min(25, sum(severity_penalty[flag["severity"]] for flag in risk_flags))

    raw_score = scope_alignment + budget_viability + timeline_feasibility + mrr_expansion_potential - risk_penalty
    go_no_go_score = max(0, min(100, int(round(raw_score))))

    if go_no_go_score >= 72:
        recommendation = "go"
    elif go_no_go_score >= 48:
        recommendation = "conditional_go"
    else:
        recommendation = "no_go"

    breakdown = {
        "scope_alignment": scope_alignment,
        "budget_viability": budget_viability,
        "timeline_feasibility": timeline_feasibility,
        "mrr_expansion_potential": mrr_expansion_potential,
        "risk_penalty": risk_penalty,
    }
    eval_criteria_strings = [
        f"{item['criterion']} ({item['weight_pct']}%)" if item.get("weight_pct") else str(item["criterion"])
        for item in evaluation_criteria
    ]
    risk_flag_strings = [
        f"[{flag['severity'].upper()}] {flag['message']}"
        for flag in risk_flags
    ]
    deadlines_list = [submission_deadline] if submission_deadline else []
    mandatory_count = sum(1 for req in requirements if req.get("priority") == "mandatory")

    return {
        "requirements": requirements,
        "mandatory_requirements_count": mandatory_count,
        "evaluation_criteria": eval_criteria_strings,
        "evaluation_criteria_details": evaluation_criteria,
        "deliverables": deliverables,
        "deadlines": deadlines_list,
        "submission_deadline": submission_deadline,
        "days_until_deadline": days_until_deadline,
        "budget_signals": list(budget_signals["mentions"]),
        "budget_range": budget_signals,
        "risk_flags": risk_flag_strings,
        "risk_details": risk_flags,
        "go_no_go_score": go_no_go_score,
        "recommendation": recommendation,
        "breakdown": breakdown,
        "score_breakdown": breakdown,
        "analyzed_at": utc_now_iso(),
    }


def _normalize_pricing_items(raw_items: Any) -> tuple[list[dict[str, Any]], dict[str, float]]:
    items: list[dict[str, Any]] = []
    one_time_total = 0.0
    monthly_mrr_total = 0.0

    if isinstance(raw_items, list):
        for idx, raw in enumerate(raw_items):
            if not isinstance(raw, dict):
                continue
            name = _strip_banned_punctuation(str(raw.get("name") or "").strip())
            if not name:
                continue
            raw_type = str(raw.get("type") or raw.get("billing_type") or "one_time").strip().lower()
            billing_type = "monthly_mrr" if raw_type in ("monthly_mrr", "mrr", "monthly", "retainer") else "one_time"
            qty_raw = raw.get("quantity") if "quantity" in raw else raw.get("qty", 1)
            quantity = _coerce_finite_float(qty_raw, "quantity", default=1.0, min_value=0.0)
            price_raw = raw.get("unit_price_usd") if "unit_price_usd" in raw else raw.get("unit_price", 0.0)
            unit_price = _coerce_finite_float(price_raw, "unit_price_usd", default=0.0, min_value=0.0)
            subtotal = round(quantity * unit_price, 2)
            item_id = str(raw.get("id") or f"item_{idx + 1}_{uuid.uuid4().hex[:6]}")
            items.append(
                {
                    "id": item_id,
                    "name": name[:160],
                    "description": _strip_banned_punctuation(str(raw.get("description") or "").strip()[:300]),
                    "type": billing_type,
                    "billing_type": billing_type,
                    "quantity": quantity,
                    "qty": quantity,
                    "unit_price_usd": unit_price,
                    "subtotal_usd": subtotal,
                }
            )
            if billing_type == "monthly_mrr":
                monthly_mrr_total += subtotal
            else:
                one_time_total += subtotal

    one_time_total = round(one_time_total, 2)
    monthly_mrr_total = round(monthly_mrr_total, 2)
    annual_mrr_value = round(monthly_mrr_total * 12.0, 2)
    total_value_12m = round(one_time_total + annual_mrr_value, 2)
    summary = {
        "one_time_total_usd": one_time_total,
        "monthly_mrr_usd": monthly_mrr_total,
        "annual_mrr_value_usd": annual_mrr_value,
        "twelve_month_value_usd": total_value_12m,
        "total_value_usd": total_value_12m,
        "contract_value_12m_usd": total_value_12m,
    }
    return items, summary


def _default_pricing_items(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    signals = analysis.get("budget_range") or {}
    if not isinstance(signals, dict):
        signals = {}
    max_budget = signals.get("max_usd")
    mrr_signal = signals.get("monthly_mrr_signal_usd")

    if max_budget and max_budget >= 20_000:
        build_price = round(max_budget * 0.45, -2)
    elif max_budget and max_budget >= 5_000:
        build_price = round(max_budget * 0.6, -2)
    else:
        build_price = 6500.0

    mrr_price = float(mrr_signal) if (mrr_signal and mrr_signal >= 1500) else 3500.0
    return [
        {
            "id": "item_phase1_build",
            "name": "Phase 1: Architecture, Core Build, and Launch",
            "description": "Discovery, system implementation, integration testing, and live deployment.",
            "type": "one_time",
            "quantity": 1,
            "unit_price_usd": build_price,
        },
        {
            "id": "item_phase2_mrr",
            "name": "Phase 2: Managed AI and RevOps Retainer",
            "description": "Monthly optimization, monitoring, new workflow sprints, and executive reporting.",
            "type": "monthly_mrr",
            "quantity": 1,
            "unit_price_usd": mrr_price,
        },
    ]


def _default_milestones() -> list[dict[str, Any]]:
    return [
        {
            "id": "ms_1",
            "phase": "Phase 1: Discovery and Technical Blueprint",
            "timeline": "Week 1",
            "duration_weeks": 1,
            "deliverable": "Signed architecture spec, data mapping, access verification, and acceptance checklist.",
            "deliverables": "Signed architecture spec, data mapping, access verification, and acceptance checklist.",
            "owner": "Momentum AI",
            "payment_pct": 40,
        },
        {
            "id": "ms_2",
            "phase": "Phase 2: Core Build and Integration QA",
            "timeline": "Weeks 2-3",
            "duration_weeks": 2,
            "deliverable": "Working staging environment, CRM and API integrations, automated end-to-end tests.",
            "deliverables": "Working staging environment, CRM and API integrations, automated end-to-end tests.",
            "owner": "Momentum AI",
            "payment_pct": 40,
        },
        {
            "id": "ms_3",
            "phase": "Phase 3: Production Launch and Team Handoff",
            "timeline": "Week 4",
            "duration_weeks": 1,
            "deliverable": "Production cutover, runbook, operator training, and transition to monthly optimization.",
            "deliverables": "Production cutover, runbook, operator training, and transition to monthly optimization.",
            "owner": "Momentum AI",
            "payment_pct": 20,
        },
    ]


def _normalize_milestones(raw_milestones: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_milestones, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_milestones):
        if not isinstance(raw, dict):
            continue
        phase = _strip_banned_punctuation(str(raw.get("phase") or raw.get("title") or "").strip())
        if not phase:
            continue
        duration = int(_coerce_finite_float(raw.get("duration_weeks", 1), "duration_weeks", default=1.0, min_value=0.0))
        payment_pct = _coerce_finite_float(raw.get("payment_pct", 0), "payment_pct", default=0.0, min_value=0.0)
        deliv_text = _strip_banned_punctuation(
            str(raw.get("deliverable") if raw.get("deliverable") is not None else raw.get("deliverables") or "").strip()[:400]
        )
        timeline = _strip_banned_punctuation(
            str(raw.get("timeline") or f"{max(1, duration)} week(s)").strip()[:80]
        )
        owner = _strip_banned_punctuation(str(raw.get("owner") or "Momentum AI").strip()[:80])
        out.append(
            {
                "id": str(raw.get("id") or f"ms_{idx + 1}"),
                "phase": phase[:160],
                "timeline": timeline,
                "duration_weeks": max(0, duration),
                "deliverable": deliv_text,
                "deliverables": deliv_text,
                "owner": owner,
                "payment_pct": min(100.0, payment_pct),
            }
        )
    return out


def _normalize_compliance_matrix(raw_matrix: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_matrix, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(raw_matrix):
        if not isinstance(row, dict):
            continue
        req_text = _strip_banned_punctuation(str(row.get("requirement") or row.get("text") or "").strip())
        if not req_text:
            continue
        priority = str(row.get("priority") or "mandatory").strip().lower()
        if priority not in VALID_PRIORITIES:
            priority = "mandatory"
        status = str(row.get("status") or "tbd").strip().lower()
        if status not in VALID_COMPLIANCE_STATUSES:
            status = "tbd"
        out.append(
            {
                "req_id": str(row.get("req_id") or f"REQ-{idx + 1:03d}")[:32],
                "requirement": req_text[:400],
                "priority": priority,
                "status": status,
                "response": _strip_banned_punctuation(str(row.get("response") or "").strip()[:600]),
                "evidence": _strip_banned_punctuation(str(row.get("evidence") or "").strip()[:400]),
            }
        )
    return out


def _merge_compliance_matrix(
    existing: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_id = {row["req_id"]: row for row in existing}
    by_norm = {re.sub(r"\s+", " ", row["requirement"].lower()): row for row in existing}
    merged: list[dict[str, Any]] = []
    for req in requirements:
        norm = re.sub(r"\s+", " ", req["text"].lower())
        prev = by_id.get(req["req_id"]) or by_norm.get(norm)
        if prev:
            merged.append(
                {
                    "req_id": req["req_id"],
                    "requirement": req["text"],
                    "priority": req["priority"],
                    "status": prev["status"],
                    "response": prev["response"],
                    "evidence": prev["evidence"],
                }
            )
        else:
            cat = req.get("category", "general")
            initial_status = "compliant" if cat in ("ai_automation", "crm_revops", "integration", "web_seo", "reporting") else "tbd"
            default_resp = (
                "Included in Momentum AI delivery scope with verified acceptance tests."
                if initial_status == "compliant"
                else "To be confirmed during technical discovery review."
            )
            merged.append(
                {
                    "req_id": req["req_id"],
                    "requirement": req["text"],
                    "priority": req["priority"],
                    "status": initial_status,
                    "response": default_resp,
                    "evidence": "Momentum AI production architecture and delivery runbook.",
                }
            )
    return merged


def _empty_sections() -> dict[str, str]:
    return {key: "" for key in VALID_SECTION_KEYS}


def _draft_momentum_prose(rfp: dict[str, Any], section_key: str, instructions: str = "") -> str:
    client = rfp.get("client_company") or rfp.get("client_name") or "your team"
    title = rfp.get("title") or "this engagement"
    analysis = rfp.get("analysis") or {}
    reqs = analysis.get("requirements") or []
    deliverables = analysis.get("deliverables") or []
    risks = analysis.get("risk_flags") or []
    pricing = rfp.get("pricing_summary") or {}
    one_time = float(pricing.get("one_time_total_usd") or 0.0)
    mrr = float(pricing.get("monthly_mrr_usd") or 0.0)
    milestones = rfp.get("milestones") or []

    top_reqs = [r["text"] for r in reqs[:4]]
    top_deliverables = deliverables[:4]
    extra_note = _strip_banned_punctuation(instructions.strip())

    if section_key == "executive_summary":
        parts = [
            f"Momentum AI is submitting this proposal to deliver {title} for {client}.",
            "Our goal is simple: ship a working, measurable system quickly, verify every integration against real data, and keep improving performance month over month.",
            f"The proposed structure pairs a focused Phase 1 implementation (${one_time:,.0f} one-time) with an optional ongoing optimization retainer (${mrr:,.0f}/month) so your team gets durable results rather than a one-off handoff.",
        ]
        if top_deliverables:
            parts.append("Core outcomes covered in this build: " + "; ".join(top_deliverables[:3]) + ".")
    elif section_key == "understanding_and_scope":
        parts = [
            f"{client} needs a reliable, production-grade implementation for {title} without bloated timelines or brittle glue code.",
        ]
        if top_reqs:
            req_bullets = "\n".join(f"- {item}" for item in top_reqs)
            parts.append("Priority requirements identified from your brief:\n" + req_bullets)
        else:
            parts.append("During Phase 1 kickoff, we lock every functional requirement, data source, and acceptance test before writing production code.")
        parts.append("Everything outside the documented Phase 1 checklist is tracked cleanly as a Phase 2 backlog item so launch dates stay predictable.")
    elif section_key == "technical_architecture":
        parts = [
            "Momentum AI builds modular, auditable systems with strict separation between credentials, business logic, and user-facing surfaces.",
            "- Security and isolation: encrypted credential storage at rest, strict input validation on every API identifier, and server-side access checks.",
            "- Reliability: deterministic state transitions, clear retry boundaries, and automated integration tests before any production cutover.",
            "- Observability: structured activity logs, health checks, and clean reporting metrics your operators can inspect directly.",
        ]
    elif section_key == "delivery_timeline":
        if milestones:
            ms_lines = [
                f"- {ms['phase']} ({ms['duration_weeks']} week(s), {ms['payment_pct']:.0f}% milestone): {ms['deliverables']}"
                for ms in milestones
            ]
            parts = [
                f"We execute {title} in clear, testable phases so {client} sees real progress every week:",
                "\n".join(ms_lines),
                "Each phase closes with a live walkthrough and sign-off before advancing.",
            ]
        else:
            parts = [
                "Week 1: Discovery, data mapping, and signed architecture spec.",
                "Weeks 2-3: Core build, CRM and API integrations, and automated QA.",
                "Week 4: Production launch, operator training, and transition to monthly optimization.",
            ]
    elif section_key == "proof_and_case_studies":
        parts = [
            "Momentum AI (the AI division of Momentum Digital and Momentum 360) builds and runs production AI agents, GoHighLevel CRM automation, outbound revenue workflows, and conversion-focused web systems for operating businesses.",
            "- Multi-Agent Operations: daily workspace agents connected to CRM, reporting, and approval controls with audit trails.",
            "- CRM and Pipeline Sync: GoHighLevel API v2 contact sync, opportunity creation, and workflow triggers with dry-run verification.",
            "- Revenue Engineering: structured qualification, fast testing loops, and clear KPI tracking tied to booked pipeline.",
        ]
    elif section_key == "terms_and_risk_mitigation":
        parts = [
            "Momentum AI operates on transparent commercial terms with zero surprise scope drift:",
            "- Ownership: client owns custom deliverables, data, and account configurations upon payment.",
            "- Change control: new requirements discovered mid-sprint are scoped and approved before work begins.",
            "- Security: credentials stay inside encrypted vaults and never appear in logs, exports, or client-side code.",
        ]
        risk_details = analysis.get("risk_details") or []
        if risk_details:
            risk_lines = "\n".join(f"- Mitigation ({r['code']}): {r['message']}" for r in risk_details[:3])
            parts.append("Identified project risks and active mitigations:\n" + risk_lines)
        elif risks:
            risk_lines = "\n".join(f"- Mitigation: {r}" for r in risks[:3])
            parts.append("Identified project risks and active mitigations:\n" + risk_lines)
    else:
        raise ToolsError("invalid_section_key", f"Unknown section key: {section_key}", status_code=400)

    if extra_note:
        parts.append(f"Additional tailoring incorporated: {extra_note}")

    return _strip_banned_punctuation("\n\n".join(parts))


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:64] or "rfp-proposal")


def _render_html_export(rfp: dict[str, Any]) -> str:
    esc = lambda v: html.escape(str(v or ""), quote=True)  # noqa: E731
    analysis = rfp.get("analysis") or {}
    breakdown = analysis.get("score_breakdown") or {}
    sections = rfp.get("sections") or {}
    matrix = rfp.get("compliance_matrix") or []
    milestones = rfp.get("milestones") or []
    pricing_items = rfp.get("pricing_items") or []
    pricing_summary = rfp.get("pricing_summary") or {}
    risk_flags = analysis.get("risk_flags") or []

    section_blocks: list[str] = []
    for key in VALID_SECTION_KEYS:
        label = SECTION_LABELS[key]
        body = str(sections.get(key) or "").strip()
        if not body:
            body = "Section pending final draft."
        paragraphs = "".join(f"<p>{esc(p.strip())}</p>" for p in body.split("\n\n") if p.strip())
        section_blocks.append(f'<section class="card"><h2>{esc(label)}</h2>{paragraphs}</section>')

    matrix_rows = "".join(
        "<tr>"
        f"<td><strong>{esc(row.get('req_id'))}</strong></td>"
        f"<td>{esc(row.get('requirement'))}</td>"
        f"<td><span class=\"badge\">{esc(row.get('priority'))}</span></td>"
        f"<td><span class=\"badge status-{esc(row.get('status'))}\">{esc(row.get('status'))}</span></td>"
        f"<td>{esc(row.get('response'))}</td>"
        f"<td>{esc(row.get('evidence'))}</td>"
        "</tr>"
        for row in matrix
    ) or '<tr><td colspan="6">No compliance requirements recorded yet.</td></tr>'

    milestone_rows = "".join(
        "<tr>"
        f"<td><strong>{esc(ms.get('phase'))}</strong></td>"
        f"<td>{esc(ms.get('duration_weeks'))} wk</td>"
        f"<td>{esc(ms.get('deliverables'))}</td>"
        f"<td>{float(ms.get('payment_pct') or 0):.0f}%</td>"
        "</tr>"
        for ms in milestones
    ) or '<tr><td colspan="4">No delivery milestones recorded yet.</td></tr>'

    pricing_rows = "".join(
        "<tr>"
        f"<td><strong>{esc(item.get('name'))}</strong><div class=\"muted\">{esc(item.get('description'))}</div></td>"
        f"<td>{esc('Monthly MRR' if item.get('type') == 'monthly_mrr' else 'One-Time')}</td>"
        f"<td>{float(item.get('quantity') or 0):g}</td>"
        f"<td>${float(item.get('unit_price_usd') or 0):,.2f}</td>"
        f"<td><strong>${float(item.get('subtotal_usd') or 0):,.2f}</strong></td>"
        "</tr>"
        for item in pricing_items
    ) or '<tr><td colspan="5">No pricing items configured.</td></tr>'

    risk_html = "".join(
        (
            f"<li><strong>[{esc(str(flag.get('severity', '')).upper())}]</strong> {esc(flag.get('message'))}</li>"
            if isinstance(flag, dict)
            else f"<li>{esc(flag)}</li>"
        )
        for flag in risk_flags
    ) or "<li>No elevated risk flags identified.</li>"

    rec_label = str(rfp.get("recommendation") or "conditional_go").replace("_", " ").upper()

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc(rfp.get('title'))} | Momentum AI Proposal</title>
  <style>
    :root {{
      --ink: #0f172a;
      --muted: #475569;
      --border: #cbd5e1;
      --bg: #f8fafc;
      --accent: #0ea5e9;
      --card: #ffffff;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 32px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      color: var(--ink);
      background: var(--bg);
      line-height: 1.55;
    }}
    .sheet {{
      max-width: 960px;
      margin: 0 auto;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 36px;
    }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 20px;
      border-bottom: 2px solid var(--ink);
      padding-bottom: 20px;
      margin-bottom: 24px;
    }}
    header img {{
      height: 40px;
      width: auto;
    }}
    .meta {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 12px;
      margin-bottom: 24px;
      padding: 16px;
      background: #f1f5f9;
      border-radius: 8px;
    }}
    .meta-label {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
    }}
    .meta-value {{
      font-size: 15px;
      font-weight: 600;
    }}
    .card {{
      margin-bottom: 22px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--border);
      page-break-inside: avoid;
    }}
    h1 {{ font-size: 24px; margin: 0 0 6px 0; }}
    h2 {{ font-size: 17px; margin: 0 0 10px 0; color: var(--ink); }}
    p {{ margin: 0 0 10px 0; }}
    .muted {{ font-size: 12px; color: var(--muted); }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
      margin-top: 8px;
    }}
    th, td {{
      border: 1px solid var(--border);
      padding: 8px 10px;
      text-align: left;
      vertical-align: top;
    }}
    th {{
      background: #f1f5f9;
      font-weight: 600;
    }}
    .badge {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 600;
      background: #e2e8f0;
      color: var(--ink);
      text-transform: uppercase;
    }}
    .totals {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 12px;
      margin-top: 14px;
    }}
    .total-box {{
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      background: #f8fafc;
    }}
    footer {{
      margin-top: 24px;
      font-size: 12px;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
    }}
    @media print {{
      body {{
        background: #ffffff;
        padding: 0;
      }}
      .sheet {{
        border: none;
        border-radius: 0;
        padding: 0;
        max-width: none;
      }}
      @page {{
        margin: 0.6in;
      }}
    }}
  </style>
</head>
<body>
  <main class="sheet">
    <header>
      <div>
        <h1>{esc(rfp.get('title'))}</h1>
        <div class="muted">Prepared for {esc(rfp.get('client_company') or rfp.get('client_name') or 'Client Partner')} by Momentum AI</div>
      </div>
      <img src="{BRAND_LOGO_HORIZONTAL_SVG}" alt="Momentum AI" />
    </header>

    <section class="meta">
      <div><div class="meta-label">Client Contact</div><div class="meta-value">{esc(rfp.get('client_name') or 'Primary Stakeholder')}</div></div>
      <div><div class="meta-label">Company</div><div class="meta-value">{esc(rfp.get('client_company') or 'N/A')}</div></div>
      <div><div class="meta-label">Due Date</div><div class="meta-value">{esc(rfp.get('due_date') or analysis.get('submission_deadline') or 'TBD')}</div></div>
      <div><div class="meta-label">Go/No-Go Fit</div><div class="meta-value">{int(rfp.get('go_no_go_score') or 0)}/100 ({esc(rec_label)})</div></div>
    </section>

    {''.join(section_blocks)}

    <section class="card">
      <h2>Compliance Matrix</h2>
      <table>
        <thead>
          <tr><th>ID</th><th>Requirement</th><th>Priority</th><th>Status</th><th>Response</th><th>Evidence</th></tr>
        </thead>
        <tbody>{matrix_rows}</tbody>
      </table>
    </section>

    <section class="card">
      <h2>Delivery Milestones</h2>
      <table>
        <thead>
          <tr><th>Phase</th><th>Duration</th><th>Deliverables</th><th>Payment</th></tr>
        </thead>
        <tbody>{milestone_rows}</tbody>
      </table>
    </section>

    <section class="card">
      <h2>Pricing and Retainer Investment</h2>
      <table>
        <thead>
          <tr><th>Line Item</th><th>Billing</th><th>Qty</th><th>Unit Price</th><th>Subtotal</th></tr>
        </thead>
        <tbody>{pricing_rows}</tbody>
      </table>
      <div class="totals">
        <div class="total-box"><div class="meta-label">One-Time Implementation</div><div class="meta-value">${float(pricing_summary.get('one_time_total_usd') or 0):,.2f}</div></div>
        <div class="total-box"><div class="meta-label">Monthly MRR Retainer</div><div class="meta-value">${float(pricing_summary.get('monthly_mrr_usd') or 0):,.2f}/mo</div></div>
        <div class="total-box"><div class="meta-label">12-Month Contract Value</div><div class="meta-value">${float(pricing_summary.get('total_value_usd') or 0):,.2f}</div></div>
      </div>
    </section>

    <section class="card">
      <h2>Fit Breakdown and Risk Controls</h2>
      <p class="muted">
        Scope: {int(breakdown.get('scope_alignment') or 0)}/30 |
        Budget: {int(breakdown.get('budget_viability') or 0)}/25 |
        Timeline: {int(breakdown.get('timeline_feasibility') or 0)}/20 |
        MRR Potential: {int(breakdown.get('mrr_expansion_potential') or 0)}/25 |
        Risk Penalty: -{int(breakdown.get('risk_penalty') or 0)}
      </p>
      <ul>{risk_html}</ul>
    </section>

    <footer>
      <span>Momentum AI (Momentum Digital / Momentum 360)</span>
      <span>Proposal ID: {esc(rfp.get('id'))}</span>
    </footer>
  </main>
</body>
</html>
"""
    return _strip_banned_punctuation(html_doc)


def _render_markdown_export(rfp: dict[str, Any]) -> str:
    analysis = rfp.get("analysis") or {}
    sections = rfp.get("sections") or {}
    matrix = rfp.get("compliance_matrix") or []
    milestones = rfp.get("milestones") or []
    pricing_items = rfp.get("pricing_items") or []
    pricing_summary = rfp.get("pricing_summary") or {}

    lines = [
        f"# {rfp.get('title')}",
        "",
        "- **Prepared By:** Momentum AI",
        f"- **Client:** {rfp.get('client_name') or 'Primary Stakeholder'} ({rfp.get('client_company') or 'N/A'})",
        f"- **Status:** {rfp.get('status')}",
        f"- **Due Date:** {rfp.get('due_date') or analysis.get('submission_deadline') or 'TBD'}",
        f"- **Go/No-Go Fit Score:** {int(rfp.get('go_no_go_score') or 0)}/100 ({str(rfp.get('recommendation') or '').upper()})",
        "",
    ]

    for key in VALID_SECTION_KEYS:
        lines.append(f"## {SECTION_LABELS[key]}")
        lines.append("")
        lines.append(str(sections.get(key) or "Pending draft."))
        lines.append("")

    lines.append("## Compliance Matrix")
    lines.append("")
    lines.append("| ID | Requirement | Priority | Status | Response | Evidence |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for row in matrix:
        cells = [
            str(row.get("req_id") or ""),
            str(row.get("requirement") or "").replace("|", "/"),
            str(row.get("priority") or ""),
            str(row.get("status") or ""),
            str(row.get("response") or "").replace("|", "/"),
            str(row.get("evidence") or "").replace("|", "/"),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")

    lines.append("## Delivery Milestones")
    lines.append("")
    for ms in milestones:
        lines.append(
            f"- **{ms.get('phase')}** ({ms.get('duration_weeks')} wk, {float(ms.get('payment_pct') or 0):.0f}%): {ms.get('deliverables')}"
        )
    lines.append("")

    lines.append("## Pricing and Retainer Summary")
    lines.append("")
    lines.append("| Item | Billing | Qty | Unit Price | Subtotal |")
    lines.append("| --- | --- | --- | --- | --- |")
    for item in pricing_items:
        btype = "Monthly MRR" if item.get("type") == "monthly_mrr" else "One-Time"
        lines.append(
            f"| {str(item.get('name') or '').replace('|', '/')} | {btype} | {float(item.get('quantity') or 0):g} | "
            f"${float(item.get('unit_price_usd') or 0):,.2f} | ${float(item.get('subtotal_usd') or 0):,.2f} |"
        )
    lines.append("")
    lines.append(f"- **One-Time Total:** ${float(pricing_summary.get('one_time_total_usd') or 0):,.2f}")
    lines.append(f"- **Monthly MRR:** ${float(pricing_summary.get('monthly_mrr_usd') or 0):,.2f}/mo")
    lines.append(f"- **12-Month Contract Value:** ${float(pricing_summary.get('total_value_usd') or 0):,.2f}")

    return _strip_banned_punctuation("\n".join(lines) + "\n")


class RfpEngine:
    """RFP Intake, Go/No-Go Scoring, Compliance Matrix, Pricing/MRR, and Proposal Builder."""

    def __init__(self, store: ToolsHubStore) -> None:
        self._store = store

    def _hydrate_row(self, row: Any) -> dict[str, Any]:
        payload = json.loads(str(row["payload_json"] or "{}"))
        if not isinstance(payload, dict):
            payload = {}
        pricing_items, pricing_summary = _normalize_pricing_items(payload.get("pricing_items") or [])
        analysis = payload.get("analysis") if isinstance(payload.get("analysis"), dict) else {}
        sections = _empty_sections()
        raw_sections = payload.get("sections") if isinstance(payload.get("sections"), dict) else {}
        for key in VALID_SECTION_KEYS:
            sections[key] = str(raw_sections.get(key) or "")

        ghl_sync = payload.get("ghl_sync") if isinstance(payload.get("ghl_sync"), dict) else None
        source = str(payload.get("source") or "manual")
        source_ref_id = payload.get("source_ref_id")
        return {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "client_name": str(row["client_name"]),
            "client_company": str(row["client_company"]),
            "client_email": str(payload.get("client_email") or ""),
            "status": str(row["status"]),
            "due_date": str(payload.get("due_date") or ""),
            "budget_hint": str(payload.get("budget_hint") or ""),
            "budget_hint_usd": payload.get("budget_hint_usd"),
            "raw_rfp_text": str(payload.get("raw_rfp_text") or ""),
            "source": source,
            "source_ref_id": source_ref_id,
            "source_upwork_gig_id": source_ref_id if source == "upwork" else None,
            "go_no_go_score": int(row["go_no_go_score"]),
            "recommendation": str(analysis.get("recommendation") or payload.get("recommendation") or "conditional_go"),
            "analysis": analysis,
            "sections": sections,
            "compliance_matrix": _normalize_compliance_matrix(payload.get("compliance_matrix") or []),
            "milestones": _normalize_milestones(payload.get("milestones") or []),
            "pricing_items": pricing_items,
            "pricing_summary": pricing_summary,
            "one_time_total_usd": pricing_summary["one_time_total_usd"],
            "monthly_mrr_usd": pricing_summary["monthly_mrr_usd"],
            "total_value_usd": pricing_summary["total_value_usd"],
            "brand_logo_url": BRAND_LOGO_HORIZONTAL_SVG,
            "ghl_sync": ghl_sync,
            "ghl_opportunity_id": ghl_sync.get("opportunity_id") if ghl_sync else None,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _persist_rfp(self, owner_scope: str, doc: dict[str, Any], *, is_new: bool) -> dict[str, Any]:
        pricing_items, pricing_summary = _normalize_pricing_items(doc.get("pricing_items") or [])
        doc["pricing_items"] = pricing_items
        doc["pricing_summary"] = pricing_summary
        doc["one_time_total_usd"] = pricing_summary["one_time_total_usd"]
        doc["monthly_mrr_usd"] = pricing_summary["monthly_mrr_usd"]
        doc["total_value_usd"] = pricing_summary["total_value_usd"]

        now = utc_now_iso()
        if is_new:
            doc["created_at"] = now
        doc["updated_at"] = now

        payload = {
            "client_email": doc.get("client_email") or "",
            "due_date": doc.get("due_date") or "",
            "budget_hint": doc.get("budget_hint") or "",
            "budget_hint_usd": doc.get("budget_hint_usd"),
            "raw_rfp_text": doc.get("raw_rfp_text") or "",
            "source": doc.get("source") or "manual",
            "source_ref_id": doc.get("source_ref_id"),
            "recommendation": doc.get("recommendation") or "conditional_go",
            "analysis": doc.get("analysis") or {},
            "sections": doc.get("sections") or _empty_sections(),
            "compliance_matrix": doc.get("compliance_matrix") or [],
            "milestones": doc.get("milestones") or [],
            "pricing_items": pricing_items,
            "ghl_sync": doc.get("ghl_sync"),
        }
        payload_json = json.dumps(payload, separators=(",", ":"))

        with self._store.connect() as conn:
            if is_new:
                conn.execute(
                    """
                    INSERT INTO rfp_documents (
                        id, owner_scope, title, client_name, client_company,
                        status, go_no_go_score, total_value_usd, monthly_mrr_usd,
                        payload_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc["id"],
                        owner_scope,
                        doc["title"],
                        doc["client_name"],
                        doc["client_company"],
                        doc["status"],
                        int(doc["go_no_go_score"]),
                        float(doc["total_value_usd"]),
                        float(doc["monthly_mrr_usd"]),
                        payload_json,
                        doc["created_at"],
                        doc["updated_at"],
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE rfp_documents
                    SET title = ?, client_name = ?, client_company = ?,
                        status = ?, go_no_go_score = ?, total_value_usd = ?,
                        monthly_mrr_usd = ?, payload_json = ?, updated_at = ?
                    WHERE id = ? AND owner_scope = ?
                    """,
                    (
                        doc["title"],
                        doc["client_name"],
                        doc["client_company"],
                        doc["status"],
                        int(doc["go_no_go_score"]),
                        float(doc["total_value_usd"]),
                        float(doc["monthly_mrr_usd"]),
                        payload_json,
                        doc["updated_at"],
                        doc["id"],
                        owner_scope,
                    ),
                )
                if cur.rowcount == 0:
                    raise ToolsError("rfp_not_found", f"RFP {doc['id']} not found.", status_code=404)
        return self.get_rfp(owner_scope, doc["id"])

    def list_rfps(self, owner_scope: str) -> list[dict[str, Any]]:
        with self._store.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM rfp_documents
                WHERE owner_scope = ?
                ORDER BY updated_at DESC, created_at DESC
                """,
                (owner_scope,),
            ).fetchall()
        return [self._hydrate_row(row) for row in rows]

    def get_rfp(self, owner_scope: str, rfp_id: str) -> dict[str, Any]:
        with self._store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM rfp_documents WHERE id = ? AND owner_scope = ?",
                (rfp_id, owner_scope),
            ).fetchone()
        if row is None:
            raise ToolsError("rfp_not_found", f"RFP {rfp_id} not found.", status_code=404)
        return self._hydrate_row(row)

    def create_rfp(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "RFP payload must be a JSON object.", status_code=400)

        title = _strip_banned_punctuation(str(payload.get("title") or "").strip())
        if not title:
            raise ToolsError("invalid_rfp", "RFP title is required.", status_code=400)

        status = str(payload.get("status") or "draft").strip().lower()
        if status not in VALID_RFP_STATUSES:
            raise ToolsError("invalid_rfp_status", f"Unsupported RFP status: {status}", status_code=400)

        raw_rfp_text = _validate_raw_rfp_text_size(str(payload.get("raw_rfp_text") or payload.get("raw_text") or "").strip())
        budget_hint_usd: float | None = None
        if payload.get("budget_hint_usd") is not None and payload.get("budget_hint_usd") != "":
            budget_hint_usd = _coerce_finite_float(payload.get("budget_hint_usd"), "budget_hint_usd", min_value=0.0)
        budget_hint = str(payload.get("budget_hint") or "").strip()
        if not budget_hint and budget_hint_usd is not None:
            budget_hint = f"${budget_hint_usd:,.0f}"
        due_date = str(payload.get("due_date") or "").strip()

        analysis = _compute_analysis(raw_rfp_text, budget_hint, due_date)
        if budget_hint_usd is None and isinstance(analysis.get("budget_range"), dict):
            budget_hint_usd = analysis["budget_range"].get("max_usd")
        if not due_date and analysis.get("submission_deadline"):
            due_date = str(analysis["submission_deadline"])

        raw_pricing = payload.get("pricing_items")
        if not raw_pricing:
            raw_pricing = _default_pricing_items(analysis)
        pricing_items, pricing_summary = _normalize_pricing_items(raw_pricing)

        milestones = _normalize_milestones(payload.get("milestones")) or _default_milestones()
        existing_matrix = _normalize_compliance_matrix(payload.get("compliance_matrix") or [])
        compliance_matrix = (
            existing_matrix
            if existing_matrix
            else _merge_compliance_matrix([], analysis.get("requirements") or [])
        )

        sections = _empty_sections()
        if isinstance(payload.get("sections"), dict):
            for key in VALID_SECTION_KEYS:
                if key in payload["sections"] and payload["sections"][key] is not None:
                    sections[key] = _strip_banned_punctuation(str(payload["sections"][key]))

        doc: dict[str, Any] = {
            "id": f"rfp_{uuid.uuid4().hex[:12]}",
            "title": title[:200],
            "client_name": str(payload.get("client_name") or "").strip()[:140],
            "client_company": str(payload.get("client_company") or "").strip()[:160],
            "client_email": str(payload.get("client_email") or "").strip()[:180],
            "status": status,
            "due_date": due_date[:64],
            "budget_hint": budget_hint[:120],
            "budget_hint_usd": budget_hint_usd,
            "raw_rfp_text": raw_rfp_text,
            "source": str(payload.get("source") or "manual").strip()[:64],
            "source_ref_id": payload.get("source_ref_id"),
            "go_no_go_score": analysis["go_no_go_score"],
            "recommendation": analysis["recommendation"],
            "analysis": analysis,
            "sections": sections,
            "compliance_matrix": compliance_matrix,
            "milestones": milestones,
            "pricing_items": pricing_items,
            "pricing_summary": pricing_summary,
            "ghl_sync": None,
        }

        created = self._persist_rfp(owner_scope, doc, is_new=True)
        self._store.audit(
            owner_scope,
            "rfp",
            "create_rfp",
            {
                "rfp_id": created["id"],
                "go_no_go_score": created["go_no_go_score"],
                "recommendation": created["recommendation"],
            },
        )
        return created

    def update_rfp(self, owner_scope: str, rfp_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "RFP update payload must be a JSON object.", status_code=400)

        doc = self.get_rfp(owner_scope, rfp_id)

        if "title" in payload and payload["title"] is not None:
            title = _strip_banned_punctuation(str(payload["title"]).strip())
            if not title:
                raise ToolsError("invalid_rfp", "RFP title cannot be empty.", status_code=400)
            doc["title"] = title[:200]

        for field, max_len in (
            ("client_name", 140),
            ("client_company", 160),
            ("client_email", 180),
            ("due_date", 64),
            ("budget_hint", 120),
        ):
            if field in payload and payload[field] is not None:
                doc[field] = str(payload[field]).strip()[:max_len]

        if "budget_hint_usd" in payload:
            if payload["budget_hint_usd"] is None or payload["budget_hint_usd"] == "":
                doc["budget_hint_usd"] = None
            else:
                doc["budget_hint_usd"] = _coerce_finite_float(payload["budget_hint_usd"], "budget_hint_usd", min_value=0.0)
                if "budget_hint" not in payload:
                    doc["budget_hint"] = f"${doc['budget_hint_usd']:,.0f}"

        if "status" in payload and payload["status"] is not None:
            status = str(payload["status"]).strip().lower()
            if status not in VALID_RFP_STATUSES:
                raise ToolsError("invalid_rfp_status", f"Unsupported RFP status: {status}", status_code=400)
            doc["status"] = status

        if "raw_rfp_text" in payload and payload["raw_rfp_text"] is not None:
            doc["raw_rfp_text"] = _validate_raw_rfp_text_size(str(payload["raw_rfp_text"]))

        if "sections" in payload and isinstance(payload["sections"], dict):
            sections = dict(doc["sections"])
            for key, value in payload["sections"].items():
                if key in VALID_SECTION_KEYS and value is not None:
                    sections[key] = _strip_banned_punctuation(str(value))
            doc["sections"] = sections

        if "compliance_matrix" in payload and payload["compliance_matrix"] is not None:
            doc["compliance_matrix"] = _normalize_compliance_matrix(payload["compliance_matrix"])

        if "milestones" in payload and payload["milestones"] is not None:
            doc["milestones"] = _normalize_milestones(payload["milestones"])

        if "pricing_items" in payload and payload["pricing_items"] is not None:
            doc["pricing_items"] = payload["pricing_items"]

        updated = self._persist_rfp(owner_scope, doc, is_new=False)
        self._store.audit(owner_scope, "rfp", "update_rfp", {"rfp_id": rfp_id, "status": updated["status"]})
        return updated

    def delete_rfp(self, owner_scope: str, rfp_id: str) -> dict[str, Any]:
        with self._store.connect() as conn:
            cur = conn.execute(
                "DELETE FROM rfp_documents WHERE id = ? AND owner_scope = ?",
                (rfp_id, owner_scope),
            )
            if cur.rowcount == 0:
                raise ToolsError("rfp_not_found", f"RFP {rfp_id} not found.", status_code=404)
        self._store.audit(owner_scope, "rfp", "delete_rfp", {"rfp_id": rfp_id})
        return {"deleted": True, "id": rfp_id, "rfp_id": rfp_id}

    def analyze_rfp(
        self,
        owner_scope: str,
        rfp_id: str,
        raw_rfp_text: str | None = None,
    ) -> dict[str, Any]:
        doc = self.get_rfp(owner_scope, rfp_id)
        if raw_rfp_text is not None:
            doc["raw_rfp_text"] = _validate_raw_rfp_text_size(str(raw_rfp_text))

        analysis = _compute_analysis(doc["raw_rfp_text"], doc["budget_hint"], doc["due_date"])
        doc["analysis"] = analysis
        doc["go_no_go_score"] = analysis["go_no_go_score"]
        doc["recommendation"] = analysis["recommendation"]
        if not doc["due_date"] and analysis.get("submission_deadline"):
            doc["due_date"] = str(analysis["submission_deadline"])
        doc["compliance_matrix"] = _merge_compliance_matrix(
            doc.get("compliance_matrix") or [],
            analysis.get("requirements") or [],
        )
        if not doc.get("pricing_items"):
            doc["pricing_items"] = _default_pricing_items(analysis)
        if not doc.get("milestones"):
            doc["milestones"] = _default_milestones()
        if doc["status"] == "intake":
            doc["status"] = "drafting"

        updated = self._persist_rfp(owner_scope, doc, is_new=False)
        self._store.audit(
            owner_scope,
            "rfp",
            "analyze_rfp",
            {
                "rfp_id": rfp_id,
                "go_no_go_score": updated["go_no_go_score"],
                "recommendation": updated["recommendation"],
                "requirements_count": len(analysis["requirements"]),
            },
        )
        return updated

    def draft_section(
        self,
        owner_scope: str,
        rfp_id: str,
        section_key: str,
        instructions: str = "",
    ) -> dict[str, Any]:
        key = str(section_key or "").strip()
        if key not in VALID_SECTION_KEYS:
            raise ToolsError(
                "invalid_section_key",
                f"Invalid section_key '{key}'. Expected one of: {', '.join(VALID_SECTION_KEYS)}.",
                status_code=400,
            )
        doc = self.get_rfp(owner_scope, rfp_id)
        draft = _draft_momentum_prose(doc, key, instructions=instructions)
        doc["sections"][key] = draft
        if doc["status"] in ("intake", "analyzing"):
            doc["status"] = "drafting"
        updated = self._persist_rfp(owner_scope, doc, is_new=False)
        self._store.audit(owner_scope, "rfp", "draft_section", {"rfp_id": rfp_id, "section_key": key})
        return {
            "rfp_id": rfp_id,
            "section_key": key,
            "content": draft,
            "rfp": updated,
        }

    def export_rfp(
        self,
        owner_scope: str,
        rfp_id: str,
        fmt: str = "html",
    ) -> tuple[str, str, str]:
        doc = self.get_rfp(owner_scope, rfp_id)
        normalized_fmt = str(fmt or "html").strip().lower()
        slug = _slugify(doc["title"])

        if normalized_fmt == "html":
            content = _render_html_export(doc)
            return content, "text/html; charset=utf-8", f"{slug}.html"
        if normalized_fmt in ("markdown", "md"):
            content = _render_markdown_export(doc)
            return content, "text/markdown; charset=utf-8", f"{slug}.md"
        if normalized_fmt == "json":
            content = json.dumps(doc, indent=2)
            return content, "application/json; charset=utf-8", f"{slug}.json"
        raise ToolsError(
            "invalid_export_format",
            f"Unsupported export format '{fmt}'. Expected html, markdown, or json.",
            status_code=400,
        )

    async def push_rfp_to_ghl(
        self,
        owner_scope: str,
        rfp_id: str,
        ghl: GhlEngine,
        pipeline_id: str | None = None,
        stage_id: str | None = None,
        contact_email: str | None = None,
    ) -> dict[str, Any]:
        doc = self.get_rfp(owner_scope, rfp_id)
        email = str(contact_email or doc.get("client_email") or "").strip()
        contact_name = doc.get("client_name") or doc.get("client_company") or doc["title"]
        contact_payload: dict[str, Any] = {
            "name": contact_name,
            "email": email,
            "company_name": doc.get("client_company") or "",
            "source": "MomoBot RFP Builder",
            "tags": ["rfp", "momentum-ai", f"rfp-{doc['status']}"],
        }
        upsert_res = await ghl.upsert_contact(owner_scope, contact_payload)
        contact_id = upsert_res["contact_id"]

        opp_name = f"{doc.get('client_company') or contact_name}: {doc['title']}"
        opp_payload: dict[str, Any] = {
            "contact_id": contact_id,
            "name": opp_name,
            "monetary_value": float(doc["total_value_usd"]),
            "status": "won" if doc["status"] == "won" else ("lost" if doc["status"] == "lost" else "open"),
            "source": "MomoBot RFP Builder",
        }
        if pipeline_id:
            opp_payload["pipeline_id"] = pipeline_id
        if stage_id:
            opp_payload["stage_id"] = stage_id

        opp_res = await ghl.create_opportunity(owner_scope, opp_payload)
        doc["ghl_sync"] = {
            "contact_id": contact_id,
            "opportunity_id": opp_res["opportunity_id"],
            "synced_at": utc_now_iso(),
        }
        if email and not doc.get("client_email"):
            doc["client_email"] = email
        updated = self._persist_rfp(owner_scope, doc, is_new=False)
        self._store.audit(
            owner_scope,
            "rfp",
            "push_rfp_to_ghl",
            {
                "rfp_id": rfp_id,
                "contact_id": contact_id,
                "opportunity_id": opp_res["opportunity_id"],
            },
        )
        return {
            "ok": True,
            "rfp_id": rfp_id,
            "contact_id": contact_id,
            "opportunity_id": opp_res["opportunity_id"],
            "contact": upsert_res["contact"],
            "opportunity": opp_res["opportunity"],
            "rfp": updated,
            "detail": f"Pushed RFP '{doc['title']}' to GoHighLevel opportunity {opp_res['opportunity_id']}.",
        }

    def get_metrics(self, owner_scope: str) -> dict[str, Any]:
        docs = self.list_rfps(owner_scope)
        total_rfps = len(docs)
        active = [d for d in docs if d["status"] not in ("won", "lost", "no_bid")]
        pipeline_docs = [d for d in docs if d["status"] not in ("lost", "no_bid")]
        won_docs = [d for d in docs if d["status"] == "won"]

        go_count = sum(1 for d in docs if d["recommendation"] == "go")
        conditional_count = sum(1 for d in docs if d["recommendation"] == "conditional_go")
        no_go_count = sum(1 for d in docs if d["recommendation"] == "no_go")
        avg_score = round(sum(d["go_no_go_score"] for d in docs) / total_rfps, 1) if total_rfps else 0.0
        pipeline_mrr = round(sum(float(d["monthly_mrr_usd"]) for d in pipeline_docs), 2)

        return {
            "total_rfps": total_rfps,
            "active_rfps": len(active),
            "go_count": go_count,
            "conditional_go_count": conditional_count,
            "no_go_count": no_go_count,
            "avg_go_no_go_score": avg_score,
            "pipeline_value_usd": round(sum(float(d["total_value_usd"]) for d in pipeline_docs), 2),
            "total_value_usd": round(sum(float(d["total_value_usd"]) for d in docs), 2),
            "pipeline_monthly_mrr_usd": pipeline_mrr,
            "monthly_mrr_usd": pipeline_mrr,
            "projected_monthly_mrr_usd": pipeline_mrr,
            "won_value_usd": round(sum(float(d["total_value_usd"]) for d in won_docs), 2),
            "won_monthly_mrr_usd": round(sum(float(d["monthly_mrr_usd"]) for d in won_docs), 2),
        }
