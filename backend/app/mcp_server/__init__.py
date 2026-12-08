"""Momo as a read-only MCP server (account managers bring their own AI).

``mount_momo_mcp(app)`` mounts the server on the gateway at ``/api/momo-mcp``
(streamable HTTP, personal access token auth). ``python -m app.mcp_server``
runs a local stdio bridge to that endpoint for clients that only speak stdio.
"""

from app.mcp_server.server import MOMO_MCP_PATH, TOOL_NAMES, build_momo_mcp, mount_momo_mcp

__all__ = ["MOMO_MCP_PATH", "TOOL_NAMES", "build_momo_mcp", "mount_momo_mcp"]
