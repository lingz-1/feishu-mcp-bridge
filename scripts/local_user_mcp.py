"""Trusted LOCAL stdio MCP for Feishu user-account data.

No network listener is started. Do not route through an anonymous public proxy.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from bridge.config import load_config
from bridge.feishu import FeishuError
from bridge.mcp_workspace_tools import install_workspace_tools
from bridge.doc_operations import make_service


def main():
    config = load_config()
    if not config.enabled:
        raise SystemExit("Set FEISHU_ENABLED=true only in this trusted local environment.")
    service = make_service(config)
    mcp = MCPServer("Feishu Knowledge Bridge - Wiki Workspace")
    install_workspace_tools(mcp, service, require_http_auth=False)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
