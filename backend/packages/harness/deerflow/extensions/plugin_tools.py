"""Unified plugins participate in the ordinary tool assembly and authorization path."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Mapping
from copy import deepcopy
from types import MappingProxyType

from deerflow_extension_api.auth import ExtensionPrincipal
from deerflow_extension_api.plugins import ToolContext
from jsonschema import Draft202012Validator
from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool, ToolException

from deerflow.config.plugin_settings import defaults
from deerflow.runtime.user_context import (
    PRIVATE_MCP_SESSION_CONTEXT_KEY,
    PRIVATE_MCP_SESSION_MARKER,
    resolve_runtime_user_id,
)

logger = logging.getLogger(__name__)
# Capability marker inspected by workspace-scoped plugins (mixed-version defense):
# v2 enforces session provenance, fail-closed missing identity, agent_receives at dispatch, and no_phi suppression.
SCOPED_PLUGIN_ENFORCEMENT_VERSION = 2


def plugin_settings(source, plugin):
    """Unified plugins use their deployment-owned manifest; no runtime override."""
    return defaults(plugin.settings_contribution())


def validate_schema(schema, *, tool=False):
    try:
        plain = json.loads(json.dumps(schema))
        if plain.get("type") != "object":
            raise ValueError("Plugin schemas must describe objects")

        # No reference resolution or network access during validation.
        def check(value):
            if isinstance(value, dict):
                if any(key in value for key in ("$ref", "$dynamicRef", "$recursiveRef")):
                    raise ValueError("Inline plugin schemas are required")
                for child in value.values():
                    check(child)
            elif isinstance(value, list):
                for child in value:
                    check(child)

        check(plain)
        if tool and {"runtime", "config"} & plain.get("properties", {}).keys():
            raise ValueError("Reserved tool argument")
        Draft202012Validator.check_schema(plain)
    except Exception as exc:
        raise ValueError("Invalid plugin object schema") from exc


def run_scope(context):
    """The host-stamped organization and acting person of an interactive session lead run; (None, None) otherwise.

    PAT, internal/delegated, channel, subagent, bootstrap, and non-interactive runs lack interactive
    browser session provenance (PRIVATE_MCP_SESSION_MARKER) and never receive workspace-scoped plugin tools.
    """
    if (
        not isinstance(context, Mapping)
        or context.get("channel_name")
        or context.get("is_subagent")
        or context.get("is_bootstrap")
        or context.get("is_internal")
        or context.get("non_interactive")
        or context.get(PRIVATE_MCP_SESSION_CONTEXT_KEY) is not PRIVATE_MCP_SESSION_MARKER
    ):
        return None, None
    organization_id, actor_user_id = context.get("organization_id"), context.get("actor_user_id")
    if not (isinstance(organization_id, str) and organization_id and isinstance(actor_user_id, str) and actor_user_id):
        return None, None
    return organization_id, actor_user_id


def plugin_admits(plugin, organization_id, actor_user_id):
    """An unscoped plugin admits every run. A scoped one requires non-empty host identity and explicit True."""
    authorize = getattr(plugin, "authorize", None)
    if authorize is None:
        return True
    if not (isinstance(organization_id, str) and organization_id and isinstance(actor_user_id, str) and actor_user_id):
        return False
    try:
        return authorize(organization_id, actor_user_id) is True
    except Exception as exc:
        logger.warning("Plugin scope check failed closed: %s (%s)", plugin.namespace, type(exc).__name__)
        return False


def plugin_allows_phi(plugin, context):
    """A PHI-bearing plugin is suppressed whenever the host stamped no_phi on the run."""
    if getattr(plugin, "contains_phi", False) is True and isinstance(context, Mapping) and context.get("no_phi") is True:
        return False
    return True


def agent_receives(plugin, agent_name):
    """A scoped plugin that names agents gives its tools to those agents only."""
    names = getattr(plugin, "agent_names", ())
    return getattr(plugin, "authorize", None) is None or not names or (isinstance(agent_name, str) and agent_name in names)


def scoped_plugin_tool_names(loaded, context, agent_name):
    """Tools that pass an agent's own tool allowlist: scoped plugins that accept this run and name this agent."""
    organization_id, actor_user_id = run_scope(context)
    names = []
    for _source, plugin in getattr(loaded, "plugins", ()):
        named = isinstance(agent_name, str) and agent_name in getattr(plugin, "agent_names", ())
        if (
            plugin.tools
            and named
            and getattr(plugin, "authorize", None) is not None
            and plugin_allows_phi(plugin, context)
            and plugin_admits(plugin, organization_id, actor_user_id)
        ):
            names.extend(plugin_tool_name(plugin.namespace, declaration.name) for declaration in plugin.tools)
    return names


def plugin_tool_name(namespace, name):
    digest = hashlib.sha256(f"{namespace}:{name}".encode()).hexdigest()[:12]
    return f"ext_{re.sub('[^a-z0-9_]', '_', namespace)[:20]}_{name[:25]}_{digest}"


def _build_tool(source, plugin, declaration):
    schema = deepcopy(dict(declaration.input_schema))
    validator = Draft202012Validator(schema)

    async def invoke(runtime: ToolRuntime, **payload):
        try:
            settings = await asyncio.to_thread(plugin_settings, source, plugin)
            if settings["enabled"] is not True:
                raise ToolException("Plugin disabled by administrator.")
            if len(json.dumps(payload, allow_nan=False).encode()) > 256 * 1024 or not validator.is_valid(payload):
                raise ToolException("Invalid plugin tool input.")
            context = runtime.context if isinstance(runtime.context, Mapping) else {}
            if not plugin_allows_phi(plugin, context):
                raise ToolException("Plugin unavailable in a no-PHI workspace.")
            organization_id, actor_user_id = run_scope(context)
            if not plugin_admits(plugin, organization_id, actor_user_id) or not agent_receives(plugin, context.get("agent_name")):
                raise ToolException("Plugin unavailable in this workspace.")
            tool_context = ToolContext(
                ExtensionPrincipal(resolve_runtime_user_id(runtime)),
                MappingProxyType(settings),
                context.get("thread_id"),
                actor_user_id=actor_user_id,
                organization_id=organization_id,
                no_phi=context.get("no_phi") is True,
            )
            async with asyncio.timeout(30):
                result = await declaration.handler(MappingProxyType(payload), tool_context)
            encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
            if len(encoded.encode()) > 64 * 1024:
                raise ToolException("Plugin result exceeds 64 KiB.")
            return encoded
        except ToolException:
            raise
        except Exception as exc:
            logger.warning("Plugin tool failed: %s/%s (%s)", plugin.namespace, declaration.name, type(exc).__name__)
            raise ToolException("Plugin tool unavailable or input rejected.") from None

    return StructuredTool(name=plugin_tool_name(plugin.namespace, declaration.name), description=declaration.description, args_schema=schema, coroutine=invoke, handle_tool_error=True)


def build_plugin_tools(loaded, *, groups=None, reserved_names=(), run_context=None):
    tools = []
    names = set(reserved_names)
    organization_id, actor_user_id = run_scope(run_context)
    for source, plugin in loaded.plugins:
        if not plugin.tools:
            continue
        if (
            not plugin_allows_phi(plugin, run_context)
            or not plugin_admits(plugin, organization_id, actor_user_id)
            or not agent_receives(plugin, run_context.get("agent_name") if isinstance(run_context, Mapping) else None)
        ):
            continue  # a workspace-scoped plugin stays out of every other run's and agent's tool list
        try:
            if plugin_settings(source, plugin)["enabled"] is not True:
                continue
        except Exception as exc:
            logger.warning("Plugin policy unavailable: %s (%s)", plugin.namespace, type(exc).__name__)
            continue
        for declaration in plugin.tools:
            if groups is not None and declaration.group not in groups:
                continue
            tool = _build_tool(source, plugin, declaration)
            if tool.name in names:
                raise ValueError(f"Plugin tool name collision: {tool.name}")
            names.add(tool.name)
            tools.append(tool)
    return tools
