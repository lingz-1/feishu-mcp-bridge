"""Portable, non-destructive Feishu user OAuth migration tests.

Use temporary folders and test-only Fernet keys. No real tokens, live servers,
Windows Credential Manager changes, or user .env files.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from bridge.user_oauth import CredentialStore
from scripts import feishu_user_recovery as migration


APP_ID = "cli_example_test"
OTHER_ID = "cli_other_test"
URL = "https://feishu-mcp.example.dev/mcp"


@pytest.fixture
def sample(tmp_path, monkeypatch):
    old = tmp_path / "arbitrary" / "Projects" / "old-feishu"
    new = tmp_path / "different" / "Users" / "Alice" / "AppData" / "Local" / "FeishuMCP"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    (old / ".env").write_text(
        f"FEISHU_APP_ID={APP_ID}\nMCP_PUBLIC_URL={URL}\n",
        encoding="utf-8",
    )
    (new / ".env").write_text(
        f"FEISHU_APP_ID={APP_ID}\nMCP_PUBLIC_URL={URL}\n",
        encoding="utf-8",
    )
    key = Fernet(Fernet.generate_key())
    monkeypatch.setattr(CredentialStore, "_fernet", lambda self, create=False: key)
    monkeypatch.setattr(migration, "is_port_in_use", lambda port: False)
    monkeypatch.setattr("scripts.manage_service.owned_supervisors", lambda root: [])
    name = "user-oauth_" + hashlib.sha256(APP_ID.encode()).hexdigest()[:24] + ".enc"
    source = old / ".secrets" / name
    source.parent.mkdir()
    source.write_bytes(key.encrypt(json.dumps({
        "v": 1, "access_token": "TEST-ACCESS", "refresh_token": "TEST-REFRESH",
        "expires_at": time.time() + 3600, "refresh_expires_at": time.time() + 100000,
        "scopes": "docx:document wiki:wiki offline_access"
    }).encode()))
    return old, new, source, new / ".secrets" / name, key


def test_preview_supports_any_location_and_directory_or_env_file(sample):
    old, new, source, target, _ = sample
    for selected in (old, old / ".env"):
        preview = migration.preview_old_feishu_user(selected, root=new)
        assert preview.found and not preview.target_exists and preview.has_refresh
        assert not target.exists()


def test_restore_only_user_grant_without_changing_env_or_old_file(sample):
    old, new, source, target, key = sample
    old_snapshot = source.read_bytes()
    new_env = (new / ".env").read_bytes()
    result = migration.restore_old_feishu_user(old, root=new)
    assert result.found and result.has_refresh
    assert target.read_bytes() == old_snapshot
    assert source.read_bytes() == old_snapshot
    assert (new / ".env").read_bytes() == new_env
    record = json.loads(key.decrypt(target.read_bytes()))
    assert record["refresh_token"] == "TEST-REFRESH"


def test_existing_grant_is_never_overwritten(sample):
    old, new, source, target, _ = sample
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"already stored grant")
    assert migration.preview_old_feishu_user(old, root=new).target_exists
    with pytest.raises(FileExistsError, match="拒绝覆盖"):
        migration.restore_old_feishu_user(old, root=new)
    assert target.read_bytes() == b"already stored grant"


def test_rejects_different_feishu_apps(sample):
    old, new, source, target, _ = sample
    (old / ".env").write_text(f"FEISHU_APP_ID={OTHER_ID}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不一致"):
        migration.preview_old_feishu_user(old, root=new)
    assert not target.exists()


def test_requires_same_vault_key(sample, monkeypatch):
    old, new, source, target, _ = sample
    different_key = Fernet(Fernet.generate_key())
    monkeypatch.setattr(CredentialStore, "_fernet", lambda self, create=False: different_key)
    with pytest.raises(ValueError, match="解密"):
        migration.preview_old_feishu_user(old, root=new)
    assert source.exists() and not target.exists()


def test_requires_stopped_mcp_before_restore(sample, monkeypatch):
    old, new, source, target, _ = sample
    monkeypatch.setattr(migration, "is_port_in_use", lambda port: True)
    with pytest.raises(ValueError, match="停止"):
        migration.restore_old_feishu_user(old, root=new)
    assert not target.exists()


def test_rejects_missing_and_unsafe_source(sample):
    old, new, source, target, _ = sample
    source.unlink()
    with pytest.raises(ValueError, match="找不到"):
        migration.preview_old_feishu_user(old, root=new)
    with pytest.raises(ValueError, match="没有 .env"):
        migration.preview_old_feishu_user(new.parent, root=new)


def test_source_path_does_not_require_fixed_desktop_or_username(sample):
    old, new, source, target, _ = sample
    assert "Alice" in str(new)
    assert str(old).find("old-feishu") >= 0
    migration.restore_old_feishu_user(old / ".env", root=new)
    assert target.exists()
