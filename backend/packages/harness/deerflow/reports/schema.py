"""Strict reporting schema invariants for workspace Reports & Leads.

Enforces three core guarantees:
1. Verified lead totals are strict non-negative integers and NEVER include
   non-lead engagement signals such as clicks, impressions, sessions, or pageviews.
2. Missing, pending, or unavailable data connectors yield ``None`` metric values
   with an explicit ``pending`` or ``unavailable`` data state -- never silent zeros.
3. Attached review document URLs are restricted to HTTPS Google Docs / Drive links.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

ReportingPeriod = Literal["last_7d", "last_30d", "this_month", "last_month"]
ConnectorKey = Literal["google_ads", "ga4", "gsc_bigquery", "meta_ads", "whatconverts", "google_sheets"]
ConnectorStatus = Literal["connected", "stale", "pending", "unavailable"]
LeadCategory = Literal["form", "call", "appointment"]
MatchStatus = Literal["matched", "unmatched", "pending_verification"]
MatchConfidence = Literal["high", "medium", "low", "unverified"]
ReviewDocStatus = Literal["pending_review", "approved", "needs_edits"]
DataState = Literal["verified", "partial", "pending", "unavailable"]

DEFAULT_APPOINTMENT_LABEL = "Booked appointments"

VALID_PERIODS: tuple[ReportingPeriod, ...] = ("last_7d", "last_30d", "this_month", "last_month")
VALID_CONNECTOR_KEYS: tuple[ConnectorKey, ...] = (
    "google_ads",
    "ga4",
    "gsc_bigquery",
    "meta_ads",
    "whatconverts",
    "google_sheets",
)
VALID_CONNECTOR_STATUSES: tuple[ConnectorStatus, ...] = ("connected", "stale", "pending", "unavailable")
VALID_LEAD_CATEGORIES: tuple[LeadCategory, ...] = ("form", "call", "appointment")
VALID_MATCH_STATUSES: tuple[MatchStatus, ...] = ("matched", "unmatched", "pending_verification")
VALID_MATCH_CONFIDENCES: tuple[MatchConfidence, ...] = ("high", "medium", "low", "unverified")
VALID_REVIEW_DOC_STATUSES: tuple[ReviewDocStatus, ...] = ("pending_review", "approved", "needs_edits")

EXCLUDED_NON_LEAD_SIGNALS: tuple[str, ...] = ("clicks", "impressions", "sessions", "pageviews")
NON_LEAD_METRIC_TYPES: frozenset[str] = frozenset(
    {
        "click",
        "clicks",
        "ad_click",
        "link_click",
        "outbound_click",
        "impression",
        "impressions",
        "pageview",
        "pageviews",
        "page_view",
        "session",
        "sessions",
        "visit",
        "visits",
        "ctr",
        "reach",
    }
)

_ALLOWED_DOC_HOSTS: frozenset[str] = frozenset({"docs.google.com", "drive.google.com"})
_MAX_DOC_URL_LENGTH = 1024


def require_strict_int(value: Any, field_name: str) -> int:
    """Validate that *value* is a non-negative integer (rejecting booleans and floats)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{field_name} must be non-negative, got {value}")
    return value


def validate_lead_category(value: Any) -> LeadCategory:
    """Ensure a lead record belongs to an explicit verified lead category, never clicks."""
    if not isinstance(value, str):
        raise ValueError("lead_type must be one of: form, call, appointment")
    normalized = value.strip().lower()
    if normalized in NON_LEAD_METRIC_TYPES:
        raise ValueError(f"Non-lead engagement signal '{normalized}' cannot be counted as a lead")
    if normalized not in VALID_LEAD_CATEGORIES:
        raise ValueError(f"Unsupported lead_type '{normalized}'; expected one of {', '.join(VALID_LEAD_CATEGORIES)}")
    return normalized  # type: ignore[return-value]


def validate_google_doc_url(raw_url: str) -> str:
    """Validate that a review document URL is an HTTPS Google Docs or Drive link."""
    if not isinstance(raw_url, str):
        raise ValueError("Google Doc URL must be a string")
    url = raw_url.strip()
    if not url:
        raise ValueError("Google Doc URL is required")
    if len(url) > _MAX_DOC_URL_LENGTH:
        raise ValueError(f"Google Doc URL must be at most {_MAX_DOC_URL_LENGTH} characters")
    if any(ord(ch) < 32 or ch.isspace() for ch in url):
        raise ValueError("Google Doc URL must not contain whitespace or control characters")
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("Google Doc URL must use https://")
    if parsed.username or parsed.password:
        raise ValueError("Google Doc URL must not embed credentials")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_DOC_HOSTS:
        raise ValueError("Review document URL must point to docs.google.com or drive.google.com")
    if not parsed.path or parsed.path == "/":
        raise ValueError("Google Doc URL must include a document path")
    return url


def resolve_period_window(period: ReportingPeriod, now: datetime | None = None) -> tuple[datetime, datetime]:
    """Return an inclusive-start, inclusive-end UTC reporting window for *period*."""
    anchor = (now or datetime.now(UTC)).astimezone(UTC)
    if period == "last_7d":
        return anchor - timedelta(days=7), anchor
    if period == "last_30d":
        return anchor - timedelta(days=30), anchor
    if period == "this_month":
        month_start = anchor.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return month_start, anchor
    if period == "last_month":
        this_month_start = anchor.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        prev_month_end = this_month_start - timedelta(microseconds=1)
        prev_month_start = prev_month_end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return prev_month_start, prev_month_end
    raise ValueError(f"Unsupported reporting period: {period}")


@dataclass(frozen=True)
class LeadKpiSummary:
    """Strict integer KPI rollup. Never substitutes 0 for unconfigured/missing feeds."""

    total_leads: int | None
    forms: int | None
    calls: int | None
    appointments: int | None
    appointment_label: str
    data_state: DataState
    connected_lead_sources: tuple[str, ...]
    pending_lead_sources: tuple[str, ...]
    unavailable_lead_sources: tuple[str, ...]
    excluded_non_lead_signals: tuple[str, ...] = EXCLUDED_NON_LEAD_SIGNALS

    def __post_init__(self) -> None:
        values = (self.total_leads, self.forms, self.calls, self.appointments)
        if all(v is None for v in values):
            if self.data_state not in ("pending", "unavailable"):
                raise ValueError("Null KPI totals require a pending or unavailable data_state")
            return
        if any(v is None for v in values):
            raise ValueError("KPI counts must either all be integers or all be None when feeds are unavailable")
        total = require_strict_int(self.total_leads, "total_leads")
        forms = require_strict_int(self.forms, "forms")
        calls = require_strict_int(self.calls, "calls")
        appointments = require_strict_int(self.appointments, "appointments")
        if total != forms + calls + appointments:
            raise ValueError(f"total_leads ({total}) must equal forms + calls + appointments ({forms + calls + appointments})")


def _parse_sync_timestamp(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    return None


ROLLING_PERIODS: frozenset[ReportingPeriod] = frozenset({"last_7d", "last_30d", "this_month"})
DEFAULT_ROLLING_FRESHNESS_HOURS = 48
DEFAULT_ROLLING_START_TOLERANCE_HOURS = 1


def _has_verified_sync_for_period(
    snap: Mapping[str, Any],
    period_start: datetime | None,
    period_end: datetime | None,
    *,
    period_key: ReportingPeriod | None = None,
    rolling_freshness_hours: int = DEFAULT_ROLLING_FRESHNESS_HOURS,
    rolling_start_tolerance_hours: int = DEFAULT_ROLLING_START_TOLERANCE_HOURS,
) -> bool:
    if snap.get("status") not in ("connected", "stale"):
        return False
    if snap.get("coverage_complete") is False:
        return False
    synced_at = _parse_sync_timestamp(snap.get("last_synced_at"))
    if synced_at is None:
        return False
    if period_start is not None or period_end is not None:
        cov_start = _parse_sync_timestamp(snap.get("sync_window_start"))
        cov_end = _parse_sync_timestamp(snap.get("sync_window_end"))
        if cov_start is None or cov_end is None or cov_end < cov_start:
            return False
        bound_start = (
            (period_start.replace(tzinfo=UTC) if period_start.tzinfo is None else period_start.astimezone(UTC))
            if period_start is not None
            else None
        )
        bound_end = (
            (period_end.replace(tzinfo=UTC) if period_end.tzinfo is None else period_end.astimezone(UTC))
            if period_end is not None
            else None
        )
        if period_key in ROLLING_PERIODS:
            end_tol = timedelta(hours=max(1, int(rolling_freshness_hours)))
            start_tol = timedelta(hours=max(1, int(rolling_start_tolerance_hours)))
            if bound_start is not None:
                if cov_start > bound_start + start_tol or cov_end < bound_start:
                    return False
            if bound_end is not None and cov_end < bound_end - end_tol:
                return False
            if bound_start is not None and bound_end is not None:
                # Guarantee a shorter rolling sync (e.g. last_7d) can never satisfy a longer rolling window (e.g. last_30d).
                if (cov_end - cov_start) < (bound_end - bound_start) - start_tol:
                    return False
        else:
            if bound_start is not None and (cov_start > bound_start or cov_end < bound_start):
                return False
            if bound_end is not None and cov_end < bound_end:
                return False
    return True


def canonical_lead_identity(
    record: Mapping[str, Any],
    *,
    occurrence_index: int = 1,
    fallback_index: int = 0,
) -> str:
    """Compute a workspace-scoped canonical identity to prevent cross-connector double counting.

    Explicit ``canonical_lead_id`` wins when supplied; otherwise a named lead with
    the same category on the same UTC date collapses across multiple connectors
    (e.g. Google Ads + WhatConverts reporting the same form submission) while
    preserving multiple distinct occurrences within a single connector via
    ``occurrence_index``.
    """
    explicit = str(record.get("canonical_lead_id") or "").strip().lower()
    if explicit:
        return f"canon:{explicit}"
    category = validate_lead_category(record.get("lead_type"))
    raw_name = str(record.get("lead_name") or "").strip().lower()
    norm_name = " ".join(raw_name.split())
    occurred_dt = _parse_sync_timestamp(record.get("occurred_at"))
    if norm_name and occurred_dt is not None:
        return f"event:{category}:{norm_name}:{occurred_dt.strftime('%Y-%m-%d')}#{occurrence_index}"
    rec_id = str(record.get("id") or record.get("external_lead_id") or "").strip()
    if rec_id:
        return f"row:{record.get('source_connector') or 'unknown'}:{rec_id}"
    return f"idx:{fallback_index}"


def deduplicate_verified_leads(
    leads: Iterable[Mapping[str, Any]],
    verified_sources: set[str],
) -> dict[str, tuple[LeadCategory, bool]]:
    """Collapse cross-connector duplicates and return ``{canon_key: (category, is_matched)}``."""
    per_connector_sig: dict[tuple[str, str, str, str], int] = {}
    grouped: dict[str, tuple[LeadCategory, bool]] = {}
    for idx, record in enumerate(leads):
        source_key = record.get("source_connector")
        if source_key is not None and str(source_key) not in verified_sources:
            continue
        category = validate_lead_category(record.get("lead_type"))
        explicit = str(record.get("canonical_lead_id") or "").strip().lower()
        occ_idx = 1
        if not explicit:
            norm_name = " ".join(str(record.get("lead_name") or "").strip().lower().split())
            occurred_dt = _parse_sync_timestamp(record.get("occurred_at"))
            if norm_name and occurred_dt is not None:
                sig = (str(source_key or ""), category, norm_name, occurred_dt.strftime("%Y-%m-%d"))
                occ_idx = per_connector_sig.get(sig, 0) + 1
                per_connector_sig[sig] = occ_idx
        canon_key = canonical_lead_identity(record, occurrence_index=occ_idx, fallback_index=idx)
        is_matched = record.get("match_status") == "matched"
        prev = grouped.get(canon_key)
        if prev is None:
            grouped[canon_key] = (category, is_matched)
        else:
            grouped[canon_key] = (prev[0], prev[1] or is_matched)
    return grouped


def aggregate_lead_kpis(
    leads: Iterable[Mapping[str, Any]],
    connector_snapshots: Iterable[Mapping[str, Any]],
    *,
    appointment_label: str = DEFAULT_APPOINTMENT_LABEL,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
    period_key: ReportingPeriod | None = None,
) -> LeadKpiSummary:
    """Compute strict integer lead KPIs while refusing to treat missing feeds as 0."""
    label = appointment_label.strip() or DEFAULT_APPOINTMENT_LABEL
    lead_sources = [snap for snap in connector_snapshots if snap.get("provides_leads", False)]
    verified_connected = tuple(
        str(snap["connector_key"])
        for snap in lead_sources
        if _has_verified_sync_for_period(snap, period_start, period_end, period_key=period_key)
    )
    unverified_connected = tuple(
        str(snap["connector_key"])
        for snap in lead_sources
        if snap.get("status") in ("connected", "stale")
        and not _has_verified_sync_for_period(snap, period_start, period_end, period_key=period_key)
    )
    pending = tuple(
        dict.fromkeys(
            [
                *(str(snap["connector_key"]) for snap in lead_sources if snap.get("status") == "pending"),
                *unverified_connected,
            ]
        )
    )
    unavailable = tuple(str(snap["connector_key"]) for snap in lead_sources if snap.get("status") == "unavailable")
    stale_only = any(
        snap.get("status") == "stale"
        for snap in lead_sources
        if _has_verified_sync_for_period(snap, period_start, period_end, period_key=period_key)
    )

    # Fail closed: require at least one lead source with verified period coverage before
    # returning integer totals; stored rows from unverified/pending/unavailable feeds
    # must never populate numeric KPI totals.
    if not verified_connected:
        data_state: DataState = "unavailable" if (unavailable and not pending) else "pending"
        return LeadKpiSummary(
            total_leads=None,
            forms=None,
            calls=None,
            appointments=None,
            appointment_label=label,
            data_state=data_state,
            connected_lead_sources=verified_connected,
            pending_lead_sources=pending,
            unavailable_lead_sources=unavailable,
        )

    verified_set = set(verified_connected)
    deduped = deduplicate_verified_leads(leads, verified_set)
    forms = 0
    calls = 0
    appointments = 0
    for category, _is_matched in deduped.values():
        if category == "form":
            forms += 1
        elif category == "call":
            calls += 1
        elif category == "appointment":
            appointments += 1

    total = forms + calls + appointments
    if pending or unavailable or stale_only:
        state: DataState = "partial"
    else:
        state = "verified"

    return LeadKpiSummary(
        total_leads=total,
        forms=forms,
        calls=calls,
        appointments=appointments,
        appointment_label=label,
        data_state=state,
        connected_lead_sources=verified_connected,
        pending_lead_sources=pending,
        unavailable_lead_sources=unavailable,
    )
