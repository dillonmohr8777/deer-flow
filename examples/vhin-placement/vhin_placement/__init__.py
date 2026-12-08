"""VHIN uses the public extension contract and the host's authenticated identity."""

from collections.abc import Mapping
from typing import Any

from deerflow_extension_api import ExtensionRegistry, extension

from vhin_placement.api import Service, build_router
from vhin_placement.tools import build_plugin, host_scopes_tools


@extension(api="0.2.2", name="vhin")
def install(registry: ExtensionRegistry, config: Mapping[str, Any]) -> None:
    service = Service(config)
    registry.service(service)
    registry.routers((build_router(service),))
    # Chat tools, gated to this workspace's listed users and explicitly named assistants.
    # A host that cannot scope them or a config with no named assistant_agents runs without chat tools.
    if hasattr(registry, "plugin") and host_scopes_tools() and service.assistant_agents:
        registry.plugin(build_plugin(service))
