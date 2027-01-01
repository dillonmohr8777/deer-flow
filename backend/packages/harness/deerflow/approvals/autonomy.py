"""Workspace Autonomy Policy, Full-Approval Governance, Ad-Spend Caps, and Kill Switch.

Single source of truth for per-workspace autonomous execution governance:
- ``approve_first`` (default): nothing executes externally before an active org
  owner/admin clicks Approve in the web Approvals inbox ("Nothing goes out without your OK").
- ``full_approval_autopilot``: org owner/admin explicitly grants standing approval for
  an explicit allowlist of action types, bounded by hard daily/monthly ad-spend caps,
  max budget-delta %, tier entitlements (Base / Pro / Max), and enabled channel scope.
- ``kill_switch_active``: instant emergency halt. Checked fail-closed inside
  ``execute_approved`` before ANY adapter can touch an external API.

Persistence uses per-organization JSON files under ``<base_dir>/autonomy_policies/``
protected by an exclusive ``fcntl.flock`` lock, mode ``0600``, and atomic ``os.replace``.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from deerflow.approvals.workflow import content_version
from deerflow.config import paths as _paths_mod
from deerflow.config.momobot_max_config import MomobotTier, tier_capabilities

ExecutionMode = Literal["approve_first", "full_approval_autopilot"]
ViewMode = Literal["agency", "client"]

TIER_RANK: dict[str, int] = {"base": 0, "pro": 1, "max": 2}


def is_tier_upgrade(current_tier: str, target_tier: str) -> bool:
    return TIER_RANK.get(target_tier, 0) > TIER_RANK.get(current_tier, 0)


_AUTOPILOT_EXECUTOR: Callable[[dict[str, Any]], Awaitable[Any]] | None = None


def set_autopilot_executor(executor: Callable[[dict[str, Any]], Awaitable[Any]] | None) -> None:
    """Register the gateway execution door (``execute_approved``) for Full-Approval Autopilot."""
    global _AUTOPILOT_EXECUTOR
    _AUTOPILOT_EXECUTOR = executor


def has_persisted_autonomy_policy(organization_id: str | None, *, base_dir: Path | None = None) -> bool:
    org_id = (organization_id or "").strip()
    if not org_id or not _SAFE_ORG_ID_RE.fullmatch(org_id):
        return False
    return _policy_path(org_id, base_dir, create=False).exists()

_SAFE_ORG_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

ALL_CHANNEL_KEYS: tuple[str, ...] = (
    "seo",
    "aeo",
    "gbp",
    "meta_profiles",
    "google_ads",
    "meta_ads",
    "linkedin",
    "tiktok",
    "youtube",
    "reddit",
)

PRO_DEFAULT_CHANNELS: dict[str, bool] = {
    "seo": True,
    "aeo": True,
    "gbp": True,
    "meta_profiles": True,
    "google_ads": False,
    "meta_ads": False,
    "linkedin": False,
    "tiktok": False,
    "youtube": False,
    "reddit": False,
}

MAX_DEFAULT_CHANNELS: dict[str, bool] = {k: True for k in ALL_CHANNEL_KEYS}

ALLOWED_AUTOPILOT_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "gbp_post",
        "gbp_review_reply",
        "gbp_photo",
        "gbp_qa_answer",
        "gbp_hours_update",
        "buffer_post",
        "wordpress_draft",
        "site_preview_deploy",
        "ad_change",
        "meta_ad_change",
        "slack_message",
        "email",
    }
)

DEFAULT_AUTOPILOT_ACTION_TYPES: list[str] = [
    "gbp_post",
    "gbp_review_reply",
    "gbp_photo",
    "gbp_qa_answer",
    "gbp_hours_update",
    "buffer_post",
    "wordpress_draft",
    "site_preview_deploy",
]

ACTION_TYPE_REQUIRED_CHANNEL: dict[str, str] = {
    "gbp_post": "gbp",
    "gbp_review_reply": "gbp",
    "gbp_photo": "gbp",
    "gbp_qa_answer": "gbp",
    "gbp_hours_update": "gbp",
    "ad_change": "google_ads",
    "meta_ad_change": "meta_ads",
}

ACTION_TYPE_REQUIRED_CAPABILITY: dict[str, str] = {
    "gbp_post": "gbp",
    "gbp_review_reply": "gbp",
    "gbp_photo": "gbp",
    "gbp_qa_answer": "gbp",
    "gbp_hours_update": "gbp",
    "ad_change": "google_ads",
    "meta_ad_change": "meta_ads",
}


class SpendLedger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daily_date: str = ""
    daily_usd: float = Field(default=0.0, ge=0.0)
    monthly_key: str = ""
    monthly_usd: float = Field(default=0.0, ge=0.0)


class WorkspaceAutonomyPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: str
    tier: MomobotTier = "pro"
    view_mode: ViewMode = "agency"
    execution_mode: ExecutionMode = "approve_first"
    full_approval_granted: bool = False
    full_approval_granted_by: str | None = None
    full_approval_granted_at: str | None = None
    kill_switch_active: bool = False
    kill_switch_reason: str | None = None
    kill_switch_updated_by: str | None = None
    kill_switch_updated_at: str | None = None
    daily_ad_spend_cap_usd: float = Field(default=100.0, ge=0.0, le=5000.0)
    monthly_ad_spend_cap_usd: float = Field(default=2000.0, ge=0.0, le=50000.0)
    max_budget_delta_pct: float = Field(default=20.0, ge=0.0, le=50.0)
    allowed_auto_action_types: list[str] = Field(default_factory=lambda: list(DEFAULT_AUTOPILOT_ACTION_TYPES))
    enabled_channels: dict[str, bool] = Field(default_factory=lambda: dict(PRO_DEFAULT_CHANNELS))
    spend_ledger: SpendLedger = Field(default_factory=SpendLedger)
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    @field_validator("organization_id")
    @classmethod
    def _validate_org_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _SAFE_ORG_ID_RE.fullmatch(cleaned):
            raise ValueError("Invalid organization_id for autonomy policy")
        return cleaned

    @field_validator("allowed_auto_action_types")
    @classmethod
    def _validate_action_types(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            norm = str(item).strip().lower()
            if norm not in ALLOWED_AUTOPILOT_ACTION_TYPES:
                raise ValueError(f"Unsupported autopilot action type {item!r}")
            if norm not in cleaned:
                cleaned.append(norm)
        return cleaned

    @field_validator("enabled_channels")
    @classmethod
    def _validate_channels(cls, value: dict[str, bool]) -> dict[str, bool]:
        normalized = dict(PRO_DEFAULT_CHANNELS)
        for key, flag in value.items():
            k = str(key).strip().lower()
            if k not in ALL_CHANNEL_KEYS:
                raise ValueError(f"Unknown channel key {key!r}")
            normalized[k] = bool(flag)
        return normalized


def _policy_root(base_dir: Path | None = None, *, create: bool = False) -> Path:
    root = (base_dir or _paths_mod.get_paths().base_dir) / "autonomy_policies"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _policy_path(organization_id: str, base_dir: Path | None = None, *, create: bool = False) -> Path:
    org_id = (organization_id or "").strip()
    if not _SAFE_ORG_ID_RE.fullmatch(org_id):
        raise ValueError("Invalid organization_id for autonomy policy")
    return _policy_root(base_dir, create=create) / f"{org_id}.json"


@contextmanager
def _locked_policy_file(path: Path):
    lock_path = path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(f".tmp.{os.getpid()}")
    raw = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, raw)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def load_autonomy_policy(organization_id: str, *, base_dir: Path | None = None) -> WorkspaceAutonomyPolicy:
    """Load the persisted policy for *organization_id*, or return safe approve-first defaults."""
    org_id = (organization_id or "").strip()
    if not org_id or not _SAFE_ORG_ID_RE.fullmatch(org_id):
        return WorkspaceAutonomyPolicy(organization_id="default")
    path = _policy_path(org_id, base_dir)
    if not path.exists():
        return WorkspaceAutonomyPolicy(organization_id=org_id)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw["organization_id"] = org_id
            return WorkspaceAutonomyPolicy.model_validate(raw)
    except Exception:
        # Corrupt policy file must fail closed: halt autonomous execution and preserve safety.
        return WorkspaceAutonomyPolicy(
            organization_id=org_id,
            execution_mode="approve_first",
            full_approval_granted=False,
            kill_switch_active=True,
            kill_switch_reason="Policy file unreadable; fail-closed kill switch engaged.",
        )
    return WorkspaceAutonomyPolicy(organization_id=org_id)


def save_autonomy_policy(policy: WorkspaceAutonomyPolicy, *, base_dir: Path | None = None) -> WorkspaceAutonomyPolicy:
    path = _policy_path(policy.organization_id, base_dir, create=True)
    stamped = policy.model_copy(update={"updated_at": datetime.now(UTC).isoformat()})
    with _locked_policy_file(path):
        _atomic_write_json(path, stamped.model_dump(mode="json"))
    return stamped


def update_autonomy_policy(
    organization_id: str,
    *,
    actor_user_id: str,
    tier: MomobotTier | None = None,
    view_mode: ViewMode | None = None,
    execution_mode: ExecutionMode | None = None,
    full_approval_granted: bool | None = None,
    daily_ad_spend_cap_usd: float | None = None,
    monthly_ad_spend_cap_usd: float | None = None,
    max_budget_delta_pct: float | None = None,
    allowed_auto_action_types: list[str] | None = None,
    enabled_channels: dict[str, bool] | None = None,
    base_dir: Path | None = None,
) -> WorkspaceAutonomyPolicy:
    path = _policy_path(organization_id, base_dir, create=True)
    now_iso = datetime.now(UTC).isoformat()
    with _locked_policy_file(path):
        current = load_autonomy_policy(organization_id, base_dir=base_dir)
        updates: dict[str, Any] = {"updated_at": now_iso}
        if execution_mode == "full_approval_autopilot" and full_approval_granted is False:
            raise ValueError("execution_mode='full_approval_autopilot' requires full_approval_granted=true")
        if tier is not None:
            updates["tier"] = tier
        if view_mode is not None:
            updates["view_mode"] = view_mode
        if execution_mode is not None:
            updates["execution_mode"] = execution_mode
            if execution_mode == "approve_first" and full_approval_granted is None:
                updates["full_approval_granted"] = False
        if full_approval_granted is not None:
            updates["full_approval_granted"] = bool(full_approval_granted)
            if full_approval_granted:
                updates["full_approval_granted_by"] = actor_user_id
                updates["full_approval_granted_at"] = now_iso
            else:
                updates["execution_mode"] = "approve_first"
        if daily_ad_spend_cap_usd is not None:
            updates["daily_ad_spend_cap_usd"] = daily_ad_spend_cap_usd
        if monthly_ad_spend_cap_usd is not None:
            updates["monthly_ad_spend_cap_usd"] = monthly_ad_spend_cap_usd
        if max_budget_delta_pct is not None:
            updates["max_budget_delta_pct"] = max_budget_delta_pct
        if allowed_auto_action_types is not None:
            updates["allowed_auto_action_types"] = allowed_auto_action_types
        base_channels = (
            dict(MAX_DEFAULT_CHANNELS)
            if (tier == "max" and current.tier != "max")
            else dict(current.enabled_channels)
        )
        if enabled_channels is not None:
            base_channels.update(enabled_channels)
            updates["enabled_channels"] = base_channels
        elif tier == "max" and current.tier != "max":
            updates["enabled_channels"] = base_channels

        merged = current.model_dump(mode="json")
        merged.update(updates)
        # Never allow full_approval_autopilot without an explicit full_approval_granted flag.
        if merged["execution_mode"] == "full_approval_autopilot" and not merged["full_approval_granted"]:
            raise ValueError("execution_mode='full_approval_autopilot' requires full_approval_granted=true")
        updated = WorkspaceAutonomyPolicy.model_validate(merged)
        _atomic_write_json(path, updated.model_dump(mode="json"))
        return updated


def set_kill_switch(
    organization_id: str,
    *,
    active: bool,
    actor_user_id: str,
    reason: str = "",
    base_dir: Path | None = None,
) -> WorkspaceAutonomyPolicy:
    path = _policy_path(organization_id, base_dir, create=True)
    now_iso = datetime.now(UTC).isoformat()
    with _locked_policy_file(path):
        current = load_autonomy_policy(organization_id, base_dir=base_dir)
        merged = current.model_dump(mode="json")
        merged["kill_switch_active"] = bool(active)
        merged["kill_switch_reason"] = (reason or "").strip()[:300] or ("Emergency stop activated" if active else None)
        merged["kill_switch_updated_by"] = actor_user_id
        merged["kill_switch_updated_at"] = now_iso
        merged["updated_at"] = now_iso
        updated = WorkspaceAutonomyPolicy.model_validate(merged)
        _atomic_write_json(path, updated.model_dump(mode="json"))
        return updated


def is_kill_switch_active(organization_id: str | None, *, base_dir: Path | None = None) -> bool:
    org_id = (organization_id or "").strip()
    if not org_id or not _SAFE_ORG_ID_RE.fullmatch(org_id):
        return False
    path = _policy_path(org_id, base_dir)
    if not path.exists():
        return False
    return load_autonomy_policy(org_id, base_dir=base_dir).kill_switch_active


def _rollover_ledger(ledger: SpendLedger, now: datetime) -> SpendLedger:
    today = now.strftime("%Y-%m-%d")
    month = now.strftime("%Y-%m")
    daily_usd = ledger.daily_usd if ledger.daily_date == today else 0.0
    monthly_usd = ledger.monthly_usd if ledger.monthly_key == month else 0.0
    return SpendLedger(daily_date=today, daily_usd=daily_usd, monthly_key=month, monthly_usd=monthly_usd)


def check_ad_spend_guard(
    organization_id: str | None,
    *,
    daily_budget_usd: float | None,
    previous_daily_budget_usd: float | None = None,
    base_dir: Path | None = None,
    policy: WorkspaceAutonomyPolicy | None = None,
) -> tuple[bool, str]:
    """Check workspace daily/monthly ad spend caps and max budget-delta %."""
    org_id = (organization_id or "").strip()
    if policy is None:
        if not org_id or not _SAFE_ORG_ID_RE.fullmatch(org_id):
            return True, "no_workspace_cap_binding"
        policy = load_autonomy_policy(org_id, base_dir=base_dir)
    if policy.kill_switch_active:
        return False, "Workspace emergency kill switch is active; all ad changes are halted."
    if daily_budget_usd is None:
        return True, "no_budget_field"
    if isinstance(daily_budget_usd, bool) or not isinstance(daily_budget_usd, (int, float)) or daily_budget_usd < 0:
        return False, "daily_budget_usd must be a non-negative number."
    if daily_budget_usd > policy.daily_ad_spend_cap_usd:
        return (
            False,
            f"Requested daily_budget_usd (${daily_budget_usd:.2f}) exceeds workspace daily cap (${policy.daily_ad_spend_cap_usd:.2f}).",
        )
    ledger = _rollover_ledger(policy.spend_ledger, datetime.now(UTC))
    if ledger.daily_usd + daily_budget_usd > policy.daily_ad_spend_cap_usd:
        return (
            False,
            f"Projected daily spend (${ledger.daily_usd + daily_budget_usd:.2f}) exceeds workspace daily cap (${policy.daily_ad_spend_cap_usd:.2f}).",
        )
    if ledger.monthly_usd + daily_budget_usd > policy.monthly_ad_spend_cap_usd:
        return (
            False,
            f"Projected monthly spend (${ledger.monthly_usd + daily_budget_usd:.2f}) exceeds workspace monthly cap (${policy.monthly_ad_spend_cap_usd:.2f}).",
        )
    if (
        previous_daily_budget_usd is not None
        and not isinstance(previous_daily_budget_usd, bool)
        and isinstance(previous_daily_budget_usd, (int, float))
        and previous_daily_budget_usd > 0
    ):
        delta_pct = abs(daily_budget_usd - previous_daily_budget_usd) / previous_daily_budget_usd * 100.0
        if delta_pct > policy.max_budget_delta_pct:
            return (
                False,
                f"Budget change of {delta_pct:.1f}% exceeds workspace max_budget_delta_pct ({policy.max_budget_delta_pct:.1f}%).",
            )
    return True, "within_caps"


def reserve_ad_spend(
    organization_id: str | None,
    *,
    daily_budget_usd: float | None,
    previous_daily_budget_usd: float | None = None,
    base_dir: Path | None = None,
) -> tuple[bool, str]:
    """Atomically verify workspace ad-spend caps and record spend under one exclusive file lock."""
    org_id = (organization_id or "").strip()
    if not org_id or not _SAFE_ORG_ID_RE.fullmatch(org_id):
        return True, "no_workspace_cap_binding"
    path = _policy_path(org_id, base_dir, create=False)
    if not path.exists():
        # Evaluate against default policy without creating files for unconfigured workspaces.
        return check_ad_spend_guard(
            org_id,
            daily_budget_usd=daily_budget_usd,
            previous_daily_budget_usd=previous_daily_budget_usd,
            base_dir=base_dir,
        )
    now = datetime.now(UTC)
    with _locked_policy_file(path):
        policy = load_autonomy_policy(org_id, base_dir=base_dir)
        ok, reason = check_ad_spend_guard(
            org_id,
            daily_budget_usd=daily_budget_usd,
            previous_daily_budget_usd=previous_daily_budget_usd,
            policy=policy,
        )
        if not ok:
            return False, reason
        if daily_budget_usd is not None and daily_budget_usd > 0:
            rolled = _rollover_ledger(policy.spend_ledger, now)
            updated_ledger = SpendLedger(
                daily_date=rolled.daily_date,
                daily_usd=round(rolled.daily_usd + float(daily_budget_usd), 2),
                monthly_key=rolled.monthly_key,
                monthly_usd=round(rolled.monthly_usd + float(daily_budget_usd), 2),
            )
            updated = policy.model_copy(update={"spend_ledger": updated_ledger, "updated_at": now.isoformat()})
            _atomic_write_json(path, updated.model_dump(mode="json"))
        return True, reason


def record_ad_spend(
    organization_id: str,
    amount_usd: float,
    *,
    base_dir: Path | None = None,
) -> SpendLedger:
    if amount_usd < 0:
        raise ValueError("amount_usd must be non-negative")
    path = _policy_path(organization_id, base_dir, create=True)
    now = datetime.now(UTC)
    with _locked_policy_file(path):
        policy = load_autonomy_policy(organization_id, base_dir=base_dir)
        rolled = _rollover_ledger(policy.spend_ledger, now)
        updated_ledger = SpendLedger(
            daily_date=rolled.daily_date,
            daily_usd=round(rolled.daily_usd + float(amount_usd), 2),
            monthly_key=rolled.monthly_key,
            monthly_usd=round(rolled.monthly_usd + float(amount_usd), 2),
        )
        updated = policy.model_copy(update={"spend_ledger": updated_ledger, "updated_at": now.isoformat()})
        _atomic_write_json(path, updated.model_dump(mode="json"))
        return updated_ledger


def can_auto_execute(
    policy: WorkspaceAutonomyPolicy,
    action_type: str,
    *,
    estimated_spend_usd: float = 0.0,
    previous_daily_budget_usd: float | None = None,
    channel_override: str | None = None,
) -> tuple[bool, str]:
    """Decide whether *action_type* may execute under Full-Approval Autopilot."""
    if policy.kill_switch_active:
        return False, "kill_switch_active"
    if policy.execution_mode != "full_approval_autopilot" or not policy.full_approval_granted:
        return False, "approve_first_required"
    norm_type = (action_type or "").strip().lower()
    if norm_type not in policy.allowed_auto_action_types:
        return False, f"action_type_not_in_autopilot_allowlist:{norm_type}"
    caps = set(tier_capabilities(policy.tier))
    if "autonomous_mode" not in caps:
        return False, f"tier_lacks_autonomous_mode:{policy.tier}"
    req_cap = ACTION_TYPE_REQUIRED_CAPABILITY.get(norm_type)
    if req_cap and req_cap not in caps:
        return False, f"tier_lacks_capability:{req_cap}"
    req_channel = (channel_override or ACTION_TYPE_REQUIRED_CHANNEL.get(norm_type) or "").strip().lower()
    if req_channel and not policy.enabled_channels.get(req_channel, False):
        return False, f"channel_disabled_in_scope:{req_channel}"
    if estimated_spend_usd > 0:
        ok, why = check_ad_spend_guard(
            policy.organization_id,
            daily_budget_usd=estimated_spend_usd,
            previous_daily_budget_usd=previous_daily_budget_usd,
            policy=policy,
        )
        if not ok:
            return False, why
    return True, "full_approval_autopilot_allowed"


async def maybe_auto_execute_proposal(
    repo: Any,
    row: dict[str, Any],
    *,
    organization_id: str | None,
    fact_check_gate: str | None = None,
    executor: Callable[[dict[str, Any]], Awaitable[Any]] | None = None,
    base_dir: Path | None = None,
) -> tuple[dict[str, Any], bool]:
    """If the workspace has Full-Approval Autopilot granted and every guard passes,
    atomically approve and execute *row*; otherwise keep it pending for human review.
    """
    org_id = (organization_id or row.get("organization_id") or "").strip()
    if not org_id or not _SAFE_ORG_ID_RE.fullmatch(org_id):
        return row, False
    action_type = str(row.get("action_type") or "").strip().lower()
    if not action_type or action_type == "composio_tool_call":
        return row, False
    # Fail closed: only auto-execute drafts that cleanly passed fact-checking ("pass").
    # "flag" (unsupported/unverified claims), "block", or missing gate stay pending for human review.
    if fact_check_gate != "pass":
        return row, False
    run_executor = executor or _AUTOPILOT_EXECUTOR
    if run_executor is None:
        return row, False
    policy = load_autonomy_policy(org_id, base_dir=base_dir)
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    raw_budget = payload.get("daily_budget_usd")
    est_spend = float(raw_budget) if isinstance(raw_budget, (int, float)) and not isinstance(raw_budget, bool) and raw_budget > 0 else 0.0
    raw_prev = payload.get("previous_daily_budget_usd")
    prev_budget = float(raw_prev) if isinstance(raw_prev, (int, float)) and not isinstance(raw_prev, bool) and raw_prev > 0 else None
    channel_override = None
    if action_type == "buffer_post":
        svc = str(payload.get("service") or "").strip().lower()
        channel_override = {
            "facebook": "meta_profiles",
            "instagram": "meta_profiles",
            "googlebusiness": "gbp",
            "googlebusinessprofile": "gbp",
            "gbp": "gbp",
        }.get(svc, svc or "__unknown_social_channel__")
    ok, _why = can_auto_execute(
        policy,
        action_type,
        estimated_spend_usd=est_spend,
        previous_daily_budget_usd=prev_budget,
        channel_override=channel_override,
    )
    if not ok:
        return row, False
    decider = f"autopilot:{policy.full_approval_granted_by or 'org_admin'}"
    # Tied to the exact content that was fact-checked: an edit made since then goes to a person instead.
    approved = await repo.decide(row["id"], approve=True, decided_by=decider, version=content_version(row))
    if approved is None:
        return row, False
    try:
        outcome = await run_executor(approved)
    except Exception as exc:
        settled = await repo.record_outcome(
            row["id"],
            status="failed",
            result={"state": "autopilot_executor_error"},
            error=f"Autopilot execution error: {type(exc).__name__}",
        )
        return (settled or approved), True
    settled = await repo.record_outcome(row["id"], status=outcome.status, result=outcome.detail, error=outcome.error)
    return (settled or approved), True
