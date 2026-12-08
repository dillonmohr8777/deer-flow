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
    # Chat tools, gated to this workspace's listed users and named assistants. A host that cannot
    # scope them (or has no plugin registry) runs the desk without chat tools rather than expose them.
    if hasattr(registry, "plugin") and host_scopes_tools():
        registry.plugin(build_plugin(service))
