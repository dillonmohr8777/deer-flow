"""The engagement snapshot shape shared by the engagement record, the weekly
update and the Momo MCP server.

Field names are a cross-package contract: other packages copy these names
instead of importing this module at import time, so never rename a field.
One engagement per client:

- ``signed_scope``: the signed contract's deliverables, each tied to a clause.
- ``kickoff``: the onboarding kickoff record (objective, question list with
  answers, notes, agreed lead events, dependencies, out-of-scope requests).
- ``promises``: what was promised, derived from contract clauses and kickoff
  commitments. ``kept`` always carries evidence.
- ``week_plan``: week-by-week plan; every item points at a signed deliverable.
- ``work_log``: what shipped, what is blocked, what is next.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Cadence = Literal["weekly", "monthly", "once"]
PromiseSource = Literal["contract", "kickoff"]
PromiseStatus = Literal["open", "kept", "at_risk", "missed"]
WorkState = Literal["shipped", "blocked", "next"]
CallKind = Literal["monthly_report", "check_in"]

MAX_WEEKS = 26
Week = Annotated[int, Field(strict=True, ge=1, le=MAX_WEEKS)]
ShortText = Annotated[str, Field(min_length=1, max_length=500)]
RecordKey = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")]


def _strip_nonblank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def parse_iso_datetime(value: str) -> datetime:
    """Accept ISO-8601 with an optional trailing ``Z``; raise ``ValueError`` otherwise."""
    return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))


def _https_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if not value.startswith("https://") or any(c.isspace() for c in value):
        raise ValueError("links must be https URLs")
    return value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Deliverable(_Strict):
    id: RecordKey
    clause: ShortText
    title: ShortText
    cadence: Cadence = "once"
    due_week: Week = 1

    @field_validator("id", "clause", "title")
    @classmethod
    def nonblank(cls, value):
        return _strip_nonblank(value)


class SignedScope(_Strict):
    reference: str = Field(default="", max_length=200)
    signed: bool = False
    deliverables: list[Deliverable] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def unique_deliverables(self):
        ids = [d.id for d in self.deliverables]
        if len(ids) != len(set(ids)):
            raise ValueError("deliverable ids must be unique")
        if self.signed and not self.reference.strip():
            raise ValueError("a signed scope needs its contract reference")
        return self


class KickoffQuestion(_Strict):
    id: RecordKey
    text: Annotated[str, Field(min_length=1, max_length=600)]
    answer: str | None = Field(default=None, max_length=4000)


class Kickoff(_Strict):
    reference: str = Field(default="", max_length=200)
    held_at: str | None = None
    account_manager: str = Field(default="", max_length=200)
    objective: str = Field(default="", max_length=2000)
    questions: list[KickoffQuestion] = Field(default_factory=list, max_length=40)
    notes: str = Field(default="", max_length=60000)
    expected_lead_events: list[ShortText] = Field(default_factory=list, max_length=30)
    dependencies: list[ShortText] = Field(default_factory=list, max_length=30)
    out_of_scope_requests: list[ShortText] = Field(default_factory=list, max_length=30)

    @field_validator("held_at")
    @classmethod
    def iso_or_null(cls, value):
        if value is None or not value.strip():
            return None
        parse_iso_datetime(value)
        return value.strip()


class Promise(_Strict):
    id: RecordKey
    text: Annotated[str, Field(min_length=1, max_length=1000)]
    source: PromiseSource
    clause_ref: str | None = Field(default=None, max_length=500)
    week: Week = 1
    status: PromiseStatus = "open"
    evidence: str | None = Field(default=None, max_length=2000)
    # Which signed deliverable this promise belongs to. Several deliverables can share
    # one clause, so the clause alone cannot say which plan item a promise belongs to.
    deliverable_id: RecordKey | None = None

    @model_validator(mode="after")
    def kept_needs_evidence(self):
        if self.status == "kept" and not (self.evidence or "").strip():
            raise ValueError("a kept promise needs evidence")
        return self


class WeekPlanItem(_Strict):
    deliverable_id: RecordKey
    title: ShortText
    promise_ids: list[RecordKey] = Field(default_factory=list, max_length=50)


class WeekPlan(_Strict):
    week: Week
    starts_on: str
    items: list[WeekPlanItem] = Field(default_factory=list, max_length=60)

    @field_validator("starts_on")
    @classmethod
    def calendar_date(cls, value):
        date.fromisoformat(value)
        return value


class WorkLogEntry(_Strict):
    week: Week
    deliverable_id: RecordKey
    state: WorkState
    note: str = Field(default="", max_length=2000)
    evidence: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def shipped_needs_evidence(self):
        if self.state == "shipped" and not (self.evidence or "").strip():
            raise ValueError("a shipped entry needs evidence")
        return self


class NextCall(_Strict):
    kind: CallKind = "monthly_report"
    at: str | None = None
    link: str | None = Field(default=None, max_length=1024)

    @field_validator("at")
    @classmethod
    def iso_or_null(cls, value):
        if value is None or not value.strip():
            return None
        parse_iso_datetime(value)
        return value.strip()

    @field_validator("link")
    @classmethod
    def https_link(cls, value):
        return _https_or_none(value)


class EngagementSnapshot(_Strict):
    """The whole engagement, exactly the JSON other packages consume."""

    client_id: str
    signed_scope: SignedScope = Field(default_factory=SignedScope)
    kickoff: Kickoff = Field(default_factory=Kickoff)
    promises: list[Promise] = Field(default_factory=list, max_length=400)
    week_plan: list[WeekPlan] = Field(default_factory=list, max_length=MAX_WEEKS)
    work_log: list[WorkLogEntry] = Field(default_factory=list, max_length=600)
    next_call: NextCall = Field(default_factory=NextCall)
    dashboard_url: str | None = Field(default=None, max_length=1024)

    @field_validator("dashboard_url")
    @classmethod
    def https_dashboard(cls, value):
        return _https_or_none(value)

    @model_validator(mode="after")
    def unique_promises(self):
        ids = [p.id for p in self.promises]
        if len(ids) != len(set(ids)):
            raise ValueError("promise ids must be unique")
        return self


SNAPSHOT_FIELDS: tuple[str, ...] = tuple(EngagementSnapshot.model_fields)

__all__ = [
    "SNAPSHOT_FIELDS",
    "Deliverable",
    "EngagementSnapshot",
    "Kickoff",
    "KickoffQuestion",
    "NextCall",
    "Promise",
    "SignedScope",
    "WeekPlan",
    "WeekPlanItem",
    "WorkLogEntry",
    "parse_iso_datetime",
]
