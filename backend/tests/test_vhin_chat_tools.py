"""The placement desk chat tools through the real plugin dispatch, all data synthetic."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

# The separately distributed example is not an application dependency.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/vhin-placement"))
from vhin_placement import install  # noqa: E402
from vhin_placement.api import UNCONTRACTED_WARNING  # noqa: E402

from deerflow.extensions.plugin_tools import build_plugin_tools, plugin_tool_name, scoped_plugin_tool_names  # noqa: E402
from deerflow.extensions.registry import ExtensionRegistry  # noqa: E402
from deerflow.runtime.user_context import PRIVATE_MCP_SESSION_CONTEXT_KEY, PRIVATE_MCP_SESSION_MARKER  # noqa: E402

OWNER = {
    "organization_id": "placement",
    "actor_user_id": "owner",
    "user_id": "storage-user",
    "thread_id": "t1",
    "agent_name": "desk-assistant",
    PRIVATE_MCP_SESSION_CONTEXT_KEY: PRIVATE_MCP_SESSION_MARKER,
}
COORDINATOR = {**OWNER, "actor_user_id": "coordinator"}
TOOLS = ("list_residents", "find_resident", "save_resident", "resident_tour_sheets", "list_facilities", "match_facilities", "rate_facility", "set_facility_contract", "save_facility")


@pytest.fixture
def desk(tmp_path):
    config = {"data_dir": str(tmp_path), "organization_id": "placement", "allowed_user_ids": ["owner", "coordinator"], "placement_confirmer_user_ids": ["owner"], "brand_name": "Synthetic Placement", "assistant_agents": ["desk-assistant"]}
    registry = ExtensionRegistry()
    with registry.attributed_to("test"):
        install(registry, config)
    loaded = registry.build()
    service = next(item for entry in loaded.services for item in (entry if isinstance(entry, tuple) else (entry,)) if hasattr(item, "authorizes"))
    asyncio.run(service.start(None))

    def call(name, args, context=OWNER):
        (tool,) = [tool for tool in build_plugin_tools(loaded, run_context=OWNER) if tool.name == plugin_tool_name("vhin", name)]
        graph = StateGraph(MessagesState)
        graph.add_node("tools", ToolNode([tool]))
        graph.add_edge(START, "tools")
        graph.add_edge("tools", END)
        message = asyncio.run(graph.compile().ainvoke({"messages": [AIMessage(content="", tool_calls=[{"id": "c", "name": tool.name, "args": args}])]}, context=context))["messages"][-1]
        return message if message.status == "error" else json.loads(message.content)

    return loaded, call


def test_tools_exist_only_inside_the_configured_workspace(desk):
    loaded, call = desk
    names = [plugin_tool_name("vhin", name) for name in TOOLS]
    assert scoped_plugin_tool_names(loaded, OWNER, "desk-assistant") == names
    assert [tool.name for tool in build_plugin_tools(loaded, run_context=OWNER)] == names
    for context in (
        {**OWNER, "organization_id": "another-client"},
        {**OWNER, "actor_user_id": "unlisted"},
        {**OWNER, "channel_name": "slack"},
        {**OWNER, "is_subagent": True},
        {**OWNER, "is_internal": True},
        {**OWNER, "non_interactive": True},
        {**OWNER, "no_phi": True},
        {k: v for k, v in OWNER.items() if k != PRIVATE_MCP_SESSION_CONTEXT_KEY},
        {**OWNER, PRIVATE_MCP_SESSION_CONTEXT_KEY: True},
        {},
    ):
        assert build_plugin_tools(loaded, run_context=context) == [] and scoped_plugin_tool_names(loaded, context, "desk-assistant") == [], context
        assert call("list_residents", {}, context).status == "error", context
    # The owner running a different agent in the same workspace does not get the desk tools, and dispatch also refuses it.
    other_agent = {**OWNER, "agent_name": "web-research"}
    assert build_plugin_tools(loaded, run_context=other_agent) == [] and scoped_plugin_tool_names(loaded, other_agent, "web-research") == []
    assert call("list_residents", {}, other_agent).status == "error"


def test_a_tour_rating_saves_directly_on_an_uncontracted_home(desk):
    _, call = desk
    missing = call("rate_facility", {"facility": "Synthetic Oaks", "stars": 3})
    assert missing["ok"] is False and "save_facility" in missing["problem"]
    added = call("save_facility", {"name": "Synthetic Oaks", "city": "Brandon", "category": "Adult Family Care Home", "licensed_beds": 5})
    assert added["saved"] is True and added["contract_status"] == "not_contracted" and added["listing"] == "owner_added"
    rated = call("rate_facility", {"facility": "synthetic oaks", "stars": 3, "tour_note": "Clean and friendly"})
    assert rated["saved"] is True and rated["tour_rating_stars"] == 3 and rated["contract_status"] == "not_contracted"
    assert rated["contract_warning"] == UNCONTRACTED_WARNING and "agreement" in rated["note"]
    assert call("rate_facility", {"facility": "Synthetic Oaks", "stars": 4}).status == "error"  # schema keeps 1 to 3
    denied = call("rate_facility", {"facility": "Synthetic Oaks", "stars": 1}, COORDINATOR)
    assert denied["ok"] is False and "owner" in denied["problem"]
    listed = call("list_facilities", {"contract_status": "not_contracted", "category": "family care"})
    assert listed["counts"] == {"contracted": 0, "in_progress": 0, "not_contracted": 1} and listed["facilities"][0]["tour_rating_stars"] == 3
    # Marking contracted from chat is refused (no model self-attestation); requires explicit human dashboard confirmation.
    unsigned = call("set_facility_contract", {"facility": "Synthetic Oaks", "status": "contracted"})
    assert unsigned["ok"] is False and unsigned["saved"] is False and unsigned["requires_human_confirmation"] is True
    attempted = call("set_facility_contract", {"facility": "Synthetic Oaks", "status": "contracted", "agreement_ref": "Signed by the owner on Dec 2"})
    assert attempted["ok"] is False and attempted["saved"] is False and attempted["requires_human_confirmation"] is True
    assert call("list_facilities", {"contract_status": "contracted"})["matching"] == 0
    in_prog = call("set_facility_contract", {"facility": "Synthetic Oaks", "status": "in_progress"})
    assert in_prog["saved"] is True and in_prog["contract_status"] == "in_progress" and in_prog["contract_warning"] == UNCONTRACTED_WARNING
    assert call("list_facilities", {"contract_status": "not_contracted"})["matching"] == 0
    call("save_facility", {"name": "Synthetic Oaks North", "city": "Tampa"})
    assert call("save_facility", {"name": "Synthetic Oaks North", "city": "Tampa", "licensed_beds": 6})["licensed_beds"] == 6  # same name and city updates
    assert call("list_facilities", {})["total_on_desk"] == 2
    assert "More than one community" in call("rate_facility", {"facility": "Oaks", "stars": 2})["problem"]
    match = call("match_facilities", {"city": "Tampa"})
    assert match["matches"][0]["name"] == "Synthetic Oaks North" and match["matches"][0]["contract_warning"] == UNCONTRACTED_WARNING


def test_residents_are_saved_listed_found_and_printed_from_chat(desk):
    _, call = desk
    assert call("list_residents", {}) == {"ok": True, "active_count": 0, "by_stage": {"New": 0, "Qualified": 0, "Touring": 0, "Placed": 0}, "residents": [], "all_tour_sheets_pdf_path": None, "dashboard_path": "/api/vhin/dashboard/"}
    assert "nothing to print" in call("resident_tour_sheets", {})["problem"]
    first = call(
        "save_resident", {"resident_name": "Margaret Thompson", "resident_age": 82, "location": "Valrico", "budget_monthly_dollars": 5200, "timing": "Within 30 days", "mobility": "Uses a walker", "toileting": "Incontinent at night"}
    )
    assert first["saved"] is True and first["stage_label"] == "New lead" and "responsible_contact" in first["missing_info"]
    again = call("save_resident", {"resident_name": "margaret thompson", "memory": "Some memory loss", "next_step": "Tour Friday"})
    assert again["resident_id"] == first["resident_id"] and again["next_step"] == "Tour Friday"  # the same name updates, never duplicates
    other = call("save_resident", {"resident_name": "Margaret Thompson", "confirmed_new_person": True})
    assert other["resident_id"] != first["resident_id"]
    assert "More than one resident" in call("save_resident", {"resident_name": "Margaret Thompson", "eating": "Independent"})["problem"]
    call("save_resident", {"resident_name": "Sam Park", "care_needs": "Private note for the advisor only"})
    assert call("save_resident", {"resident_id": first["resident_id"], "resident_age": 12}).status == "error"  # schema keeps adult ages
    assert "Record not found" in call("save_resident", {"resident_id": "missing", "eating": "Independent"})["problem"]
    roster = call("list_residents", {})
    assert roster["active_count"] == 3 and roster["all_tour_sheets_pdf_path"] == "/api/vhin/tour-sheets.pdf"
    margaret = next(person for person in roster["residents"] if person["resident_id"] == first["resident_id"])
    assert margaret["budget_cents"] == 520000 and "Mobility & transfers: Uses a walker" in margaret["care_summary"] and margaret["next_step"] == "Tour Friday"
    found = call("find_resident", {"query": "Park"})
    assert found["match_count"] == 1 and found["residents"][0]["resident"] == "Sam Park" and found["residents"][0]["next_step"].startswith("Finish intake")
    assert call("find_resident", {"query": "nobody"})["match_count"] == 0
    closed = call("save_resident", {"resident_name": "Sam Park", "closed_reason": "Found a place elsewhere"})
    assert closed["stage_label"] == "Closed" and closed["next_step"] == "Closed: Found a place elsewhere"
    assert call("list_residents", {})["active_count"] == 2
    everyone = call("list_residents", {"include_placed_and_stopped": True})
    assert [person["closed_reason"] for person in everyone["residents"] if person["resident"] == "Sam Park"] == ["Found a place elsewhere"]
    assert call("save_resident", {"resident_name": "Sam Park", "reopen": True})["stage_label"] == "New lead"
    sheets = call("resident_tour_sheets", {})
    assert sheets["sheet_count"] == 3 and sheets["all_in_one_pdf_path"] == "/api/vhin/tour-sheets.pdf?name=initials"
    assert all(sheet["resident"].startswith("Resident ") and sheet["pdf_path"].endswith("tour-sheet.pdf?name=initials") for sheet in sheets["sheets"])
    one = call("resident_tour_sheets", {"resident": "Sam Park", "include_first_name": True})
    assert one["sheet_count"] == 1 and one["sheets"][0]["resident"] == "Sam P." and "Age" in one["sheets"][0]["still_to_confirm"] and one["all_in_one_pdf_path"] is None
    assert "More than one resident" in call("resident_tour_sheets", {"resident": "Margaret Thompson"})["problem"]


def test_a_host_that_cannot_scope_tools_gets_the_desk_without_chat_tools(tmp_path, monkeypatch):
    from deerflow.extensions import plugin_tools

    config = {"data_dir": str(tmp_path), "organization_id": "placement", "allowed_user_ids": ["owner"], "placement_confirmer_user_ids": ["owner"]}
    # Mixed-version host: new extension-api fields exist, but an older harness lacks SCOPED_PLUGIN_ENFORCEMENT_VERSION >= 2.
    monkeypatch.setattr(plugin_tools, "SCOPED_PLUGIN_ENFORCEMENT_VERSION", 0, raising=False)
    registry = ExtensionRegistry()
    with registry.attributed_to("test"):
        install(registry, config)
    loaded = registry.build()
    assert loaded.plugins == () and len(loaded.services) == 1  # routes and service still load; no unscoped tools reach other tenants


def test_empty_assistant_agents_registers_no_chat_tools(tmp_path):
    config = {"data_dir": str(tmp_path), "organization_id": "placement", "allowed_user_ids": ["owner"], "placement_confirmer_user_ids": ["owner"], "assistant_agents": []}
    registry = ExtensionRegistry()
    with registry.attributed_to("test"):
        install(registry, config)
    loaded = registry.build()
    assert loaded.plugins == () and len(loaded.services) == 1


def test_save_facility_refuses_identity_mutation_on_contracted_community(tmp_path):
    from vhin_placement.models import ContractUpdate

    config = {
        "data_dir": str(tmp_path),
        "organization_id": "placement",
        "allowed_user_ids": ["owner"],
        "placement_confirmer_user_ids": ["owner"],
        "assistant_agents": ["desk-assistant"],
    }
    registry = ExtensionRegistry()
    with registry.attributed_to("test"):
        install(registry, config)
    loaded = registry.build()
    service = next(item for entry in loaded.services for item in (entry if isinstance(entry, tuple) else (entry,)) if hasattr(item, "authorizes"))
    asyncio.run(service.start(None))
    from vhin_placement.api import create_record, set_contract
    from vhin_placement.store import put

    store = service.store_for("owner")
    with store.transaction() as conn:
        rec = put(conn, "community", create_record({"name": "Contracted Oaks", "city": "Tampa", "contract_status": "not_contracted"}))
        set_contract(conn, rec, ContractUpdate(status="contracted", agreement_ref="Signed Dec 2", human_confirmed=True), "owner")
    (tool,) = [t for t in build_plugin_tools(loaded, run_context=OWNER) if t.name == plugin_tool_name("vhin", "save_facility")]
    graph = StateGraph(MessagesState)
    graph.add_node("tools", ToolNode([tool]))
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    compiled = graph.compile()
    msg = asyncio.run(
        compiled.ainvoke(
            {"messages": [AIMessage(content="", tool_calls=[{"id": "c1", "name": tool.name, "args": {"facility_id": rec["id"], "name": "Swapped Home"}}])]},
            context=OWNER,
        )
    )["messages"][-1]
    res = json.loads(msg.content)
    assert res["ok"] is False and "contracted" in res["problem"]


def test_services_applies_no_phi_after_inject_authenticated_user_context():
    import inspect

    from app.gateway import services

    src = inspect.getsource(services.start_run)
    inject_idx = src.index("inject_authenticated_user_context(")
    no_phi_idx = src.index("apply_no_phi_policy(")
    assert no_phi_idx > inject_idx, "apply_no_phi_policy must run AFTER inject_authenticated_user_context so no_phi is not scrubbed"
