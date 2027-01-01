"""Local stdio bridge to a Momo MCP endpoint.

For MCP clients that only start local processes. It holds no Momo logic: it
forwards MCP messages between stdio and the streamable HTTP endpoint, sending
your personal access token as a bearer header, so the server still enforces
every scope and limit.

    MOMO_MCP_URL=https://momo.example.com/api/momo-mcp \\
    MOMO_MCP_TOKEN=dfp_... \\
    python -m app.mcp_server

The token is read from the environment only (never a command-line argument,
so it does not show up in process listings).
"""

from __future__ import annotations

import os
import sys

import anyio
from mcp.client.streamable_http import streamablehttp_client
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage


def read_settings(environ: dict[str, str] | None = None) -> tuple[str, str]:
    env = os.environ if environ is None else environ
    url = (env.get("MOMO_MCP_URL") or "").strip()
    token = (env.get("MOMO_MCP_TOKEN") or "").strip()
    if not url or not token:
        raise SystemExit("Set MOMO_MCP_URL (for example https://momo.example.com/api/momo-mcp) and MOMO_MCP_TOKEN (your dfp_ personal access token).")
    if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise SystemExit("MOMO_MCP_URL must be https (plain http is only allowed for localhost).")
    return url, token


async def _pump(source, sink, cancel_scope) -> None:
    try:
        async for message in source:
            if isinstance(message, SessionMessage):
                await sink.send(message)
            else:  # transport errors are reported, not forwarded as protocol messages
                print(f"momo-mcp bridge: {type(message).__name__}", file=sys.stderr)
    finally:
        cancel_scope.cancel()


async def run_bridge(url: str, token: str) -> None:
    async with streamablehttp_client(url, headers={"Authorization": f"Bearer {token}"}) as (http_read, http_write, _session_id):
        async with stdio_server() as (stdio_read, stdio_write):
            async with anyio.create_task_group() as group:
                group.start_soon(_pump, stdio_read, http_write, group.cancel_scope)
                group.start_soon(_pump, http_read, stdio_write, group.cancel_scope)


def main() -> None:
    url, token = read_settings()
    anyio.run(run_bridge, url, token)


if __name__ == "__main__":
    main()
