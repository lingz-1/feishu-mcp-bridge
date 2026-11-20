"""Self-hosted single-user OAuth 2.1 MCP for ChatGPT (development only).

OAuth access is granted ONLY by an explicit, local-shell action:
    python -m scripts.approve_mcp_login
There is NO public approve endpoint. The remote public page cannot create a
grant, and the SDK validates PKCE S256 at the token endpoint.

Client registrations and grants are encrypted in SQLite with an OS-vault key.
Restart retains existing unexpired OAuth clients and refresh grants.
"""
from __future__ import annotations

import os
import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, PlainTextResponse

from bridge.config import load_config
from bridge.local_oauth_provider import LocalApprovalProvider
from bridge.public_client_metadata import install_public_client_metadata
from bridge.mcp_workspace_tools import install_workspace_tools
from bridge.doc_operations import make_service


def build_app():
    config = load_config()
    if not config.enabled:
        raise ValueError("FEISHU_ENABLED must be true to use authenticated MCP.")
    if config.host != "127.0.0.1":
        raise ValueError("MCP_HOST must be 127.0.0.1, not a public bind address.")
    public_url = os.getenv("MCP_PUBLIC_URL", "").strip()
    directory = Path(__file__).resolve().parent.parent / ".secrets" / "mcp_pending"
    allow_write = os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() == "true"
    provider = LocalApprovalProvider(
        public_mcp_url=public_url, directory=directory, allow_write=allow_write
    )
    # Local-only startup evidence: no client IDs, token values, secrets or
    # unprotected HTTP diagnostic route. A restart must preserve registrations.
    status = {
        "state": "oauth_loaded",
        "registered_clients": len(provider.clients),
        "active_access_grants": len(provider.access),
        "active_refresh_grants": len(provider.refresh),
        "public_url_sha256_prefix": hashlib.sha256(public_url.encode()).hexdigest()[:16],
        "pid": os.getpid(),
        "started_at": time.time(),
    }
    status_path = directory.parent / "oauth_boot_status.json"
    temporary = status_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(status), encoding="utf-8")
    os.replace(temporary, status_path)

    registration_options = ClientRegistrationOptions(
        enabled=True,
        valid_scopes=list(provider.allowed_scopes),
        default_scopes=list(provider.allowed_scopes),
    )
    mcp = MCPServer(
        "Feishu Knowledge Bridge - Single User OAuth Wiki Workspace",
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(provider.base_url + "/"),
            resource_server_url=AnyHttpUrl(provider.public_mcp_url),
            required_scopes=["feishu:read"],
            validate_token_resource=True,
            client_registration_options=registration_options,
        ),
        auth_server_provider=provider,
    )
    install_workspace_tools(mcp, make_service(config), require_http_auth=True)

    @mcp.custom_route("/oauth/pending", methods=["GET"])
    async def pending(request: Request):
        ticket = request.query_params.get("ticket", "")
        result = provider.complete_approval(ticket)
        if result is None:
            return PlainTextResponse("Request not found or expired.", status_code=404)
        if result != "pending":
            return RedirectResponse(result, status_code=302, headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            })
        # Never expose the OAuth state, authorization code, user tokens,
        # Feishu credentials or local approval file paths in public HTML.
        html = (
            "<!doctype html><html><head>"
            "<meta charset='utf-8'><title>MCP connection awaiting approval</title>"
            "</head><body><h3>Waiting for local owner's approval</h3>"
            "<p>Return to the computer running Feishu MCP Bridge.</p>"
            "<p>In the project terminal run: "
            "<code>python -m scripts.approve_mcp_login</code></p>"
            "<p>This page checks approval every 3 seconds for at most 5 minutes.</p>"
            "</body></html>"
        )
        return HTMLResponse(
            html,
            headers={
                "Refresh": "3",
                "Cache-Control": "no-store",
                "Pragma": "no-cache",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; base-uri 'none'",
                "X-Content-Type-Options": "nosniff",
            },
        )

    host = urlsplit(public_url).hostname
    security = TransportSecuritySettings(
        allowed_hosts=[
            host,
            f"127.0.0.1:{config.port}",
            f"localhost:{config.port}",
        ],
        allowed_origins=["https://chatgpt.com"],
    )
    # SDK builds PRM, OAuth AS metadata, /register, /authorize, /token
    # and a bearer-protected /mcp on the same Starlette app.
    app = mcp.streamable_http_app(
        transport_security=security,
        stateless_http=True,
        json_response=True,
    )
    install_public_client_metadata(
        app, issuer_url=provider.base_url + "/",
        registration_options=registration_options,
    )
    return app


def main():
    import uvicorn

    config = load_config()
    app = build_app()
    uvicorn.run(app, host=config.host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
