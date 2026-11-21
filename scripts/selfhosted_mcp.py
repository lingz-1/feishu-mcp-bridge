"""Self-hosted single-user OAuth 2.1 MCP for ChatGPT (development only).

OAuth access is granted ONLY by an explicit, local-shell action:
    python -m scripts.approve_mcp_login
There is NO public approve endpoint. The remote public page cannot create a
grant, and the SDK validates PKCE S256 at the token endpoint.

ChatGPT OAuth client registrations and unexpired grants are restored from
encrypted SQLite using a key kept in the operating system credential vault.
Short-lived browser approvals and authorization codes still live in RAM.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, PlainTextResponse, JSONResponse

from bridge.config import load_config
from bridge.runtime_paths import ROOT
from bridge.local_oauth_provider import LocalApprovalProvider
from bridge.mcp_workspace_tools import install_workspace_tools
from bridge.doc_operations import make_service
from bridge.cloud_events import RECEIVER, events_enabled
from bridge.feishu import FeishuError


def build_app():
    config = load_config()
    if not config.enabled:
        raise ValueError("FEISHU_ENABLED must be true to use authenticated MCP.")
    if config.host != "127.0.0.1":
        raise ValueError("MCP_HOST must be 127.0.0.1, not a public bind address.")
    public_url = os.getenv("MCP_PUBLIC_URL", "").strip()
    directory = ROOT / ".secrets" / "mcp_pending"
    allow_write = os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() == "true"
    provider = LocalApprovalProvider(
        public_mcp_url=public_url, directory=directory, allow_write=allow_write
    )

    mcp = MCPServer(
        "Feishu Knowledge Bridge - Single User OAuth Wiki Workspace",
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(provider.base_url + "/"),
            resource_server_url=AnyHttpUrl(provider.public_mcp_url),
            required_scopes=["feishu:read"],
            validate_token_resource=True,
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=list(provider.allowed_scopes),
                default_scopes=list(provider.allowed_scopes),
            ),
        ),
        auth_server_provider=provider,
    )
    install_workspace_tools(mcp, make_service(config), require_http_auth=True)

    if events_enabled():
        @mcp.custom_route("/feishu/events", methods=["POST"])
        async def receive_document_event(request: Request):
            # A public endpoint, but NOT an anonymous one: Feishu's
            # timestamped signature, encrypted event and replay nonce must
            # all validate before accepting any data.
            declared = request.headers.get("content-length", "")
            if declared.isdecimal() and int(declared) > 128000:
                return JSONResponse({"error": "request too large"}, status_code=413)
            raw = await request.body()
            if len(raw) > 128000:
                return JSONResponse({"error": "request too large"}, status_code=413)
            try:
                result = RECEIVER.process(
                    raw, {k.lower(): v for k, v in request.headers.items()}
                )
                return JSONResponse(result)
            except FeishuError:
                # Never echo the submitted event, key, token or signature.
                return JSONResponse({"error": "event verification failed"}, status_code=403)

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
            "<p>Open the local Feishu MCP manager GUI and click "
            "<strong>Confirm new connection / 确认新连接授权</strong>. "
            "Review the client and requested scopes before approving.</p>"
            "<p>Command-line fallback: "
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
            "127.0.0.1:8000",
            "localhost:8000",
            f"127.0.0.1:{config.port}",
            f"localhost:{config.port}",
        ],
        allowed_origins=["https://chatgpt.com"],
    )
    # SDK builds PRM, OAuth AS metadata, /register, /authorize, /token
    # and a bearer-protected /mcp on the same Starlette app.
    return mcp.streamable_http_app(
        transport_security=security,
        stateless_http=True,
        json_response=True,
    )


def main():
    import uvicorn

    config = load_config()
    app = build_app()
    uvicorn.run(app, host=config.host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
