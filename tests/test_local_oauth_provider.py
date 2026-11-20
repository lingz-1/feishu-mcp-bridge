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


def test_owner_can_grant_both_read_and_write_only_when_write_mode_enabled(tmp_path):
    provider = LocalApprovalProvider(
        public_mcp_url=MCP_URL, directory=tmp_path / "owner",
        allow_write=True,
    )
    client = make_client()
    asyncio.run(provider.register_client(client))
    assert client.scope == "feishu:read feishu:write"
    params = make_params()
    params.scopes = ["feishu:read", "feishu:write"]
    url = asyncio.run(provider.authorize(client, params))
    ticket = parse_qs(urlsplit(url).query)["ticket"][0]
    (provider.directory / (ticket + ".approved")).write_text("approved\\n")
    returned = provider.complete_approval(ticket)
    code = parse_qs(urlsplit(returned).query)["code"][0]
    record = asyncio.run(provider.load_authorization_code(client, code))
    assert "feishu:write" in record.scopes
    grant = asyncio.run(provider.exchange_authorization_code(client, record))
    token = asyncio.run(provider.load_access_token(grant.access_token))
    assert token.scopes == ["feishu:read", "feishu:write"]
    assert "feishu:write" in grant.scope.split()
    refresh = asyncio.run(provider.load_refresh_token(client, grant.refresh_token))
    refreshed = asyncio.run(provider.exchange_refresh_token(client, refresh, token.scopes))
    assert "feishu:write" in refreshed.scope.split()


def test_read_only_oauth_cannot_escalate_to_write_on_refresh(tmp_path):
    provider, client = setup(tmp_path)
    url = asyncio.run(provider.authorize(client, make_params()))
    ticket = parse_qs(urlsplit(url).query)["ticket"][0]
    (provider.directory / (ticket + ".approved")).write_text("approved\\n")
    redirect = provider.complete_approval(ticket)
    code = parse_qs(urlsplit(redirect).query)["code"][0]
    record = asyncio.run(provider.load_authorization_code(client, code))
    grant = asyncio.run(provider.exchange_authorization_code(client, record))
    refresh = asyncio.run(provider.load_refresh_token(client, grant.refresh_token))
    with pytest.raises(TokenError) as exc:
        asyncio.run(provider.exchange_refresh_token(
            client, refresh, ["feishu:read", "feishu:write"]
        ))
    assert exc.value.error == "invalid_scope"


def test_registered_client_and_grants_survive_process_restart(tmp_path):
    provider, client = setup(tmp_path)
    url = asyncio.run(provider.authorize(client, make_params()))
    ticket = parse_qs(urlsplit(url).query)["ticket"][0]
    (provider.directory / (ticket + ".approved")).write_text("approved\n")
    redirect = provider.complete_approval(ticket)
    code = parse_qs(urlsplit(redirect).query)["code"][0]
    authorization = asyncio.run(provider.load_authorization_code(client, code))
    first = asyncio.run(provider.exchange_authorization_code(client, authorization))

    restarted = LocalApprovalProvider(
        public_mcp_url=MCP_URL, directory=tmp_path / "approvals"
    )
    restored_client = asyncio.run(restarted.get_client(client.client_id))
    assert restored_client is not None
    assert restored_client.client_id == client.client_id
    assert asyncio.run(restarted.load_access_token(first.access_token)) is not None
    old_refresh = asyncio.run(
        restarted.load_refresh_token(restored_client, first.refresh_token)
    )
    assert old_refresh is not None
    rotated = asyncio.run(restarted.exchange_refresh_token(
        restored_client, old_refresh, ["feishu:read"]
    ))
    again = LocalApprovalProvider(
        public_mcp_url=MCP_URL, directory=tmp_path / "approvals"
    )
    assert asyncio.run(again.load_refresh_token(restored_client, first.refresh_token)) is None
    assert asyncio.run(again.load_refresh_token(restored_client, rotated.refresh_token)) is not None
    assert asyncio.run(again.load_access_token(rotated.access_token)) is not None


def test_corrupt_snapshot_refuses_implicit_grant_reset(tmp_path):
    from bridge.feishu import FeishuError
    from bridge.mcp_oauth_state import PersistentOAuthStore
    store = PersistentOAuthStore(MCP_URL)
    from sqlite3 import connect
    with connect(store.path) as db:
        db.execute(
            "INSERT INTO oauth_state(id, payload) VALUES(1, ?) "
            "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (b"not-valid-ciphertext",)
        )
    with pytest.raises(FeishuError, match="cannot be decrypted"):
        LocalApprovalProvider(
            public_mcp_url=MCP_URL, directory=tmp_path / "new"
        )


def test_restart_does_not_rewrite_persisted_client_state(tmp_path, monkeypatch):
    provider, client = setup(tmp_path)
    before = provider.state_store.path.read_bytes()
    restarted = LocalApprovalProvider(
        public_mcp_url=MCP_URL, directory=tmp_path / "approvals"
    )
    assert asyncio.run(restarted.get_client(client.client_id)) is not None
    assert provider.state_store.path.read_bytes() == before


def test_failed_registration_save_does_not_leave_phantom_client(tmp_path, monkeypatch):
    provider, _ = setup(tmp_path)
    new_client = make_client()
    new_client.client_id = "second-chatgpt-client"
    def failure(**kwargs):
        raise RuntimeError("simulated persistence unavailable")
    monkeypatch.setattr(provider.state_store, "save", failure)
    with pytest.raises(RuntimeError, match="persistence unavailable"):
        asyncio.run(provider.register_client(new_client))
    assert asyncio.run(provider.get_client("second-chatgpt-client")) is None


def test_refresh_persistence_failure_retains_original_grant(tmp_path, monkeypatch):
    provider, client = setup(tmp_path)
    first = provider._issue(client.client_id, ["feishu:read"], MCP_URL)
    old = asyncio.run(provider.load_refresh_token(client, first.refresh_token))
    def failure(**kwargs):
        raise RuntimeError("simulated disk error")
    monkeypatch.setattr(provider.state_store, "save", failure)
    with pytest.raises(RuntimeError, match="disk error"):
        asyncio.run(provider.exchange_refresh_token(client, old, ["feishu:read"]))
    assert asyncio.run(provider.load_refresh_token(client, first.refresh_token)) is not None
    # Nothing changed in the durable state; a restart can still refresh.
    restarted = LocalApprovalProvider(
        public_mcp_url=MCP_URL, directory=tmp_path / "approvals"
    )
    recovered = asyncio.run(restarted.load_refresh_token(client, first.refresh_token))
    assert recovered is not None


def test_old_client_does_not_reappear_without_legacy_state(tmp_path):
    provider, _ = setup(tmp_path)
    assert asyncio.run(provider.get_client("old-memory-only-client")) is None
    restarted = LocalApprovalProvider(
        public_mcp_url=MCP_URL, directory=tmp_path / "approvals"
    )
    assert asyncio.run(restarted.get_client("old-memory-only-client")) is None


def test_write_client_grant_survives_restart_and_stays_encrypted(tmp_path):
    provider = LocalApprovalProvider(
        public_mcp_url=MCP_URL,
        directory=tmp_path / "write-approvals",
        allow_write=True,
    )
    client = make_client()
    asyncio.run(provider.register_client(client))
    first = provider._issue(client.client_id, ["feishu:read", "feishu:write"], MCP_URL)

    raw_database = provider.state_store.path.read_bytes()
    assert first.access_token.encode("utf-8") not in raw_database
    assert first.refresh_token.encode("utf-8") not in raw_database
    assert client.client_id.encode("utf-8") not in raw_database

    restarted = LocalApprovalProvider(
        public_mcp_url=MCP_URL,
        directory=tmp_path / "write-approvals",
        allow_write=True,
    )
    loaded_client = asyncio.run(restarted.get_client(client.client_id))
    assert loaded_client is not None
    assert loaded_client.scope == "feishu:read feishu:write"

    loaded_access = asyncio.run(restarted.load_access_token(first.access_token))
    assert loaded_access is not None
    assert loaded_access.scopes == ["feishu:read", "feishu:write"]

    old_refresh = asyncio.run(
        restarted.load_refresh_token(loaded_client, first.refresh_token)
    )
    assert old_refresh is not None
    rotated = asyncio.run(restarted.exchange_refresh_token(
        loaded_client, old_refresh, ["feishu:read", "feishu:write"]
    ))
    assert rotated.refresh_token != first.refresh_token

    again = LocalApprovalProvider(
        public_mcp_url=MCP_URL,
        directory=tmp_path / "write-approvals",
        allow_write=True,
    )
    persisted_client = asyncio.run(again.get_client(client.client_id))
    assert persisted_client is not None
    assert asyncio.run(
        again.load_refresh_token(persisted_client, first.refresh_token)
    ) is None
    current = asyncio.run(
        again.load_refresh_token(persisted_client, rotated.refresh_token)
    )
    assert current is not None
    assert current.scopes == ["feishu:read", "feishu:write"]


def test_mcp_refresh_token_has_30_day_inactivity_window(tmp_path):
    provider, client = setup(tmp_path)
    before = time.time()
    token = provider._issue(client.client_id, ["feishu:read"], MCP_URL)
    issued = asyncio.run(provider.load_refresh_token(client, token.refresh_token))
    assert issued is not None
    remaining = issued.expires_at - before
    assert 29 * 86400 < remaining <= 31 * 86400
