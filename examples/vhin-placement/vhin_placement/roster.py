"""One clean list of everyone the advisor is placing: stage, care needs, next step.

The dashboard roster, the resident summary and the chat tools all read this same view, so the
advisor sees one answer wherever he asks.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from vhin_placement.models import ACTIVE_STAGES, CARE_FIELDS, contacts, missing_info
from vhin_placement.store import records

EASTERN = ZoneInfo("America/New_York")
STAGE_LABELS = {"New": "New lead", "Qualified": "Looking for placement", "Touring": "Touring", "Placed": "Placed"}
MISSING_LABELS = {
    "responsible_contact": "responsible contact",
    "location": "preferred area",
    "budget_cents": "budget",
    "care_needs": "care needs",
    "timing": "move timeline",
    "phone_or_email": "a phone or email",
    "contact_preference": "contact preference",
    "phone": "phone number",
    "email": "email address",
}


def resident_label(referral):
    """The person being placed; older records only carry the family or caller name."""
    return (referral.get("resident_name") or referral.get("name") or "").strip()


def initials(referral):
    return "".join(part[0].upper() + "." for part in resident_label(referral).split()[:3] if part[0].isalnum()) or "Resident"


def first_name_last_initial(referral):
    parts = [part for part in resident_label(referral).split() if part[0].isalnum()]
    if not parts:
        return "Resident"
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0].upper()}."


def effective_contact_status(referral, connection=None, *, suppressed_contacts=None):
    """Honor both the row's own contact_status and shared-contact opt-outs in the suppressed table."""
    if referral.get("contact_status") == "stopped":
        return "stopped"
    if suppressed_contacts is not None:
        if any((kind, value) in suppressed_contacts for kind, value in contacts(referral).items()):
            return "stopped"
    elif connection is not None:
        if any(connection.execute("SELECT 1 FROM suppressed WHERE kind=? AND value=?", (kind, value)).fetchone() for kind, value in contacts(referral).items()):
            return "stopped"
    return referral.get("contact_status", "active")


def is_active(referral, connection=None, *, suppressed_contacts=None):
    return (
        referral.get("status") in ACTIVE_STAGES
        and effective_contact_status(referral, connection, suppressed_contacts=suppressed_contacts) != "stopped"
        and not referral.get("closed_reason")
    )


def when(value):
    moment = datetime.fromisoformat(value).astimezone(EASTERN)
    return f"{moment:%a %b} {moment.day}, {moment.hour % 12 or 12}:{moment:%M} {'AM' if moment.hour < 12 else 'PM'} ET"


def next_step(referral, tours, plans, placements, communities, moment):
    """What the advisor does next for this person, from the records alone."""
    if referral.get("contact_status") == "stopped":
        return "Contact stopped at the family's request. No follow-up."
    if referral.get("closed_reason") and referral["status"] != "Placed":
        return f"Closed: {referral['closed_reason']}"
    if referral["status"] == "Placed":
        placement = next((p for p in placements if p["referral_id"] == referral["id"]), None)
        return f"Placed. Moved in {placement['move_in_date']}; check the day 30 and day 60 fee milestones." if placement else "Placed."
    gaps = missing_info(referral)
    upcoming = sorted((t for t in tours if t["referral_id"] == referral["id"] and datetime.fromisoformat(t["start_at"]) > moment), key=lambda t: t["start_at"])
    if upcoming:
        return f"Tour {when(upcoming[0]['start_at'])} at {communities.get(upcoming[0]['community_id'], 'the community')}. Send the tour sheet ahead."
    plan = next(
        (p for p in reversed(plans) if p["referral_id"] == referral["id"] and p["status"] in ("awaiting_replies", "needs_new_times", "ready_to_book")), None
    )
    if plan:
        return {
            "awaiting_replies": "Tour times are out. Record the replies as they come in.",
            "needs_new_times": "Tour times did not line up. Offer new times.",
            "ready_to_book": "Everyone agreed on a tour time. Book it on the calendar.",
        }[plan["status"]]
    if gaps:
        return "Finish intake: " + ", ".join(MISSING_LABELS.get(gap, gap) for gap in gaps) + "."
    if referral["status"] == "New":
        return "Review the intake and mark qualified."
    if referral["status"] == "Qualified":
        return "Pick up to 3 communities and plan tours."
    return "Follow up after the tour, then confirm the placement at move-in."


def resident_card(referral, tours, plans, placements, communities, moment, *, suppressed_contacts=None):
    contact_status = effective_contact_status(referral, suppressed_contacts=suppressed_contacts)
    effective_ref = {**referral, "contact_status": contact_status}
    active = is_active(effective_ref)
    care = {key: referral.get(key) for key, _ in CARE_FIELDS}
    recorded = [f"{label}: {care[key]}" for key, label in CARE_FIELDS if care[key]]
    return {
        "id": referral["id"],
        "resident": resident_label(referral),
        "initials": initials(referral),
        "family_contact": referral.get("responsible_contact") or (referral["name"] if referral.get("resident_name") else None),
        "stage": referral["status"],
        "stage_label": "Closed"
        if referral.get("closed_reason") and referral["status"] != "Placed"
        else STAGE_LABELS.get(referral["status"], referral["status"]),
        "closed_reason": referral.get("closed_reason"),
        "active": active,
        "attention": referral.get("attention", "routine"),
        "contact_status": contact_status,
        "age": referral.get("resident_age"),
        "area": referral.get("location"),
        "timeline": referral.get("timing"),
        "budget_cents": referral.get("budget_cents"),
        "payment_type": referral.get("payment_type"),
        "care": care,
        "care_summary": "; ".join(recorded) or referral.get("care_needs") or None,
        "care_needs": referral.get("care_needs"),
        "tour_focus": referral.get("tour_focus"),
        "missing_info": missing_info(referral),
        "next_step": (referral.get("next_step") if active else None) or next_step(effective_ref, tours, plans, placements, communities, moment),
        "next_step_source": "advisor" if referral.get("next_step") and active else "records",
        "tour_sheet_path": f"/api/vhin/referrals/{referral['id']}/tour-sheet",
        "tour_sheet_pdf_path": f"/api/vhin/referrals/{referral['id']}/tour-sheet.pdf",
        "version": referral["version"],
    }


def build_roster(connection, moment, only_active=False):
    tours, plans, placements = (records(connection, kind) for kind in ("tour", "tour_plan", "placement"))
    communities = {c["id"]: c["name"] for c in records(connection, "community")}
    suppressed_contacts = {(row[0], row[1]) for row in connection.execute("SELECT kind, value FROM suppressed").fetchall()}
    cards = [resident_card(r, tours, plans, placements, communities, moment, suppressed_contacts=suppressed_contacts) for r in records(connection, "referral")]
    order = {stage: index for index, stage in enumerate(("Touring", "Qualified", "New", "Placed"))}
    cards.sort(key=lambda card: (not card["active"], order.get(card["stage"], 9), card["resident"].casefold()))
    active = [card for card in cards if card["active"]]
    return {
        "residents": active if only_active else cards,
        "active_count": len(active),
        "total_count": len(cards),
        "by_stage": {stage: sum(card["stage"] == stage for card in cards) for stage in ("New", "Qualified", "Touring", "Placed")},
        "closed_count": sum(card["stage_label"] == "Closed" for card in cards),
        "all_tour_sheets_pdf_path": "/api/vhin/tour-sheets.pdf",
    }


def find_residents(connection, moment, query):
    """Match a name, initials or record id. Returns every match so two similar names never get mixed."""
    needle = " ".join(query.split()).casefold()
    if not needle:
        return []
    roster = build_roster(connection, moment)["residents"]
    referrals = {r["id"]: r for r in records(connection, "referral")}

    def names(card):
        referral = referrals[card["id"]]
        return [value.casefold() for value in (card["resident"], referral.get("name"), card["initials"], card["initials"].replace(".", "")) if value]

    exact = [card for card in roster if card["id"] == query.strip() or needle in names(card)]
    if exact:
        return exact
    return [card for card in roster if any(needle in name or all(word in name for word in needle.split()) for name in names(card)[:2])]
