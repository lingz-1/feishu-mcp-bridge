"""Authenticated HTTPS MCP resource server behind a tunnel/reverse proxy.

IMPORTANT: Configure an external OAuth issuer and valid HTTPS JWKS URL first.
The server NEVER exposes Feishu tools without verifying user, aud, scopes, exp.
"""
from __future__ import annotations

from pydantic import AnyHttpUrl
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

from bridge.config import load_config
from bridge.feishu import FeishuError
from bridge.mcp_auth import MCPAuthConfig, RestrictedJWTVerifier
from bridge.mcp_workspace_tools import install_workspace_tools
from bridge.doc_operations import make_service


def build_server():
    config = load_config()
    if not config.enabled:
        raise FeishuError("Set FEISHU_ENABLED=true after securing the MCP endpoint.")
    if config.host not in ("127.0.0.1", "localhost", "::1"):
        raise FeishuError("MCP_HOST must remain on loopback behind a trusted HTTPS tunnel.")
    auth_config = MCPAuthConfig.from_env()
    verifier = RestrictedJWTVerifier(auth_config)
    mcp = MCPServer(
        "Feishu Knowledge Bridge - Authenticated Wiki Workspace",
        token_verifier=verifier,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(auth_config.issuer),
            resource_server_url=AnyHttpUrl(auth_config.resource),
            required_scopes=[auth_config.required_scope],
            validate_token_resource=True,
        ),
    )
    install_workspace_tools(mcp, make_service(config), require_http_auth=True)
    return mcp, config


def main():
    try:
        mcp, config = build_server()
    except FeishuError as exc:
        raise SystemExit(f"STOP: {exc}") from None
    mcp.run(
        transport="streamable-http",
        host=config.host,
        port=config.port,
        stateless_http=True,
        json_response=True,
    )


if __name__ == "__main__":
    main()
