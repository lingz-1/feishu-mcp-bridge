"""Trusted LOCAL stdio MCP for Feishu user-account data.

No network listener is started. Do not route through an anonymous public proxy.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from bridge.config import load_config
from bridge.feishu import FeishuError
from bridge.registered_tools import install_read_tools
from bridge.user_reader import make_reader


def main():
    config = load_config()
    if not config.enabled:
        raise SystemExit("Set FEISHU_ENABLED=true only in this trusted local environment.")
    reader = make_reader(config)
    mcp = MCPServer("Feishu Knowledge Bridge - Local Read Only")
    install_read_tools(mcp, reader, require_http_auth=False)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
