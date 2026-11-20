"""Recovery of persistent ChatGPT OAuth from pre-EXE source installations.

Uses a fixed TEST cryptography key in temporary SQLite files, no Windows
credential vault, real OAuth tokens, user data, or live MCP network calls.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import AnyUrl

from bridge.mcp_oauth_state import PersistentOAuthStore
from mcp.server.auth.provider import AccessToken, RefreshToken
from mcp.shared.auth import OAuthClientInformationFull
from scripts import oauth_recovery as recovery

URL = "https://mcp.example.ngrok-free.dev/mcp"


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    key = Fernet(Fernet.generate_key())
    monkeypatch.setattr(PersistentOAuthStore, "_load_key", lambda self: key)
    monkeypatch.setattr(recovery, "is_port_in_use", lambda port: False)
    monkeypatch.setattr(
        "scripts.manage_service.owned_supervisors", lambda root: [],
    )
    old_root = tmp_path / "python-old"
    target_root = tmp_path / "installed"
    old_root.mkdir()
    target_root.mkdir()
    old_env = old_root / ".env"
    old_env.write_text("MCP_PUBLIC_URL=" + URL + "\n", encoding="utf-8")
    (target_root / ".env").write_text(
        "MCP_PUBLIC_URL=" + URL + "\nMCP_PORT=8000\n"
        "NGROK_MCP_CONFIG=unchanged.yml\n",
        encoding="utf-8",
    )
    client = OAuthClientInformationFull(
        client_id="chatgpt-existing-client",
        redirect_uris=[
            AnyUrl("https://chatgpt.com/connector_platform_oauth_redirect")
        ],
        scope="feishu:read feishu:write",
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )
    now = int(time.time())
    access = AccessToken(
        token="old-access-token",
        client_id=client.client_id,
        scopes=["feishu:read", "feishu:write"],
        expires_at=now + 300,
        resource=URL,
        subject="local-owner",
    )
    refresh = RefreshToken(
        token="old-refresh-token",
        client_id=client.client_id,
        scopes=["feishu:read", "feishu:write"],
        expires_at=now + 100_000,
        resource=URL,
        subject="local-owner",
    )
    old_db = old_root / ".secrets" / "mcp_oauth.sqlite3"
    old = PersistentOAuthStore(URL, path=old_db)
    old.save(
        clients={client.client_id: client},
        access={access.token: access},
        refresh={refresh.token: refresh},
    )
    new_db = target_root / ".secrets" / "mcp_oauth.sqlite3"
    return old_env, target_root, old_db, new_db


def test_preview_readonly_recognizes_old_client_and_new_empty_db(prepared):
    old_env, root, _, new_db = prepared
    assert not new_db.exists()
    preview = recovery.preview_old_oauth(old_env, root=root)
    assert preview.client_count == 1
    assert preview.active_refresh_count == 1
    assert not preview.has_target_registrations
    assert not new_db.exists()


def test_recover_after_new_exe_env_exists_and_database_is_empty(prepared):
    old_env, root, old_db, new_db = prepared
    new_store = PersistentOAuthStore(URL, path=new_db)
    assert new_store.load()["clients"] == {}
    before = (root / ".env").read_bytes()
    original = old_db.read_bytes()
    result = recovery.restore_old_oauth(old_env, root=root)
    assert result.client_count == 1
    assert result.active_refresh_count == 1
    assert (root / ".env").read_bytes() == before
    assert old_db.read_bytes() == original
    state = PersistentOAuthStore(URL, path=new_db).load()
    assert "chatgpt-existing-client" in state["clients"]
    assert "old-refresh-token" in state["refresh"]


def test_never_overwrite_existing_registered_clients(prepared):
    old_env, root, _, new_db = prepared
    old_db = old_env.parent / ".secrets" / "mcp_oauth.sqlite3"
    existing = PersistentOAuthStore(URL, path=old_db).load()
    from mcp.shared.auth import OAuthClientInformationFull
    client = OAuthClientInformationFull.model_validate(existing["clients"]["chatgpt-existing-client"])
    store = PersistentOAuthStore(URL, path=new_db)
    store.save(clients={"kept-client":client}, access={}, refresh={})
    before = new_db.read_bytes()
    assert recovery.preview_old_oauth(old_env, root=root).has_target_registrations
    with pytest.raises(ValueError, match="拒绝覆盖"):
        recovery.restore_old_oauth(old_env, root=root)
    assert new_db.read_bytes() == before


def test_recovery_rejected_while_mcp_port_listening(prepared, monkeypatch):
    old_env, root, _, new_db = prepared
    monkeypatch.setattr(recovery, "is_port_in_use", lambda port: True)
    with pytest.raises(ValueError, match="停止"):
        recovery.restore_old_oauth(old_env, root=root)
    assert not new_db.exists()


def test_recovery_rejects_old_or_new_url_mismatch(prepared):
    old_env, root, _, new_db = prepared
    old_env.write_text("MCP_PUBLIC_URL=https://other.example/mcp\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不一致"):
        recovery.restore_old_oauth(old_env, root=root)
    assert not new_db.exists()


def test_recovery_rejects_missing_old_database(prepared):
    old_env, root, old_db, _ = prepared
    old_db.unlink()
    with pytest.raises(ValueError, match="没有找到"):
        recovery.preview_old_oauth(old_env, root=root)


def test_recovery_rejects_wrong_vault_key_without_erasing_target(prepared, monkeypatch):
    old_env, root, old_db, new_db = prepared
    key = Fernet(Fernet.generate_key())
    monkeypatch.setattr(PersistentOAuthStore, "_load_key", lambda self: key)
    with pytest.raises(Exception):
        recovery.restore_old_oauth(old_env, root=root)
    assert old_db.exists()
    assert not new_db.exists()
