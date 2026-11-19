"""Feishu read-only MCP bridge, Python SDK 2.x.

Important: This is an unauthenticated LOCAL development server. Do not expose
it to the public internet with real Feishu credentials.
"""
from mcp.server.mcpserver import MCPServer
from bridge.config import load_config
from bridge.feishu import FeishuClient, FeishuError

config = load_config()
client = FeishuClient(config)
mcp = MCPServer("Feishu Knowledge Bridge (Read Only)")


@mcp.tool()
def ping() -> str:
    """Check that ChatGPT can call this MCP server."""
    return "MCP connected; Feishu read-only bridge ready"


@mcp.tool()
def list_wikis(page_token: str = "") -> dict:
    """List only Feishu Wiki spaces explicitly allowed by the operator."""
    try:
        return client.list_spaces(page_token)
    except FeishuError as exc:
        return {"error": str(exc)}


@mcp.tool()
def list_wiki_nodes(space_id: str, parent_node_token: str = "", page_token: str = "") -> dict:
    """Read immediate child nodes of an allowed Wiki space/parent."""
    try:
        return client.list_nodes(space_id, parent_node_token, page_token)
    except FeishuError as exc:
        return {"error": str(exc)}


@mcp.tool()
def read_document(document_id: str, page_token: str = "") -> dict:
    """Read up to 100 blocks from one allowlisted Feishu Docx. Follow page_token as needed."""
    try:
        return client.read_document(document_id, page_token)
    except FeishuError as exc:
        return {"error": str(exc)}


if __name__ == "__main__":
    if config.enabled:
        raise SystemExit(
            "Real Feishu access is disabled in this unauthenticated MCP server. "
            "Use python -m scripts.user_read_smoke locally for now, "
            "then add an authenticated public MCP gateway."
        )
    if config.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Refusing non-loopback bind: this version has no MCP client authentication.")
    mcp.run(
        transport="streamable-http",
        host=config.host,
        port=config.port,
        stateless_http=True,
        json_response=True,
    )
