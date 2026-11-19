"""Offline security tests for in-process ChatGPT OAuth provider.

Tests validate local owner approval, ChatGPT-only callbacks, one-time codes,
audience-bound access tokens, rotating refresh tokens, expiry, and deny-by-default.
"""
from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import parse_qs, urlsplit

from pydantic import AnyUrl
import pytest

from bridge.local_oauth_provider import (
    LocalApprovalProvider, is_chatgpt_redirect, _STABLE_REDIRECT
)
from mcp.server.auth.provider import (
    AuthorizationParams, AuthorizeError, RegistrationError, TokenError
)
from mcp.shared.auth import OAuthClientInformationFull

MCP_URL = "https://bridge.example.com/mcp"


def make_client(redirect_uri=_STABLE_REDIRECT):
    return OAuthClientInformationFull(
        client_id="chatgpt-public-client",
        redirect_uris=[AnyUrl(redirect_uri)],
        scope="feishu:read",
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )


def make_params(redirect_uri=_STABLE_REDIRECT, resource=MCP_URL):
    return AuthorizationParams(
        state="opaque-client-state",
        scopes=["feishu:read"],
        code_challenge="A" * 43,
        redirect_uri=AnyUrl(redirect_uri),
        redirect_uri_provided_explicitly=True,
        resource=resource,
    )


def setup(tmp_path):
    provider = LocalApprovalProvider(
        public_mcp_url=MCP_URL,
        directory=tmp_path / "approvals",
    )
    client = make_client()
    asyncio.run(provider.register_client(client))
    return provider, client


def test_only_chatgpt_redirects_are_supported():
    assert is_chatgpt_redirect(_STABLE_REDIRECT)
    assert is_chatgpt_redirect("https://chatgpt.com/connector/oauth/callback-id")
    assert not is_chatgpt_redirect("https://attacker.example/oauth/callback")
    assert not is_chatgpt_redirect("https://chatgpt.com.evil.invalid/connector/oauth/fake")
    assert not is_chatgpt_redirect("http://chatgpt.com/connector/oauth/fake")


def test_client_registration_rejects_untrusted_redirect(tmp_path):
    provider, _ = setup(tmp_path)
    with pytest.raises(RegistrationError):
        asyncio.run(provider.register_client(
            make_client("https://evil.example/oauth/callback")
        ))


def test_oauth_requires_local_approval(tmp_path):
    provider, client = setup(tmp_path)
    url = asyncio.run(provider.authorize(client, make_params()))
    ticket = parse_qs(urlsplit(url).query)["ticket"][0]
    assert urlsplit(url).path == "/oauth/pending"
    assert provider.complete_approval(ticket) == "pending"
    assert not provider.codes
    marker = provider.directory / (ticket + ".approved")
    assert not marker.exists()
    # Simulates only a local operator creating the file, not any HTTP request.
    marker.write_text("approved\n", encoding="ascii")
    redirect = provider.complete_approval(ticket)
    params = parse_qs(urlsplit(redirect).query)
    assert params["state"] == ["opaque-client-state"]
    assert params["iss"] == ["https://bridge.example.com/"]
    code = params["code"][0]
    assert not marker.exists()
    assert provider.complete_approval(ticket) is None

    saved = asyncio.run(provider.load_authorization_code(client, code))
    assert saved.resource == MCP_URL
    assert saved.client_id == client.client_id
    grant = asyncio.run(provider.exchange_authorization_code(client, saved))
    assert grant.access_token and grant.refresh_token
    assert asyncio.run(provider.load_access_token(grant.access_token)).resource == MCP_URL
    assert asyncio.run(provider.load_authorization_code(client, code)) is None
    with pytest.raises(TokenError):
        asyncio.run(provider.exchange_authorization_code(client, saved))
    assert asyncio.run(provider.load_access_token(grant.access_token)) is not None

    refresh = asyncio.run(provider.load_refresh_token(client, grant.refresh_token))
    assert refresh is not None
    rotated = asyncio.run(provider.exchange_refresh_token(client, refresh, ["feishu:read"]))
    assert rotated.access_token != grant.access_token
    assert rotated.refresh_token != grant.refresh_token
    assert asyncio.run(provider.load_refresh_token(client, grant.refresh_token)) is None


def test_authorization_rejects_wrong_audience_without_pending_request(tmp_path):
    provider, client = setup(tmp_path)
    with pytest.raises(AuthorizeError):
        asyncio.run(
            provider.authorize(client, make_params(resource="https://other.example/mcp"))
        )
    assert not provider.pending


def test_authorization_rejects_missing_scope(tmp_path):
    provider, client = setup(tmp_path)
    params = make_params()
    params.scopes = ["feishu:write"]
    with pytest.raises(AuthorizeError):
        asyncio.run(provider.authorize(client, params))
    assert not provider.pending


def test_only_one_pending_request_at_once(tmp_path):
    provider, client = setup(tmp_path)
    asyncio.run(provider.authorize(client, make_params()))
    with pytest.raises(AuthorizeError) as exc:
        asyncio.run(provider.authorize(client, make_params()))
    assert exc.value.error == "temporarily_unavailable"


def test_invalid_public_url_rejected(tmp_path):
    with pytest.raises(ValueError, match="exact HTTPS"):
        LocalApprovalProvider(
            public_mcp_url="http://127.0.0.1:8000/mcp",
            directory=tmp_path / "pending",
        )


def test_expired_approval_cannot_grant_access(tmp_path):
    provider, client = setup(tmp_path)
    url = asyncio.run(provider.authorize(client, make_params()))
    ticket = parse_qs(urlsplit(url).query)["ticket"][0]
    provider.pending[ticket].expires_at = time.time() - 1
    (provider.directory / (ticket + ".approved")).write_text("approved\n")
    assert provider.complete_approval(ticket) is None
    assert not provider.codes
