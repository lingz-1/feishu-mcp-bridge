"""Scoped compatibility fix for MCP SDK public OAuth client metadata.

Some MCP SDK builds advertise only secret-based token authentication despite
accepting a public PKCE client with token_endpoint_auth_method='none'.
Replace ONLY the discovery GET route; keep the SDK's DCR, PKCE, token and
bearer-validation handlers unchanged.
"""
from __future__ import annotations

from mcp.server.auth.routes import build_metadata
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from pydantic import AnyHttpUrl
from starlette.responses import JSONResponse
from starlette.routing import Route


def install_public_client_metadata(app, *, issuer_url: str,
                                   registration_options: ClientRegistrationOptions) -> None:
    path = "/.well-known/oauth-authorization-server"
    if not any(isinstance(route, Route) and route.path == path for route in app.routes):
        raise RuntimeError("OAuth authorization server metadata route is missing; SDK layout changed.")

    # Derive every other field from the same SDK metadata builder used by the
    # original endpoint, rather than maintaining an independent OAuth schema.
    metadata = build_metadata(
        issuer_url=AnyHttpUrl(issuer_url),
        service_documentation_url=None,
        client_registration_options=registration_options,
        revocation_options=RevocationOptions(),
    )
    metadata.token_endpoint_auth_methods_supported = ["none"]
    if metadata.revocation_endpoint is not None:
        metadata.revocation_endpoint_auth_methods_supported = ["none"]

    async def public_metadata(request):
        return JSONResponse(
            metadata.model_dump(mode="json", exclude_none=True),
            headers={
                "Cache-Control": "no-store",
                "X-Feishu-Bridge-Metadata": "public-pkce-v2",
            },
        )

    # Only GET is replaced. OPTIONS and all other OAuth routes remain the SDK's.
    app.routes.insert(0, Route(path, endpoint=public_metadata, methods=["GET"]))
