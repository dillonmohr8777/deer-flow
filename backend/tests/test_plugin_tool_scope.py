"""A workspace-scoped plugin's tools reach only the organization and person it accepts."""

import json

import pytest
from deerflow_extension_api.plugins import ModelTool, PluginContribution
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from deerflow.extensions.plugin_tools import build_plugin_tools, plugin_tool_name, scoped_plugin_tool_names
from deerflow.extensions.registry import ExtensionRegistry

SCHEMA = {"type": "object", "properties": {"note": {"type": "string"}}, "additionalProperties": False}
INSIDE = {"organization_id": "org-a", "actor_user_id": "advisor", "user_id": "storage-user", "thread_id": "t1"}


def install(authorize, calls):
    async def save(payload, context):
        calls.append(context)
        return {"saved": True}

    async def ping(payload, context):
        return {"pong": True}

    registry = ExtensionRegistry()
    with registry.attributed_to("test"):
        registry.plugin(PluginContribution(namespace="desk", title="Desk", enabled=True, tools=(ModelTool("save", "Save a record", SCHEMA, save),), authorize=authorize))
        registry.plugin(PluginContribution(namespace="open", title="Open", enabled=True, tools=(ModelTool("ping", "Ping", SCHEMA, ping),)))
    return registry.build()


def only_org_a(organization_id, actor_user_id):
    return organization_id == "org-a" and actor_user_id == "advisor"


def test_scoped_tools_are_built_and_allowlisted_only_for_the_accepted_run():
    loaded = install(only_org_a, [])
    scoped, unscoped = plugin_tool_name("desk", "save"), plugin_tool_name("open", "ping")
    outside = [
        None,
        {},
        {"organization_id": "org-b", "actor_user_id": "advisor"},
        {"organization_id": "org-a", "actor_user_id": "stranger"},
        {"organization_id": "org-a"},
        {**INSIDE, "channel_name": "slack"},
        {"organization_id": 7, "actor_user_id": "advisor"},
    ]
    for context in outside:
        assert [tool.name for tool in build_plugin_tools(loaded, run_context=context)] == [unscoped], context
        assert scoped_plugin_tool_names(loaded, context) == [], context
    assert [tool.name for tool in build_plugin_tools(loaded)] == [unscoped]  # no run identity, no scoped tools
    assert sorted(tool.name for tool in build_plugin_tools(loaded, run_context=INSIDE)) == sorted([scoped, unscoped])
    assert scoped_plugin_tool_names(loaded, INSIDE) == [scoped]  # an unscoped plugin never rides the allowlist exception


def test_a_scope_check_that_raises_is_a_refusal():
    def broken(organization_id, actor_user_id):
        raise RuntimeError("policy store offline")

    loaded = install(broken, [])
    assert scoped_plugin_tool_names(loaded, INSIDE) == []
    assert [tool.name for tool in build_plugin_tools(loaded, run_context=INSIDE)] == [plugin_tool_name("open", "ping")]
    truthy = install(lambda organization_id, actor_user_id: "yes", [])
    assert scoped_plugin_tool_names(truthy, INSIDE) == []  # only a real True admits


@pytest.mark.asyncio
async def test_dispatch_binds_the_run_identity_and_rechecks_the_scope():
    calls = []
    loaded = install(only_org_a, calls)
    tool = next(tool for tool in build_plugin_tools(loaded, run_context=INSIDE) if tool.name == plugin_tool_name("desk", "save"))
    graph = StateGraph(MessagesState)
    graph.add_node("tools", ToolNode([tool]))
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    agent = graph.compile()

    async def invoke(context):
        return (await agent.ainvoke({"messages": [AIMessage(content="", tool_calls=[{"id": "c", "name": tool.name, "args": {"note": "x"}}])]}, context=context))["messages"][-1]

    saved = await invoke(INSIDE)
    assert json.loads(saved.content) == {"saved": True}
    assert (calls[0].organization_id, calls[0].actor_user_id, calls[0].thread_id) == ("org-a", "advisor", "t1")
    # The same tool object carried into another workspace's run, or a channel run, is refused before the handler.
    for context in ({**INSIDE, "organization_id": "org-b"}, {**INSIDE, "actor_user_id": "stranger"}, {**INSIDE, "channel_name": "slack"}):
        assert (await invoke(context)).status == "error"
    assert len(calls) == 1
