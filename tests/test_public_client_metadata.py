"""Guard public OAuth discovery and DCR against SDK metadata mismatch."""
from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from mcp.server.auth.provider import RegistrationError
from mcp.server.auth.settings import ClientRegistrationOptions
from pydantic import AnyUrl
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from bridge.public_client_metadata import install_public_client_metadata
from mcp.shared.auth import OAuthClientInformationFull
from bridge.local_oauth_provider import LocalApprovalProvider

MCP_URL = "https://bridge.example.com/mcp"


def make_client():
    return OAuthClientInformationFull(
        client_id="chatgpt-public-client",
        redirect_uris=[AnyUrl("https://chatgpt.com/connector_platform_oauth_redirect")],
        scope="feishu:read",
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )


def setup(tmp_path):
    provider = LocalApprovalProvider(public_mcp_url=MCP_URL, directory=tmp_path / "approvals")
    asyncio.run(provider.register_client(make_client()))
    return provider, make_client()


def test_discovery_advertises_public_pkce_none_preserving_sdk_fields():
    async def old_metadata(request):
        return JSONResponse({"wrong": "sdk default"})

    app = Starlette(routes=[
        Route("/.well-known/oauth-authorization-server", old_metadata, methods=["GET", "OPTIONS"])
    ])
    install_public_client_metadata(
        app,
        issuer_url="https://bridge.example.com/",
        registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["feishu:read", "feishu:write"],
            default_scopes=["feishu:read"],
        ),
    )

    async def call():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            response = await client.get("/.well-known/oauth-authorization-server")
            assert response.status_code == 200
            metadata = response.json()
            assert metadata["issuer"] == "https://bridge.example.com/"
            assert metadata["token_endpoint_auth_methods_supported"] == ["none"]
            assert metadata["registration_endpoint"] == "https://bridge.example.com/register"
            assert metadata["token_endpoint"] == "https://bridge.example.com/token"
            assert "S256" in metadata["code_challenge_methods_supported"]
            assert "feishu:write" in metadata["scopes_supported"]
    asyncio.run(call())


def test_missing_sdk_metadata_route_fails_closed():
    with pytest.raises(RuntimeError, match="metadata route is missing"):
        install_public_client_metadata(
            Starlette(),
            issuer_url="https://bridge.example.com/",
            registration_options=ClientRegistrationOptions(enabled=True),
        )


def test_register_only_secretless_public_clients(tmp_path):
    provider, _ = setup(tmp_path)
    client = make_client()
    client.client_id = "bad-confidential-client"
    client.token_endpoint_auth_method = "client_secret_post"
    with pytest.raises(RegistrationError) as exc:
        asyncio.run(provider.register_client(client))
    assert exc.value.error == "invalid_client_metadata"
    assert asyncio.run(provider.get_client(client.client_id)) is None

    other = make_client()
    other.client_id = "bad-public-with-secret"
    other.client_secret = "not-allowed"
    with pytest.raises(RegistrationError) as exc:
        asyncio.run(provider.register_client(other))
    assert exc.value.error == "invalid_client_metadata"
    assert asyncio.run(provider.get_client(other.client_id)) is None
