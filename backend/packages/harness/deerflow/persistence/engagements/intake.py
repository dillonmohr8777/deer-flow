"""Deterministic 17hats quote/contract + sales notes intake parser.

Turns raw pasted 17hats quote/agreement text and Fireflies/sales call notes into a
validated ``SignedScope``, ``Kickoff`` summary, MomoBot tier (``pro`` / ``max``),
per-channel ON/OFF toggles (honoring explicit client exclusions like "I hate Google Ads"),
and Day-1 starter prompts so a new client workspace is pre-loaded before kickoff.

Pure and deterministic (zero external calls, safe for ``no_phi`` workspaces).
"""

from __future__ import annotations

import re
from typing import Any

from deerflow.approvals.autonomy import ALL_CHANNEL_KEYS, MAX_DEFAULT_CHANNELS, PRO_DEFAULT_CHANNELS
from deerflow.config.momobot_max_config import MomobotTier
from deerflow.persistence.engagements.schema import Deliverable, SignedScope

_QUOTE_ID_RE = re.compile(
    r"(?i)\b(?:17hats\s*)?(?:quote|invoice|contract|agreement)\s*(?:id|#|number|no\.?)?\s*[:#-]?\s*(?=[A-Za-z0-9_-]*\d)([A-Za-z0-9_-]{3,40})"
)
_MONTHLY_PRICE_RE = re.compile(
    r"\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?\s*(?:/\s*mo(?:nth)?|per\s+month|monthly)\b",
    re.IGNORECASE,
)
_PRICE_RE = re.compile(r"\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?", re.IGNORECASE)

_CHANNEL_PATTERNS: dict[str, re.Pattern[str]] = {
    "seo": re.compile(r"(?i)\b(?:seo|search\s+engine\s+optimi[sz]ation|local\s+search|citations|service[- ]area\s+pages?)\b"),
    "aeo": re.compile(r"(?i)\b(?:aeo|ai\s+answers?|answer[- ]first|ai\s+search\s+visibility|chatgpt|perplexity|schema)\b"),
    "gbp": re.compile(r"(?i)\b(?:gbp|gmb|google\s+business\s+profile|google\s+my\s+business|google\s+maps|review\s+repl(?:y|ies))\b"),
    "meta_profiles": re.compile(r"(?i)\b(?:meta\s+profiles?|facebook\s+(?:and|\+|&)\s+instagram|instagram\s+page|facebook\s+page|social\s+profiles?)\b"),
    "google_ads": re.compile(r"(?i)\b(?:google\s+ads|ppc|pay[- ]per[- ]click|search\s+ads|adwords|negative\s+keywords?)\b"),
    "meta_ads": re.compile(r"(?i)\b(?:meta\s+ads|facebook\s+ads|instagram\s+ads|fb\s+ads|ig\s+ads|retargeting\s+ads?)\b"),
    "linkedin": re.compile(r"(?i)\b(?:linkedin)\b"),
    "tiktok": re.compile(r"(?i)\b(?:tiktok|tik\s+tok)\b"),
    "youtube": re.compile(r"(?i)\b(?:youtube|yt\s+channel)\b"),
    "reddit": re.compile(r"(?i)\b(?:reddit)\b"),
}

_NEGATION_WINDOW_RE = re.compile(
    r"(?i)\b(?:hate|hates|hated|no(?!\s+(?:problem|worries|worry|issue|issues|doubt|question))\b|not|skip|skipping|exclude|excluding|drop|dropping|never|without|don'?t\s+(?:want|use|run|do|like)|do\s+not\s+(?:want|use|run|do|like)|is\s+dead|pause|(?:turn|shut|switch|leave|keep)\s+off)\b"
)

_DELIVERABLE_CATALOG: dict[str, tuple[str, str, str, str, int]] = {
    "seo": ("deliv-seo", "Pro SEO", "SEO keywords, on-page fixes, site speed, and local citations", "weekly", 1),
    "aeo": ("deliv-aeo", "Pro AEO", "AEO answer-first content, FAQ/schema, and AI assistant checks", "monthly", 1),
    "gbp": ("deliv-gbp", "Pro GBP", "Google Business Profile weekly posts, photos, review replies, Q&A, and hours", "weekly", 1),
    "meta_profiles": ("deliv-meta-profiles", "Pro Meta", "Facebook and Instagram business profile weekly posts (approved)", "weekly", 1),
    "google_ads": ("deliv-google-ads", "Max Google Ads", "Google Ads search-term mining, negative keywords, copy tests, and capped budget moves", "weekly", 2),
    "meta_ads": ("deliv-meta-ads", "Max Meta Ads", "Meta Ads audiences, creative tests, and retargeting (capped)", "weekly", 2),
    "linkedin": ("deliv-linkedin", "Max Social", "LinkedIn content calendar and approved posts", "weekly", 2),
    "tiktok": ("deliv-tiktok", "Max Social", "TikTok short-form schedule and approved posts", "weekly", 2),
    "youtube": ("deliv-youtube", "Max Social", "YouTube channel optimization and scheduled publishing", "monthly", 2),
    "reddit": ("deliv-reddit", "Max Social", "Reddit community drafts and approval queue", "weekly", 2),
}

_MAX_ONLY_CHANNELS = frozenset({"google_ads", "meta_ads", "linkedin", "tiktok", "youtube", "reddit"})


def _split_clauses(text: str) -> list[str]:
    return [
        seg.strip()
        for seg in re.split(
            r"[.\n;!?,]+|\b(?:but|however|instead)\b|\band\s+(?=(?:want|wants|need|needs|focus|love|loves|keep|run|add|do|use|include|start)\b)",
            text or "",
            flags=re.IGNORECASE,
        )
        if seg.strip()
    ]


def parse_client_intake(
    *,
    quote_text: str = "",
    sales_notes: str = "",
    contract_reference: str = "",
    signed: bool = False,
    account_manager: str = "",
    tier_override: MomobotTier | None = None,
) -> dict[str, Any]:
    """Parse raw 17hats quote/scope and sales call notes into a structured pre-load payload."""
    quote_clean = (quote_text or "").strip()[:30_000]
    notes_clean = (sales_notes or "").strip()[:30_000]
    combined = "\n".join(part for part in (quote_clean, notes_clean) if part).strip()

    # 1) Contract reference & monthly price
    ref = (contract_reference or "").strip()[:200]
    if not ref:
        m = _QUOTE_ID_RE.search(quote_clean or combined)
        if m:
            ref = f"17hats-{m.group(1)}"
    if signed and not ref:
        ref = "17hats-signed-scope"

    monthly_fee_usd: int | None = None
    price_source = quote_clean or combined
    price_match = _MONTHLY_PRICE_RE.search(price_source) or _PRICE_RE.search(price_source)
    if price_match:
        try:
            monthly_fee_usd = int(price_match.group(1).replace(",", ""))
        except ValueError:
            monthly_fee_usd = None

    # 2) Detect positive mentions and explicit negative exclusions per sentence/clause
    mentioned_positive: set[str] = set()
    excluded_channels: dict[str, str] = {}
    for clause in _split_clauses(combined):
        for ch_key, pat in _CHANNEL_PATTERNS.items():
            for match in pat.finditer(clause):
                # Inspect narrow window immediately before/after the channel mention.
                left = clause[max(0, match.start() - 32) : match.start()]
                right = clause[match.end() : min(len(clause), match.end() + 24)]
                if _NEGATION_WINDOW_RE.search(left) or re.search(r"(?i)^\s*(?:is\s+dead|is\s+off|disabled|excluded)\b", right):
                    excluded_channels[ch_key] = clause[:180]
                else:
                    mentioned_positive.add(ch_key)

    # 3) Determine tier (explicit override > flyer keywords / price / max channels > pro default)
    lower_quote = (quote_clean or combined).lower()
    if tier_override is not None:
        tier: MomobotTier = tier_override
    elif (
        "momobot max" in lower_quote
        or "momo max" in lower_quote
        or "full social" in lower_quote
        or "custom growth" in lower_quote
        or (monthly_fee_usd is not None and monthly_fee_usd >= 1800)
        or bool((mentioned_positive - set(excluded_channels)) & _MAX_ONLY_CHANNELS)
    ):
        tier = "max"
    elif "momobot base" in lower_quote or (monthly_fee_usd is not None and monthly_fee_usd < 750 and not mentioned_positive):
        tier = "base"
    else:
        tier = "pro"

    # 4) Build final enabled_channels map honoring tier defaults, positive mentions, and explicit exclusions
    if tier == "max":
        enabled_channels = dict(MAX_DEFAULT_CHANNELS)
    else:
        enabled_channels = dict(PRO_DEFAULT_CHANNELS)

    # If the caller explicitly listed positive channels in a focused brief, keep core Pro channels on
    # unless explicitly excluded, and turn off any explicitly excluded channel.
    for ch_key in mentioned_positive:
        if ch_key in ALL_CHANNEL_KEYS and ch_key not in excluded_channels:
            if tier == "max" or ch_key not in _MAX_ONLY_CHANNELS:
                enabled_channels[ch_key] = True
    for ch_key in excluded_channels:
        if ch_key in enabled_channels:
            enabled_channels[ch_key] = False

    # 5) Build validated SignedScope deliverables matching enabled channels
    deliverables: list[Deliverable] = []
    for ch_key in ALL_CHANNEL_KEYS:
        if not enabled_channels.get(ch_key):
            continue
        did, clause_label, title, cadence, due_week = _DELIVERABLE_CATALOG[ch_key]
        deliverables.append(
            Deliverable(
                id=did,
                clause=f"{ref or '17hats'} · {clause_label}"[:500],
                title=title,
                cadence=cadence,  # type: ignore[arg-type]
                due_week=due_week,
            )
        )
    if not deliverables:
        deliverables.append(
            Deliverable(
                id="deliv-core",
                clause=f"{ref or '17hats'} · Core Setup"[:500],
                title="MomoBot workspace setup, brand brief, and approval-gated content drafts",
                cadence="weekly",
                due_week=1,
            )
        )

    signed_scope = SignedScope(reference=ref, signed=bool(signed), deliverables=deliverables)

    # 6) Kickoff objective, out-of-scope exclusions, and starter prompts
    out_of_scope = [f"Excluded channel ({ch}): {snippet}"[:480] for ch, snippet in sorted(excluded_channels.items())]
    enabled_list = [ch for ch in ALL_CHANNEL_KEYS if enabled_channels.get(ch)]
    objective = (
        f"Launch MomoBot {tier.upper()} for enabled channels ({', '.join(enabled_list) or 'core'}) "
        f"under {'signed' if signed else 'draft'} scope {ref or '17hats'}."
    )[:2000]

    starter_prompts: list[str] = [
        "Connect all enabled business profiles in one guided flow with Maya.",
    ]
    if enabled_channels.get("gbp"):
        starter_prompts.append("Draft this week's Google Business Profile update and verify holiday hours in Approvals.")
    if enabled_channels.get("aeo") or enabled_channels.get("seo"):
        starter_prompts.append("Run the 24-hour SEO + AEO visibility check across Google, ChatGPT, Gemini, Claude, and Perplexity.")
    if enabled_channels.get("meta_profiles") or enabled_channels.get("linkedin"):
        starter_prompts.append("Generate 3 weekly social posts for the approved social calendar.")
    if enabled_channels.get("google_ads") or enabled_channels.get("meta_ads"):
        starter_prompts.append("Audit active ad campaigns for search-term waste, negative keywords, and capped budget moves.")

    kickoff = {
        "reference": ref,
        "account_manager": (account_manager or "").strip()[:200],
        "objective": objective,
        "notes": combined[:60_000],
        "out_of_scope_requests": out_of_scope[:30],
    }

    return {
        "tier": tier,
        "monthly_fee_usd": monthly_fee_usd,
        "contract_reference": ref,
        "signed": bool(signed),
        "enabled_channels": enabled_channels,
        "excluded_channels": sorted(excluded_channels.keys()),
        "signed_scope": signed_scope.model_dump(mode="json"),
        "kickoff": kickoff,
        "starter_prompts": starter_prompts,
    }
