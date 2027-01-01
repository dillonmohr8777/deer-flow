"""Weekly client update drafts built from one engagement snapshot. Nothing here sends.

The snapshot is the engagement JSON shared with the engagement store (signed
scope, kickoff, promises, week plan, work log, next call, dashboard link). The
builder is pure and deterministic: the same snapshot and week always give the
same draft. A promise due this week without evidence holds the draft; an account
manager must fix the record or override the hold with a written note before the
draft can be submitted for approval.

The optional model polish only rewrites wording of the short note. Its output is
rejected (and the template kept) unless it keeps the same links, adds no digits,
keeps exactly two bullets and uses no long dashes.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import re
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TIMEZONE = "America/New_York"
KEPT, AT_RISK, MISSING_EVIDENCE = "kept", "at_risk", "missing_evidence"
MAX_NOTE_CHARS = 1500
MAX_BULLET_CHARS = 220
MAX_SECTION_ITEMS = 40
MAX_DETAILS_CHARS = 12000
POLISH_TIMEOUT_SECONDS = 30
_FILLER_BULLET = "Nothing else to report from this week's work log yet."
_DASHES = re.compile(r"\s*[‒–—―]\s*")
_URL = re.compile(r"https?://[^\s)>\]]+")
_DIGITS = re.compile(r"\d+")
_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


@dataclass(frozen=True)
class WorkItem:
    deliverable_id: str
    title: str
    state: str
    note: str
    evidence: str | None


@dataclass(frozen=True)
class PromiseCheckItem:
    promise_id: str
    text: str
    source: str
    clause_ref: str | None
    status: str
    evidence: str | None
    reason: str


@dataclass(frozen=True)
class WeeklyUpdateDraft:
    client_id: str
    week: int
    subject: str
    status_line: str
    bullets: tuple[str, ...]
    dashboard_url: str | None
    next_call_line: str
    note: str
    shipped: tuple[WorkItem, ...]
    blocked: tuple[WorkItem, ...]
    next_items: tuple[WorkItem, ...]
    details_markdown: str
    promise_check: tuple[PromiseCheckItem, ...]
    hold_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    review_markdown: str
    polished: bool = False

    @property
    def held(self) -> bool:
        return bool(self.hold_reasons)

    def can_submit(self, override_note: str | None = None) -> bool:
        """A held draft is submittable only with an account manager's written override."""
        return not self.held or bool((override_note or "").strip())

    def fingerprint(self) -> str:
        """Stable hash of what a client would receive (note and details)."""
        blob = json.dumps({"subject": self.subject, "note": self.note, "details": self.details_markdown}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["next"] = out.pop("next_items")
        out["held"] = self.held
        return out


def _text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return _DASHES.sub(", ", " ".join(value.split())).strip(" ,")


def _list(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _sentence(value: str) -> str:
    value = value.strip()
    return value if not value or value[-1] in ".!?" else value + "."


def _clip(value: str, limit: int = MAX_BULLET_CHARS) -> str:
    if len(value) <= limit:
        return value
    cut = value[: limit - 3].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + "..."


def _count(n: int) -> str:
    return _WORDS[n] if 0 <= n < len(_WORDS) else str(n)


def valid_link(value: Any) -> str | None:
    """Return the link if it is an absolute http(s) URL with a host, else None."""
    if not isinstance(value, str) or not value.strip() or any(c.isspace() for c in value.strip()):
        return None
    parsed = urlparse(value.strip())
    return value.strip() if parsed.scheme in {"http", "https"} and parsed.netloc else None


def _titles(snapshot: dict) -> dict[str, str]:
    titles: dict[str, str] = {}
    scope = snapshot.get("signed_scope") if isinstance(snapshot.get("signed_scope"), dict) else {}
    for item in _list(scope.get("deliverables")):
        if isinstance(item.get("id"), str) and _text(item.get("title")):
            titles[item["id"]] = _text(item["title"])
    for week in _list(snapshot.get("week_plan")):
        for item in _list(week.get("items")):
            if isinstance(item.get("deliverable_id"), str) and _text(item.get("title")):
                titles.setdefault(item["deliverable_id"], _text(item["title"]))
    return titles


def _work_item(entry: dict, titles: dict[str, str]) -> WorkItem:
    deliverable_id = entry.get("deliverable_id") if isinstance(entry.get("deliverable_id"), str) else ""
    evidence = _text(entry.get("evidence")) or None
    return WorkItem(deliverable_id=deliverable_id, title=titles.get(deliverable_id) or deliverable_id or "Unlabeled work", state=str(entry.get("state")), note=_text(entry.get("note")), evidence=evidence)


def _bullet(item: WorkItem) -> str:
    if item.state == "shipped":
        text = f"{item.title}: {item.note}" if item.note else f"{item.title} is done"
    elif item.state == "blocked":
        text = f"Waiting on: {item.title}. {item.note}" if item.note else f"Waiting on: {item.title}"
    else:
        text = f"Up next: {item.title}. {item.note}" if item.note else f"Up next: {item.title}"
    return _clip(_sentence(text))


def _next_call_line(snapshot: dict, warnings: list[str]) -> str:
    call = snapshot.get("next_call") if isinstance(snapshot.get("next_call"), dict) else None
    if call is None:
        warnings.append("No next call in the engagement record; add one before sending.")
        return "Our next call isn't on the calendar yet."
    label = "call for the monthly report" if call.get("kind") == "monthly_report" else "check-in call"
    at = call.get("at")
    when = None
    if isinstance(at, str) and at.strip():
        try:
            moment = datetime.fromisoformat(at.strip().replace("Z", "+00:00"))
        except ValueError:
            moment = None
        if moment is not None and moment.tzinfo is not None:
            local = moment.astimezone(ZoneInfo(TIMEZONE))
            hour = local.hour % 12 or 12
            when = f"{local:%A}, {local:%B} {local.day} at {hour}:{local:%M} {'AM' if local.hour < 12 else 'PM'} ET"
        else:
            warnings.append("Next call time is not a full ISO-8601 time with a timezone; fix it before sending.")
    if when is None:
        if not (isinstance(at, str) and at.strip()):
            warnings.append("Next call has no time yet; schedule it before sending.")
        return f"Our next {label} isn't on the calendar yet."
    line = f"Our next {label} is {when}."
    link = valid_link(call.get("link"))
    if link:
        line += f" Here's the link to join: {link}"
    return line


MONTHLY_WINDOW_WEEKS = 4


def _cadences(snapshot: dict) -> dict[str, str]:
    scope = snapshot.get("signed_scope") if isinstance(snapshot.get("signed_scope"), dict) else {}
    return {d["id"]: str(d.get("cadence")) for d in _list(scope.get("deliverables")) if isinstance(d.get("id"), str)}


def _counts_for(entry: dict, cadence: str, week: int) -> bool:
    """Does a work log entry count as proof for the selected week, given the deliverable's cadence?"""
    logged = _int(entry.get("week"))
    if logged is None or logged > week:
        return False
    if cadence == "weekly":
        return logged == week
    if cadence == "monthly":
        return logged > week - MONTHLY_WINDOW_WEEKS
    return True  # "once" (and anything unrecognized): earlier evidence stands


def _promise_check(snapshot: dict, week: int, work_log: list[dict], titles: dict[str, str]) -> list[PromiseCheckItem]:
    linked: dict[str, set[str]] = {}
    for plan in _list(snapshot.get("week_plan")):
        for item in _list(plan.get("items")):
            for promise_id in item.get("promise_ids") or []:
                if isinstance(promise_id, str) and isinstance(item.get("deliverable_id"), str):
                    linked.setdefault(promise_id, set()).add(item["deliverable_id"])
    cadences = _cadences(snapshot)
    checks: list[PromiseCheckItem] = []
    for promise in _list(snapshot.get("promises")):
        due = _int(promise.get("week"))
        promise_id = promise.get("id") if isinstance(promise.get("id"), str) else ""
        base = {"promise_id": promise_id, "text": _text(promise.get("text")), "source": str(promise.get("source") or ""), "clause_ref": _text(promise.get("clause_ref")) or None}
        if due is None:
            checks.append(PromiseCheckItem(**base, status=MISSING_EVIDENCE, evidence=None, reason="Promise is missing a due week; set a due week before sending."))
            continue
        if due > week:
            continue
        overdue = due < week
        deliverables = linked.get(promise_id, set())
        # Evidence counts in the promise's own window; an overdue promise may also be proven by later catch-up work.
        entries = [e for e in work_log if e.get("deliverable_id") in deliverables and (_counts_for(e, cadences.get(e.get("deliverable_id"), "once"), due) or (overdue and due < (_int(e.get("week")) or 0) <= week))]
        shipped = [e for e in entries if e.get("state") == "shipped" and _text(e.get("evidence"))]
        shipped_without = [e for e in entries if e.get("state") == "shipped" and not _text(e.get("evidence"))]
        blocked = [e for e in entries if e.get("state") == "blocked" and _int(e.get("week")) == week]
        own = _text(promise.get("evidence")) or None
        status = promise.get("status")
        prefix = f"Overdue (due week {due}): " if overdue else ""
        if overdue and (own or shipped) and status not in {"at_risk", "missed"}:
            continue  # An earlier promise that has since been proven is closed; nothing to hold.
        if status in {"at_risk", "missed"} or blocked:
            why = f"marked {status}" if status in {"at_risk", "missed"} else f"{titles.get(blocked[0]['deliverable_id'], blocked[0]['deliverable_id'])} is blocked"
            proof = own or next((_text(e.get("evidence")) or _text(e.get("note")) for e in blocked if _text(e.get("evidence")) or _text(e.get("note"))), None)
            if proof and not overdue:
                checks.append(PromiseCheckItem(**base, status=AT_RISK, evidence=proof, reason=f"At risk: {why}."))
            else:
                checks.append(PromiseCheckItem(**base, status=MISSING_EVIDENCE, evidence=None, reason=f"{prefix}At risk ({why}) with no evidence or note explaining why." if not overdue else f"{prefix}still {why} and not proven kept."))
        elif own:
            checks.append(PromiseCheckItem(**base, status=KEPT, evidence=own, reason="Evidence attached to the promise."))
        elif shipped:
            entry = shipped[-1]
            checks.append(PromiseCheckItem(**base, status=KEPT, evidence=_text(entry.get("evidence")), reason=f"{titles.get(entry['deliverable_id'], entry['deliverable_id'])} shipped with evidence."))
        elif shipped_without:
            checks.append(PromiseCheckItem(**base, status=MISSING_EVIDENCE, evidence=None, reason=f"{prefix}Linked work is logged as shipped but has no evidence link."))
        elif status == "kept":
            checks.append(PromiseCheckItem(**base, status=MISSING_EVIDENCE, evidence=None, reason=f"{prefix}Marked kept but no evidence is attached."))
        else:
            checks.append(PromiseCheckItem(**base, status=MISSING_EVIDENCE, evidence=None, reason=f"{prefix}No evidence that this promise was kept."))
    return checks


def _section(title: str, items: tuple[WorkItem, ...]) -> list[str]:
    lines = [f"## {title}", ""]
    if not items:
        return [*lines, "Nothing logged.", ""]
    for item in items[:MAX_SECTION_ITEMS]:
        lines.append(f"- {item.title}: {item.note}" if item.note else f"- {item.title}")
    if len(items) > MAX_SECTION_ITEMS:
        lines.append(f"- And {len(items) - MAX_SECTION_ITEMS} more in the work log.")
    return [*lines, ""]


def _review(draft_fields: dict, snapshot: dict) -> str:
    lines = [f"# Week {draft_fields['week']} update review (internal, not sent)", ""]
    reasons = draft_fields["hold_reasons"]
    lines += ["Status: HELD until the record is fixed or an account manager overrides with a note." if reasons else "Status: ready for account manager review.", ""]
    if reasons:
        lines += ["## Hold reasons", "", *[f"- {r}" for r in reasons], ""]
    lines += ["## Promise check", ""]
    checks = draft_fields["promise_check"]
    if not checks:
        lines.append("No promises are due this week.")
    for check in checks:
        where = f" ({check.source}{', ' + check.clause_ref if check.clause_ref else ''})" if check.source else ""
        evidence = f" Evidence: {check.evidence}" if check.evidence else ""
        lines.append(f"- [{check.status}] {check.promise_id}: {check.text}{where}. {check.reason}{evidence}")
    lines.append("")
    work = [*draft_fields["shipped"], *draft_fields["blocked"]]
    if work:
        lines += ["## Work log evidence", ""]
        lines += [f"- [{item.state}] {item.title}: {item.evidence or 'no evidence link'}" for item in work[:MAX_SECTION_ITEMS]]
        lines.append("")
    if draft_fields["warnings"]:
        lines += ["## Warnings", "", *[f"- {w}" for w in draft_fields["warnings"]], ""]
    kickoff = snapshot.get("kickoff") if isinstance(snapshot.get("kickoff"), dict) else {}
    out_of_scope = [_text(r) if isinstance(r, str) else _text(r.get("text") if isinstance(r, dict) else None) for r in kickoff.get("out_of_scope_requests") or []]
    out_of_scope = [r for r in out_of_scope if r]
    if out_of_scope:
        lines += ["## Out-of-scope requests from kickoff (for review, not in the note)", "", *[f"- {r}" for r in out_of_scope], ""]
    lines += [
        "## Before approving",
        "",
        "- [ ] Both bullets match the work log",
        "- [ ] The dashboard link opens this client's own live dashboard",
        "- [ ] The next call time is confirmed",
        "- [ ] Every promise evidence link opens",
    ]
    return "\n".join(lines).strip() + "\n"


def build_weekly_update(snapshot: dict, week: int, dashboard_url: str | None) -> WeeklyUpdateDraft:
    """Build the week's client note, full sections and promise check from one engagement snapshot.

    ``dashboard_url`` overrides the snapshot's link when given. Raises ``ValueError``
    for a snapshot without a client id or a week below 1.
    """
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("client_id"), str) or not snapshot["client_id"].strip():
        raise ValueError("Engagement snapshot needs a client_id")
    if _int(week) is None or week < 1:
        raise ValueError("Week must be a whole number of at least 1")
    hold_reasons: list[str] = []
    warnings: list[str] = []
    titles = _titles(snapshot)
    if "work_log" not in snapshot:
        warnings.append("The engagement record has no work log.")
    work_log = _list(snapshot.get("work_log"))
    this_week = [e for e in work_log if _int(e.get("week")) == week]
    shipped = tuple(_work_item(e, titles) for e in this_week if e.get("state") == "shipped")
    blocked = tuple(_work_item(e, titles) for e in this_week if e.get("state") == "blocked")
    next_items = [_work_item(e, titles) for e in this_week if e.get("state") == "next"]
    done_ids = {e.get("deliverable_id") for e in work_log if e.get("state") == "shipped" and (_int(e.get("week")) or 0) <= week}
    listed = done_ids | {i.deliverable_id for i in blocked} | {i.deliverable_id for i in next_items}
    for plan in _list(snapshot.get("week_plan")):
        plan_week = _int(plan.get("week"))
        if plan_week is None or plan_week > week + 1:
            continue
        for item in _list(plan.get("items")):
            deliverable_id = item.get("deliverable_id")
            if isinstance(deliverable_id, str) and deliverable_id not in listed:
                listed.add(deliverable_id)
                next_items.append(WorkItem(deliverable_id=deliverable_id, title=_text(item.get("title")) or titles.get(deliverable_id, deliverable_id), state="next", note="", evidence=None))
    next_tuple = tuple(next_items)
    if not any(_int(p.get("week")) == week for p in _list(snapshot.get("week_plan"))):
        warnings.append(f"Week {week} is not in the week plan.")
    for item in shipped:
        if not item.evidence:
            warnings.append(f"Shipped item without an evidence link: {item.title}.")

    scope = snapshot.get("signed_scope") if isinstance(snapshot.get("signed_scope"), dict) else {}
    if scope.get("signed") is not True:
        hold_reasons.append("The scope is not marked signed in the engagement record.")
    checks = _promise_check(snapshot, week, work_log, titles)
    for check in checks:
        if check.status == MISSING_EVIDENCE:
            when = "is overdue from an earlier week" if check.reason.startswith("Overdue") else "is due this week"
            hold_reasons.append(f"Promise {check.promise_id or '(no id)'} {when} and has no evidence: {check.reason}")

    candidates = [_bullet(i) for i in (*shipped, *blocked, *next_tuple)]
    if len(candidates) < 2:
        hold_reasons.append(f"The work log has fewer than two items for week {week}; the note would need a filler bullet.")
        candidates += [_FILLER_BULLET] * (2 - len(candidates))
    bullets = tuple(candidates[:2])

    blocked_ids = {i.deliverable_id for i in blocked}
    linked_blocked = set()
    for plan in _list(snapshot.get("week_plan")):
        for item in _list(plan.get("items")):
            if item.get("deliverable_id") in blocked_ids:
                linked_blocked.update(p for p in item.get("promise_ids") or [] if isinstance(p, str))
    attention = len(blocked) + sum(1 for c in checks if c.status == AT_RISK and c.promise_id not in linked_blocked)
    if not (shipped or blocked or next_tuple):
        status_line = "Work is underway this week."
    elif attention == 0:
        status_line = "Everything is on track this week."
    else:
        status_line = f"Most of this week's work is on track, and {_count(attention)} item{'s are' if attention != 1 else ' is'} waiting on something."

    link = valid_link(dashboard_url) if dashboard_url is not None else valid_link(snapshot.get("dashboard_url"))
    if dashboard_url is not None and link is None:
        warnings.append("The dashboard link given is not a full http(s) link; the note leaves it out.")
    elif link is None:
        warnings.append("No live dashboard link in the engagement record; the note leaves it out.")
    next_call_line = _next_call_line(snapshot, warnings)

    parts = [status_line, "", *[f"- {b}" for b in bullets], ""]
    if link:
        parts += [f"Here's your live dashboard: {link}", ""]
    parts.append(next_call_line)
    note = "\n".join(parts)

    details = [f"# Week {week} update", "", *_section("Shipped", shipped), *_section("Blocked", blocked), *_section("Next", next_tuple)]
    details_markdown = "\n".join(details).strip() + "\n"
    if len(details_markdown) > MAX_DETAILS_CHARS:
        details_markdown = details_markdown[: MAX_DETAILS_CHARS - 40].rsplit("\n", 1)[0] + "\n\n(Trimmed; the full list is in the work log.)\n"

    fields = {
        "client_id": snapshot["client_id"].strip(),
        "week": week,
        "subject": f"Your week {week} update",
        "status_line": status_line,
        "bullets": bullets,
        "dashboard_url": link,
        "next_call_line": next_call_line,
        "note": note,
        "shipped": shipped,
        "blocked": blocked,
        "next_items": next_tuple,
        "details_markdown": details_markdown,
        "promise_check": tuple(checks),
        "hold_reasons": tuple(hold_reasons),
        "warnings": tuple(warnings),
    }
    return WeeklyUpdateDraft(**fields, review_markdown=_review(fields, snapshot))


_POLISH_SYSTEM = (
    "You edit a short weekly client update for an agency owner. Keep the same meaning and facts. "
    "Output only the note: one plain status sentence, a blank line, exactly two lines that start with '- ', "
    "then the same dashboard line and next call line if present. Do not add, remove or change any number, date, name or link. "
    "Casual, warm and plain. No long dashes, no sign-off, no mention of AI."
)


def _bullet_lines(note: str) -> list[str]:
    return [line for line in note.splitlines() if line.startswith("- ")]


def polish_ok(original: str, polished: str) -> bool:
    """True when a polished note keeps the template's links, digits and two bullets."""
    if not isinstance(polished, str) or not polished.strip() or len(polished) > MAX_NOTE_CHARS:
        return False
    if any(c in polished for c in "‒–—―"):
        return False
    if len(_bullet_lines(polished)) != 2 or polished.lstrip().startswith("- "):
        return False
    if sorted(_URL.findall(polished)) != sorted(_URL.findall(original)):
        return False
    return set(_DIGITS.findall(polished)) <= set(_DIGITS.findall(original))


def _content(result: Any) -> str:
    content = getattr(result, "content", result)
    if isinstance(content, list):
        content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return content.strip() if isinstance(content, str) else ""


async def polish_note(draft: WeeklyUpdateDraft, model: Any | None) -> WeeklyUpdateDraft:
    """Optionally rewrite the note's wording; any failure keeps the deterministic template."""
    if model is None:
        return draft
    try:
        result = await asyncio.wait_for(model.ainvoke([("system", _POLISH_SYSTEM), ("human", draft.note)]), timeout=POLISH_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("weekly update polish failed; keeping the template note", exc_info=True)
        return draft
    text = _content(result)
    if not polish_ok(draft.note, text):
        logger.info("weekly update polish rejected by checks; keeping the template note")
        return draft
    bullets = tuple(line[2:].strip() for line in _bullet_lines(text))
    return replace(draft, note=text, bullets=bullets, polished=True)


def engagement_service():
    """WP1's ``get_engagement_snapshot``, imported lazily; None until the engagement store is installed."""
    try:
        from deerflow.persistence.engagements.service import get_engagement_snapshot
    except ImportError:
        return None
    return get_engagement_snapshot


async def preview_weekly_update(client_id: str, week: int) -> WeeklyUpdateDraft | None:
    """Load the client's engagement snapshot and build the week's draft. Saves and sends nothing.

    Returns None when the engagement store is not installed or the client has no
    record. The caller must already have authorized access to ``client_id``.
    Raises ``ValueError`` when the stored record is for another client or the week is invalid.
    """
    service = engagement_service()
    if service is None:
        return None
    snapshot = service(client_id)
    if inspect.isawaitable(snapshot):
        snapshot = await snapshot
    if snapshot is None:
        return None
    if hasattr(snapshot, "model_dump"):
        snapshot = snapshot.model_dump(mode="json")
    if not isinstance(snapshot, dict) or snapshot.get("client_id") != client_id:
        raise ValueError("Engagement record does not match this client")
    return build_weekly_update(snapshot, week, None)
