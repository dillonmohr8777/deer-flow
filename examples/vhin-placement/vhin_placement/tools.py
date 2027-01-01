"""Chat tools for the placement desk: the assistant reads and saves the same records as the dashboard.

Every call is gated like the routes: the host-stamped organization must be this workspace's and the
person must be on the allowlist. Stars, contracts and community records stay with the placement
owner. An expected problem (no match, two matches, a missing field) comes back as a plain sentence
so the assistant can say what to fix instead of showing an error.
"""

import asyncio
import dataclasses
from uuid import uuid4

from deerflow_extension_api.plugins import ModelTool, PluginContribution
from fastapi import HTTPException
from pydantic import ValidationError

from vhin_placement import tour_sheet
from vhin_placement.api import (
    community_view,
    create_record,
    recommend,
    save_new_referral,
    set_contract,
    set_rating,
    update_existing_referral,
)
from vhin_placement.models import CARE_FIELDS, Community, CommunityPatch, ContractUpdate, Rating, Referral
from vhin_placement.roster import build_roster, find_residents, is_active
from vhin_placement.store import get, now, put, records

SAVE_CONTROLS = ("resident_id", "budget_monthly_dollars", "confirmed_new_person", "reopen")


class Problem(Exception):
    """Something the advisor can fix; returned to the assistant as a sentence."""


def describe(error):
    if isinstance(error, HTTPException):
        detail = error.detail
        return detail.get("message", str(detail)) if isinstance(detail, dict) else str(detail)
    if isinstance(error, ValidationError):
        return "; ".join(f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}" for issue in error.errors()[:4])
    return str(error)


def facility_row(view):
    return {
        "facility_id": view["id"],
        "name": view["name"],
        "city": view["city"],
        "category": view.get("category"),
        "licensed_beds": view.get("licensed_beds"),
        "miles_from_office": view.get("miles_from_office"),
        "contract_status": view["contract_status"],
        "contract_warning": view["contract_warning"],
        "tour_rating_stars": view["owner_rating"]["stars"],
        "tour_note": view["owner_rating"].get("note") or None,
        "openings": view["availability"]["vacancies"] if view["availability"]["status"] == "verified" else "unknown",
        "listing": view["listing"],
    }


def resolve_facility(connection, wanted):
    wanted = " ".join(str(wanted).split())
    rows = records(connection, "community")
    needle = wanted.casefold()
    matches = [row for row in rows if row["id"] == wanted or row["name"].strip().casefold() == needle]
    if not matches:
        matches = [row for row in rows if needle and needle in row["name"].casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise Problem(
            f"More than one community matches '{wanted}': " + "; ".join(f"{row['name']} ({row['city']})" for row in matches[:6]) + ". Use the exact name."
        )
    raise Problem(f"No community named '{wanted}' is on the desk yet. Add it with save_facility (name and city), then save the rating or contract.")


def resolve_resident(connection, wanted):
    matches = find_residents(connection, now(), str(wanted))
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise Problem(
            f"More than one resident matches '{wanted}': "
            + "; ".join(f"{card['resident']} ({card['stage_label']})" for card in matches[:6])
            + ". Say which one."
        )
    raise Problem(f"No resident matching '{wanted}' is on the desk. Add them with save_resident.")


def build_plugin(service):
    def tool(name, description, properties, work, required=(), owner_only=False):
        async def handler(payload, context):
            if getattr(context, "no_phi", False):
                raise PermissionError("Placement desk tools are disabled in no-PHI runs")
            actor = getattr(context, "actor_user_id", None) or context.principal.user_id
            if not service.authorizes(getattr(context, "organization_id", None), actor):
                raise PermissionError("Placement desk tools are limited to this workspace's listed users")
            if owner_only and actor not in service.confirmers:
                return {"ok": False, "problem": "Only the placement owner's own login can save ratings, contracts and community records."}
            try:
                return await asyncio.to_thread(work, dict(payload), service.store_for(actor))
            except (Problem, HTTPException, ValidationError) as error:
                return {"ok": False, "saved": False, "problem": describe(error)}

        schema = {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}
        return ModelTool(name=name, description=description, input_schema=schema, handler=handler)

    def list_residents(payload, store):
        with store.transaction() as connection:
            roster = build_roster(connection, now(), only_active=payload.get("include_placed_and_stopped") is not True)
        stage = payload.get("stage")
        people = [card for card in roster["residents"] if stage in (None, card["stage"])]
        keep = (
            "resident",
            "stage_label",
            "closed_reason",
            "age",
            "area",
            "timeline",
            "budget_cents",
            "payment_type",
            "care_summary",
            "missing_info",
            "next_step",
            "tour_sheet_pdf_path",
        )
        return {
            "ok": True,
            "active_count": roster["active_count"],
            "by_stage": roster["by_stage"],
            "residents": [{"resident_id": card["id"], **{key: card[key] for key in keep}} for card in people],
            "all_tour_sheets_pdf_path": roster["all_tour_sheets_pdf_path"] if roster["active_count"] else None,
            "dashboard_path": "/api/vhin/dashboard/",
        }

    def find_resident(payload, store):
        with store.transaction() as connection:
            matches = find_residents(connection, now(), payload["query"])
        return {
            "ok": True,
            "match_count": len(matches),
            "residents": [{"resident_id": card["id"], **{k: v for k, v in card.items() if k not in ("id", "version")}} for card in matches[:5]],
        }

    def save_resident(payload, store):
        fields = {key: value for key, value in payload.items() if key not in SAVE_CONTROLS and value is not None}
        if payload.get("budget_monthly_dollars") is not None:
            fields["budget_cents"] = round(payload["budget_monthly_dollars"] * 100)
        if payload.get("reopen") is True:
            fields["closed_reason"] = None

        def operation(connection):
            existing = payload.get("resident_id")
            if not existing and payload.get("resident_name") and payload.get("confirmed_new_person") is not True:
                same = [
                    card
                    for card in find_residents(connection, now(), payload["resident_name"])
                    if card["resident"].casefold() == payload["resident_name"].strip().casefold()
                ]
                if len(same) == 1:
                    existing = same[0]["id"]
                elif same:
                    raise Problem("More than one resident has that name. Pass resident_id for the one to update, or confirmed_new_person for a new person.")
            if existing:
                return update_existing_referral(connection, existing, fields)
            if not payload.get("resident_name"):
                raise Problem("A new resident needs resident_name.")
            return save_new_referral(connection, Referral(**{"name": payload["resident_name"], **fields}).model_dump(mode="json"))

        key = payload.get("resident_id") or "new"
        saved = store.mutate(str(uuid4()), f"referral.chat_save:{key}", payload, operation)
        with store.transaction() as connection:
            card = next(card for card in build_roster(connection, now())["residents"] if card["id"] == saved["id"])
        return {
            "ok": True,
            "saved": True,
            "resident_id": saved["id"],
            "resident": card["resident"],
            "stage_label": card["stage_label"],
            "missing_info": card["missing_info"],
            "next_step": card["next_step"],
        }

    def resident_tour_sheets(payload, store):
        name = "first" if payload.get("include_first_name") is True else "initials"
        with store.transaction() as connection:
            if payload.get("resident"):
                card = resolve_resident(connection, payload["resident"])
                referrals = [get(connection, "referral", card["id"])]
            else:
                referrals = [r for r in records(connection, "referral") if is_active(r, connection)]
        if not referrals:
            raise Problem("No active residents are on the desk yet, so there is nothing to print. Save them with save_resident first.")
        sheets = []
        for referral in referrals:
            values = tour_sheet.sheet_values(referral, service.brand, now(), include_first_name=name == "first")
            blanks = [label for label, value in (*values["kpis"], *values["care"]) if value == tour_sheet.UNKNOWN] + (
                [] if referral.get("resident_age") else ["Age"]
            )
            base = f"/api/vhin/referrals/{referral['id']}/tour-sheet"
            sheets.append({"resident": values["title"], "pdf_path": f"{base}.pdf?name={name}", "page_path": f"{base}?name={name}", "still_to_confirm": blanks})
        return {
            "ok": True,
            "sheet_count": len(sheets),
            "sheets": sheets,
            "all_in_one_pdf_path": f"/api/vhin/tour-sheets.pdf?name={name}" if not payload.get("resident") else None,
            "contents": "Age, timeline, budget, payer, preferred area and daily care only. No contact details, private notes, past tours or other communities.",
            "how_to_share": "Give the advisor each link as a clickable markdown link. The advisor downloads the PDF and sends it; nothing is sent from here.",
        }

    def list_facilities(payload, store):
        with store.transaction() as connection:
            views = [community_view(row) for row in records(connection, "community")]
        counts = {status: sum(view["contract_status"] == status for view in views) for status in ("contracted", "in_progress", "not_contracted")}
        wanted, category, city, search = (str(payload.get(key) or "").casefold().strip() for key in ("contract_status", "category", "city", "search"))
        rows = [
            view
            for view in views
            if wanted in ("", "all", view["contract_status"])
            and category in (view.get("category") or "").casefold()
            and city in view["city"].casefold()
            and search in f"{view['name']} {view['city']} {view.get('address') or ''}".casefold()
        ]
        rows.sort(
            key=lambda view: (
                view["contract_status"] != "contracted",
                view.get("miles_from_office") if view.get("miles_from_office") is not None else 1e9,
                view["name"].casefold(),
            )
        )
        limit = payload.get("limit") or 25
        return {
            "ok": True,
            "total_on_desk": len(views),
            "counts": counts,
            "matching": len(rows),
            "showing": min(limit, len(rows)),
            "facilities": [facility_row(view) for view in rows[:limit]],
            "dashboard_path": "/api/vhin/dashboard/",
        }

    def match_facilities(payload, store):
        with store.transaction() as connection:
            result = recommend(
                records(connection, "community"),
                city=payload.get("city"),
                services=payload.get("services") or (),
                category=payload.get("category"),
                max_miles=payload.get("max_miles"),
            )
        return {
            "ok": True,
            "fit_count": result["fit_count"],
            "matches": [{**facility_row(view), "why": view["why"], "checks_needed": view["checks_needed"]} for view in result["recommendations"]],
            "rule": "Fit decides who appears. Show contract_warning word for word on any uncontracted match. Never cite public review ratings.",
        }

    def rate_facility(payload, store):
        rating = Rating(stars=payload["stars"], note=payload.get("tour_note") or "")

        def operation(connection):
            return set_rating(connection, resolve_facility(connection, payload["facility"]), rating.stars, rating.note, store.user_id)

        saved = store.mutate(str(uuid4()), "community.rating:chat", payload, operation)
        return {"ok": True, "saved": True, **facility_row(saved), "note": "Saved. No contract or agreement reference is needed to keep a tour rating."}

    def set_facility_contract(payload, store):
        status, note = payload["status"], " ".join(str(payload.get("agreement_ref") or "").split())
        if status == "contracted":
            with store.transaction() as connection:
                target = resolve_facility(connection, payload["facility"])
            return {
                "ok": False,
                "saved": False,
                "requires_human_confirmation": True,
                "facility_id": target["id"],
                "facility": target["name"],
                "proposed_agreement_ref": note or None,
                "dashboard_path": "/api/vhin/dashboard/",
                "problem": (
                    "Marking a community contracted removes the uncontracted warning and requires explicit human confirmation "
                    "on the Placement Desk dashboard (/api/vhin/dashboard/). Chat can record in_progress or not_contracted, "
                    "or prepare the agreement note for you to confirm on the desk."
                ),
            }
        update = ContractUpdate(status=status, agreement_ref=note or None, human_confirmed=True)

        def operation(connection):
            return set_contract(connection, resolve_facility(connection, payload["facility"]), update, store.user_id)

        saved = store.mutate(str(uuid4()), "community.contract:chat", payload, operation)
        return {"ok": True, "saved": True, **facility_row(saved)}

    def save_facility(payload, store):
        details = {key: value for key, value in payload.items() if key != "facility_id" and value is not None}

        def operation(connection):
            rows = records(connection, "community")
            current = next((row for row in rows if row["id"] == payload.get("facility_id")), None)
            if current is None and not payload.get("facility_id"):
                same = [
                    row
                    for row in rows
                    if row["name"].strip().casefold() == str(payload.get("name") or "").strip().casefold()
                    and row["city"].strip().casefold() == str(payload.get("city") or "").strip().casefold()
                ]
                if len(same) > 1:
                    raise Problem("More than one community has that name and city. Pass facility_id for the one to update.")
                current = same[0] if same else None
            if current is not None:
                patch_data = CommunityPatch(**details).model_dump(mode="json", exclude_unset=True)
                if current.get("contract_status") == "contracted":
                    identity_keys = {"name", "city", "address", "license_number"}
                    changed_identity = [k for k in identity_keys if k in patch_data and patch_data[k] != current.get(k)]
                    if changed_identity:
                        raise Problem(
                            "Cannot alter identity fields ("
                            + ", ".join(sorted(changed_identity))
                            + ") on a contracted community from chat. Update it on the Placement Desk dashboard."
                        )
                return community_view(put(connection, "community", {**current, **patch_data}))
            if payload.get("facility_id"):
                raise Problem("No community has that facility_id.")
            if not payload.get("name") or not payload.get("city"):
                raise Problem("A new community needs its name and city.")
            return community_view(
                put(
                    connection,
                    "community",
                    create_record(
                        {
                            **Community(**details).model_dump(mode="json"),
                            "contract_status": "not_contracted",
                            "listing_source": "owner_added",
                            "created_by": store.user_id,
                        }
                    ),
                )
            )

        saved = store.mutate(str(uuid4()), "community.chat_save", payload, operation)
        return {"ok": True, "saved": True, **facility_row(saved)}

    text = {"type": "string", "minLength": 1, "maxLength": 200}
    long_text = {"type": "string", "minLength": 1, "maxLength": 2000}
    care = {key: {**text, "description": f"{label}, in the advisor's words"} for key, label in CARE_FIELDS}
    facility = {**text, "description": "Community name (or its facility_id)"}
    tools = (
        tool(
            "list_residents",
            "List the advisor's residents on the placement desk: each person's stage, care needs and next step, with a tour sheet link. "
            "Use for 'show me all my active residents looking for placement'.",
            {"stage": {"type": "string", "enum": ["New", "Qualified", "Touring", "Placed"]}, "include_placed_and_stopped": {"type": "boolean"}},
            list_residents,
        ),
        tool(
            "find_resident",
            "Find one resident's full summary by name or initials, for example before a tour.",
            {"query": text},
            find_resident,
            required=("query",),
        ),
        tool(
            "save_resident",
            "Save a new resident to the placement desk, or update one (pass resident_id, or the same resident_name). "
            "Record only what the advisor said. Returns what is still missing.",
            {
                "resident_id": text,
                "resident_name": {**text, "description": "The person being placed"},
                "confirmed_new_person": {"type": "boolean", "description": "True only when the advisor confirms this is a different person with the same name"},
                "responsible_contact": {**text, "description": "Family member or decision maker and relationship"},
                "phone": {"type": "string", "maxLength": 40},
                "email": {"type": "string", "maxLength": 254},
                "contact_preference": {"type": "string", "enum": ["email", "phone", "none"]},
                "location": {**text, "description": "Preferred area, city or region only"},
                "budget_monthly_dollars": {"type": "number", "minimum": 1, "maximum": 1000000},
                "timing": {**text, "description": "Move timeline"},
                "care_needs": {**long_text, "description": "Private summary for the advisor; never printed on a tour sheet"},
                "resident_age": {"type": "integer", "minimum": 18, "maximum": 120},
                "payment_type": {**text, "description": "Private pay, LTC insurance, Medicaid, VA Aid and Attendance, other"},
                **care,
                "tour_focus": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 400,
                    "description": "What the community should know or show on the tour; printed on the tour sheet",
                },
                "next_step": {"type": "string", "minLength": 1, "maxLength": 300},
                "closed_reason": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 300,
                    "description": "The search ended without a placement here; takes them off the active list",
                },
                "reopen": {"type": "boolean", "description": "True puts a closed resident back on the active list"},
                "attention": {"type": "string", "enum": ["routine", "urgent", "human_request"]},
            },
            save_resident,
        ),
        tool(
            "resident_tour_sheets",
            "Get the branded one-page resident tour sheet as a PDF link, for one resident or for every active resident. Built from the desk records.",
            {
                "resident": {**text, "description": "Name or initials; leave out for all active residents"},
                "include_first_name": {"type": "boolean", "description": "Default false: initials only"},
            },
            resident_tour_sheets,
        ),
        tool(
            "list_facilities",
            "List communities on the placement desk master list with contract status, "
            "so the advisor can see which are contracted and which still need a signed agreement. "
            "Filter by status, category (for example family care home), city or name.",
            {
                "contract_status": {"type": "string", "enum": ["all", "contracted", "in_progress", "not_contracted"]},
                "category": text,
                "city": text,
                "search": text,
                "limit": {"type": "integer", "minimum": 1, "maximum": 60},
            },
            list_facilities,
        ),
        tool(
            "match_facilities",
            "Top 3 communities that fit a family by city, services, category and distance, each with its contract status and the advisor's own tour rating.",
            {
                "city": text,
                "services": {"type": "array", "items": text, "maxItems": 10},
                "category": text,
                "max_miles": {"type": "number", "minimum": 0, "maximum": 500},
            },
            match_facilities,
        ),
        tool(
            "rate_facility",
            "Save the placement owner's private 1 to 3 star tour rating and note on any community, contracted or not. "
            "Saves directly; never ask for a contract, agreement reference or form field first.",
            {"facility": facility, "stars": {"type": "integer", "minimum": 1, "maximum": 3}, "tour_note": {"type": "string", "maxLength": 500}},
            rate_facility,
            required=("facility", "stars"),
            owner_only=True,
        ),
        tool(
            "set_facility_contract",
            "Record where a community's placement agreement stands: contracted, in_progress or not_contracted.",
            {
                "facility": facility,
                "status": {"type": "string", "enum": ["not_contracted", "in_progress", "contracted"]},
                "agreement_ref": {**text, "description": "Needed for contracted: who signed and when, in the advisor's words. Never invent it."},
            },
            set_facility_contract,
            required=("facility", "status"),
            owner_only=True,
        ),
        tool(
            "save_facility",
            "Add a community the advisor knows (for example a family care home or a new opening) or correct an existing one. A new one needs name and city.",
            {
                "facility_id": text,
                "name": text,
                "city": text,
                "category": {**text, "description": "For example Assisted Living Facility, Adult Family Care Home, Memory Care"},
                "services": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 100}, "maxItems": 50},
                "licensed_beds": {"type": "integer", "minimum": 0, "maximum": 10000},
                "miles_from_office": {"type": "number", "minimum": 0, "maximum": 500},
                "address": {"type": "string", "minLength": 1, "maxLength": 300},
                "license_number": {"type": "string", "minLength": 1, "maxLength": 60},
                "contact_name": text,
                "contact_email": {"type": "string", "maxLength": 254},
                "contact_phone": {"type": "string", "maxLength": 40},
                "notes": {"type": "string", "minLength": 1, "maxLength": 1000},
            },
            save_facility,
            owner_only=True,
        ),
    )
    plugin = {
        "namespace": "vhin",
        "title": "Placement desk",
        "description": "Residents, tour sheets, communities, ratings and contracts for the placement workspace.",
        "enabled": True,
        "tools": tools,
    }
    return PluginContribution(**plugin, authorize=service.authorizes, agent_names=service.assistant_agents, contains_phi=True)


def host_scopes_tools():
    """True only when both extension API and enforcing harness support scoped, session-bound, no-PHI-aware tools."""
    if not ({"authorize", "agent_names", "contains_phi"} <= {field.name for field in dataclasses.fields(PluginContribution)}):
        return False
    try:
        from deerflow.extensions import plugin_tools
    except ImportError:
        return False
    return getattr(plugin_tools, "SCOPED_PLUGIN_ENFORCEMENT_VERSION", 0) >= 2
