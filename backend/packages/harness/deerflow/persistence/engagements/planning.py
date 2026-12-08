"""Pure engagement logic: kickoff questions, promise derivation, the week plan
and the plan-versus-contract check.

Everything here is deterministic and works on plain snapshot dicts (the
``EngagementSnapshot`` JSON shape). The optional model-assisted variants live
in ``service.py`` and always fall back to these functions.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from deerflow.persistence.engagements.schema import MAX_WEEKS

MIN_DEFAULT_WEEKS = 4
MAX_QUESTIONS = 40
MAX_COMMITMENTS = 40

_STOPWORDS = frozenset({"the", "and", "for", "with", "our", "your", "their", "this", "that", "from", "into", "will", "each", "every", "all", "any", "per", "via", "about"})
_LABEL_RE = re.compile(r"^(?:promise|promised|commitment|committed|action item)s?\s*[:\-]\s*(?P<text>.+)$", re.IGNORECASE)
_WE_WILL_RE = re.compile(r"^(?:we will|we'll|we commit to|we promise to)\b", re.IGNORECASE)
_ACTION_HEADER_RE = re.compile(r"^(?:action items?|commitments|promises)\s*:\s*$", re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_WEEK_RE = re.compile(r"\bweek\s+(\d{1,2})\b", re.IGNORECASE)


def short_hash(text: str, length: int = 10) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in _STOPWORDS}


def text_overlap(a: str, b: str) -> float:
    """Share of the smaller token set found in the other (0..1)."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _text_key(value: Any) -> str | None:
    """A usable lookup key: a non-empty string, else ``None`` (never an unhashable or blank value)."""
    return value if isinstance(value, str) and value else None


def _deliverables(snapshot: dict) -> list[dict]:
    return list((snapshot.get("signed_scope") or {}).get("deliverables") or [])


# ---------------------------------------------------------------------------
# Kickoff question list
# ---------------------------------------------------------------------------


def _due_phrase(deliverable: dict) -> str:
    """Plain-words due date; tolerates a missing or non-text cadence and a missing due week."""
    cadence = deliverable.get("cadence")
    phrases = {"weekly": "every week", "monthly": "every month"}
    if isinstance(cadence, str) and cadence in phrases:
        return phrases[cadence]
    due = deliverable.get("due_week")
    return f"by week {due if isinstance(due, int) and due >= 1 else 1}"


def propose_kickoff_questions(snapshot: dict, client_name: str) -> list[dict]:
    """A client-specific kickoff question list built from the signed scope and kickoff record."""
    name = client_name.strip() or "the client"
    kickoff = snapshot.get("kickoff") or {}
    questions: list[tuple[str, str]] = []
    objective = (kickoff.get("objective") or "").strip()
    if objective:
        questions.append(("q-objective", f"The goal we heard is: {objective}. How will {name} measure it, and what result would count as a win?"))
    else:
        questions.append(("q-objective", f"What result would make this engagement a clear win for {name}, and how will you measure it?"))
    for d in _deliverables(snapshot):
        questions.append((f"q-deliv-{d['id']}"[:64], f"For {d['title']} (clause {d['clause']}, due {_due_phrase(d)}): who on the {name} side signs off, and what do you need to give us first?"))
    events = [e for e in kickoff.get("expected_lead_events") or [] if e.strip()]
    if events:
        questions.append(("q-leads", f"We plan to count these as leads for {name}: {', '.join(events)}. Is anything missing or counted wrong?"))
    else:
        questions.append(("q-leads", f"What counts as a lead for {name} (form fill, phone call, booked appointment), and where do those leads land today?"))
    questions.append(("q-access", f"Which accounts do we need access to (ads, analytics, website, CRM), and who at {name} can grant it?"))
    for dep in kickoff.get("dependencies") or []:
        questions.append((f"q-dep-{short_hash(_normalize(dep), 8)}", f"Dependency noted: {dep}. Who owns it, and when will it be ready?"))
    for req in kickoff.get("out_of_scope_requests") or []:
        questions.append((f"q-oos-{short_hash(_normalize(req), 8)}", f"You asked about: {req}. It is outside the signed scope. Should we quote it separately or park it?"))
    questions.append(("q-approvals", f"Who approves copy, creative and budget changes for {name}, and how fast can they turn approvals around?"))
    questions.append(("q-reporting", "Who should get the weekly update and the monthly report, and what day and time work best for the monthly call?"))
    return [{"id": qid, "text": text[:600], "answer": None} for qid, text in questions[:MAX_QUESTIONS]]


def merge_questions(existing: list[dict], proposed: list[dict]) -> list[dict]:
    """Keep every answered question and existing answers; add new questions after them."""
    by_id = {q["id"]: q for q in existing}
    merged: list[dict] = [q for q in existing if q.get("answer")]
    seen = {q["id"] for q in merged}
    for q in proposed:
        if q["id"] in seen:
            continue
        prior = by_id.get(q["id"])
        merged.append({**q, "answer": prior.get("answer") if prior else None})
        seen.add(q["id"])
    return merged[:MAX_QUESTIONS]


# ---------------------------------------------------------------------------
# Promises
# ---------------------------------------------------------------------------


def occurrences(deliverable: dict, weeks: int) -> list[int]:
    due = int(deliverable.get("due_week") or 1)
    cadence = deliverable.get("cadence") or "once"
    if cadence == "once":
        return [due] if due <= weeks else []
    step = 1 if cadence == "weekly" else 4
    return list(range(due, weeks + 1, step))


def contract_promise_id(deliverable: dict, week: int) -> str:
    if (deliverable.get("cadence") or "once") == "once":
        return f"c-{deliverable['id']}"
    return f"c-{deliverable['id']}-w{week}"


def default_weeks(snapshot: dict, extra_weeks: Iterable[int] = ()) -> int:
    weeks = [MIN_DEFAULT_WEEKS, *(int(d.get("due_week") or 1) for d in _deliverables(snapshot)), *extra_weeks]
    return max(1, min(MAX_WEEKS, max(weeks)))


def parse_week(text: str) -> int | None:
    match = _WEEK_RE.search(text)
    if match and 1 <= int(match.group(1)) <= MAX_WEEKS:
        return int(match.group(1))
    return None


def match_deliverable(text: str, deliverables: list[dict]) -> dict | None:
    """Best signed deliverable a commitment refers to, by id or title overlap."""
    lowered = text.lower()
    best, best_score = None, 0.0
    for d in deliverables:
        if re.search(rf"\b{re.escape(d['id'].lower())}\b", lowered):
            return d
        score = text_overlap(text, d["title"])
        if score > best_score:
            best, best_score = d, score
    return best if best_score >= 0.6 else None


def extract_commitments(notes: str) -> list[str]:
    """Deterministic commitment lines from kickoff notes.

    Picks up ``Promise:``/``Commitment:``/``Action item:`` labels, lines that
    start with "We will"/"We'll", and bullets under an ``Action items:`` header
    (the shape the Fireflies import writes).
    """
    found: list[str] = []
    in_block = False
    for raw in notes.splitlines():
        line = raw.strip()
        if not line:
            in_block = False
            continue
        if _ACTION_HEADER_RE.match(line):
            in_block = True
            continue
        bullet = _BULLET_RE.match(line)
        body = line[bullet.end() :].strip() if bullet else line
        labelled = _LABEL_RE.match(body)
        if labelled:
            found.append(labelled.group("text").strip())
        elif _WE_WILL_RE.match(body):
            found.append(body)
        elif in_block and bullet:
            found.append(body)
        else:
            in_block = in_block and bool(bullet)
    unique: list[str] = []
    seen: set[str] = set()
    for text in found:
        key = _normalize(text)
        if key and key not in seen:
            seen.add(key)
            unique.append(text[:1000])
    return unique[:MAX_COMMITMENTS]


def kickoff_promise(text: str, deliverables: list[dict], *, week: int | None = None, deliverable_id: str | None = None) -> dict:
    by_id = {d["id"]: d for d in deliverables}
    target = by_id.get(deliverable_id) if deliverable_id else None
    if target is None:
        target = match_deliverable(text, deliverables)
    resolved_week = week if isinstance(week, int) and 1 <= week <= MAX_WEEKS else (parse_week(text) or 1)
    return {
        "id": f"k-{short_hash(_normalize(text))}",
        "text": text.strip()[:1000],
        "source": "kickoff",
        "clause_ref": target["clause"] if target else None,
        "week": resolved_week,
        "status": "open",
        "evidence": None,
        "deliverable_id": target["id"] if target else None,
    }


def derive_promises(snapshot: dict, commitments: list[dict], *, weeks: int | None = None) -> list[dict]:
    """Contract promises (one per deliverable occurrence) plus kickoff commitments.

    Existing status and evidence are preserved by promise id. Open promises
    whose deliverable left the scope are dropped; ones already marked kept,
    at risk or missed stay as history.
    """
    deliverables = _deliverables(snapshot)
    existing = {p["id"]: p for p in snapshot.get("promises") or []}
    kickoff_new = [kickoff_promise(c["text"], deliverables, week=c.get("week"), deliverable_id=c.get("deliverable_id")) for c in commitments if (c.get("text") or "").strip()]
    horizon = weeks or default_weeks(snapshot, (p["week"] for p in kickoff_new))
    derived: list[dict] = []
    for d in deliverables:
        for week in occurrences(d, horizon):
            title = d["title"] if (d.get("cadence") or "once") == "once" else f"{d['title']} (week {week})"
            derived.append({"id": contract_promise_id(d, week), "text": title, "source": "contract", "clause_ref": d["clause"], "week": week, "status": "open", "evidence": None, "deliverable_id": d["id"]})
    for p in existing.values():
        if p.get("source") == "kickoff":
            derived.append(dict(p))
    derived.extend(kickoff_new)
    result: list[dict] = []
    seen: set[str] = set()
    for p in derived:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        prior = existing.get(p["id"])
        if prior is not None:
            p = {**p, "status": prior.get("status", "open"), "evidence": prior.get("evidence")}
        result.append(p)
    derived_ids = {p["id"] for p in result}
    for p in existing.values():
        if p["id"] not in derived_ids and p.get("status") != "open":
            result.append(dict(p))
    return result


# ---------------------------------------------------------------------------
# Week plan
# ---------------------------------------------------------------------------


def promise_deliverable(promise: dict, deliverables: list[dict]) -> dict | None:
    """The signed deliverable a promise belongs to, never guessed from a shared clause.

    Uses the stored ``deliverable_id``. Older records without it fall back to the
    contract promise id (``c-<id>`` / ``c-<id>-w<n>``), and for kickoff promises to
    the clause only when exactly one deliverable sits under it.
    """
    by_id = {d["id"]: d for d in deliverables}
    stored = _text_key(promise.get("deliverable_id"))
    if stored is not None:
        return by_id.get(stored)
    if promise.get("source") == "contract":
        pid = promise.get("id")
        for d in deliverables:
            if pid == contract_promise_id(d, 1) or any(pid == contract_promise_id(d, w) for w in range(1, MAX_WEEKS + 1)):
                return d
        return None
    clause = _text_key(promise.get("clause_ref"))
    same_clause = [d for d in deliverables if clause and d["clause"] == clause]
    return same_clause[0] if len(same_clause) == 1 else None


def build_week_plan(snapshot: dict, start: date, *, weeks: int | None = None) -> list[dict]:
    """Week-by-week plan: every item is a signed deliverable with its promise ids."""
    deliverables = _deliverables(snapshot)
    promises = snapshot.get("promises") or []
    horizon = weeks or default_weeks(snapshot, (p.get("week", 1) for p in promises))
    plan: dict[int, dict[str, dict]] = {w: {} for w in range(1, horizon + 1)}
    for d in deliverables:
        for week in occurrences(d, horizon):
            plan[week][d["id"]] = {"deliverable_id": d["id"], "title": d["title"], "promise_ids": []}
    for p in promises:
        d = promise_deliverable(p, deliverables)
        if d is None:
            continue  # untied kickoff promises are flagged by the plan check, never planned
        if p.get("source") == "contract":
            week = p.get("week", 1)
        else:
            weeks_for = occurrences(d, horizon)
            if not weeks_for:
                continue
            week = next((w for w in weeks_for if w >= p.get("week", 1)), weeks_for[-1])
        item = plan.get(week, {}).get(d["id"])
        if item is not None and p["id"] not in item["promise_ids"]:
            item["promise_ids"].append(p["id"])
    return [{"week": w, "starts_on": (start + timedelta(days=7 * (w - 1))).isoformat(), "items": list(items.values())} for w, items in plan.items()]


# ---------------------------------------------------------------------------
# Plan versus contract
# ---------------------------------------------------------------------------

BLOCKING_FLAGS = frozenset({"scope_unsigned", "unscoped_item", "promise_without_clause", "unknown_promise", "matches_out_of_scope_request"})


def check_plan_against_contract(snapshot: dict, proposed_items: list[dict] | None = None) -> dict[str, Any]:
    """Flag planned or proposed work that the signed contract does not cover.

    Blocking flags: the scope is not signed, a planned or proposed item is not
    tied to a signed deliverable, a promise has no contract clause, a plan item
    points at an unknown promise, or a proposed item looks like a request the
    kickoff recorded as out of scope. Review flags: each out-of-scope request,
    and signed deliverables the plan never schedules.
    """
    scope = snapshot.get("signed_scope") or {}
    kickoff = snapshot.get("kickoff") or {}
    deliverables = {d["id"]: d for d in scope.get("deliverables") or []}
    promises = {p["id"]: p for p in snapshot.get("promises") or []}
    flags: list[dict] = []

    def flag(kind: str, ref: str | None, detail: str, **extra: Any) -> None:
        entry = {"kind": kind, "severity": "block" if kind in BLOCKING_FLAGS else "review", "ref": ref, "detail": detail, **extra}
        if entry not in flags:
            flags.append(entry)

    if not scope.get("signed"):
        flag("scope_unsigned", scope.get("reference") or None, "The scope is not marked signed, so nothing in the plan is contracted yet.")
    planned: set[str] = set()
    checked = 0
    for week in snapshot.get("week_plan") or []:
        for item in week.get("items") or []:
            checked += 1
            item_did = _text_key(item.get("deliverable_id"))
            planned.add(item_did)
            d = deliverables.get(item_did) if item_did else None
            if d is None:
                flag("unscoped_item", f"week {week.get('week')}: {item.get('title')}", "Planned item is not tied to a signed contract clause.", source="week_plan")
            for pid in item.get("promise_ids") or []:
                p = promises.get(pid)
                if p is None:
                    flag("unknown_promise", pid, "Plan item points at a promise that is not on record.", source="week_plan")
                elif not p.get("clause_ref"):
                    flag("promise_without_clause", pid, f"Promise is not tied to a contract clause: {p.get('text')}")
    for p in promises.values():
        if not p.get("clause_ref"):
            flag("promise_without_clause", p["id"], f"Promise is not tied to a contract clause: {p.get('text')}")
    out_of_scope = [r for r in kickoff.get("out_of_scope_requests") or [] if r.strip()]
    for item in proposed_items or []:
        checked += 1
        title = str(item.get("title") or "").strip() or "(untitled)"
        proposed_did = _text_key(item.get("deliverable_id"))
        if proposed_did not in deliverables:
            best = None if proposed_did else match_deliverable(title, list(deliverables.values()))
            hint = f" Closest signed deliverable: {best['id']} (clause {best['clause']})." if best else ""
            flag("unscoped_item", title, f"Proposed item is not tied to a signed contract clause.{hint}", source="proposed")
        for req in out_of_scope:
            if text_overlap(title, req) >= 0.6:
                flag("matches_out_of_scope_request", title, f"Looks like a request the kickoff recorded as out of scope: {req}", source="proposed")
    for req in out_of_scope:
        flag("out_of_scope_request", req, "Requested at kickoff but not in the signed scope. Needs a separate quote or a clear no.")
    if snapshot.get("week_plan"):
        for did, d in deliverables.items():
            if did not in planned:
                flag("deliverable_not_planned", did, f"Signed deliverable is not scheduled in the plan: {d['title']} (clause {d['clause']}).")
    return {
        "client_id": snapshot.get("client_id"),
        "ok": not any(f["severity"] == "block" for f in flags),
        "checked_items": checked,
        "flags": flags,
    }


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
