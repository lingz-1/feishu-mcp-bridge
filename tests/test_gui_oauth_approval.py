"""Offline tests for explicit GUI-mediated MCP OAuth consent.

Never touches real .secrets, local Windows vault, tokens, or login services.
"""
import json
import time
from types import SimpleNamespace

import pytest

from scripts import gui_oauth_approval as approval


@pytest.fixture
def pending_env(tmp_path, monkeypatch):
    pending = tmp_path / "pending"
    pending.mkdir()
    (tmp_path / ".secrets").mkdir()
    (tmp_path / ".secrets" / "mcp_oauth.sqlite3").write_bytes(b"fake-test-database")
    monkeypatch.setattr(approval, "PENDING_DIR", pending)
    monkeypatch.setattr(approval, "ROOT", tmp_path)
    monkeypatch.setattr(
        approval, "load_deployment_config",
        lambda require_ngrok=False: SimpleNamespace(mcp_url="https://bridge.example.com/mcp"),
    )
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")

    class FakeStore:
        def __init__(self, url, path):
            assert url == "https://bridge.example.com/mcp"
            assert path == tmp_path / ".secrets" / "mcp_oauth.sqlite3"

        def load(self):
            return {"clients": {
                "client-registered": {
                    "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
                    "scope": "feishu:read feishu:write",
                },
            }}

    monkeypatch.setattr(approval, "PersistentOAuthStore", FakeStore)

    def write(ticket="a" * 36, scopes=None, **changes):
        info = {
            "expires_at": time.time() + 200,
            "client_id": "client-registered",
            "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect",
            "resource": "https://bridge.example.com/mcp",
            "scopes": scopes or ["feishu:read", "feishu:write"],
        }
        info.update(changes)
        path = pending / (ticket + ".pending")
        path.write_text(json.dumps(info), encoding="utf-8")
        return path

    return pending, write


def test_request_needs_separate_explicit_consent(pending_env):
    pending, write = pending_env
    write()
    record = approval.get_pending_login()
    assert record is not None
    assert record.scopes == ("feishu:read", "feishu:write")
    marker = pending / ("a" * 36 + ".approved")
    assert not marker.exists(), "Viewing a request must never auto-authorize it"
    approval.approve_pending_login(record)
    assert marker.read_text(encoding="ascii") == "approved\n"
    with pytest.raises(FileExistsError):
        approval.approve_pending_login(record)


def test_unregistered_client_is_never_approvable(pending_env):
    pending, write = pending_env
    write(client_id="unrecognized-client")
    with pytest.raises(RuntimeError, match="Client ID"):
        approval.get_pending_login()
    assert list(pending.glob("*.approved")) == []


@pytest.mark.parametrize("change", [
    {"resource": "https://attacker.example.com/mcp"},
    {"redirect_uri": "https://evil.example.com/redirect"},
    {"scopes": ["feishu:write"]},
    {"scopes": ["feishu:read", "untrusted:scope"]},
    {"expires_at": 1},
])
def test_untrusted_or_expired_requests_are_rejected(pending_env, change):
    pending, write = pending_env
    write(**change)
    assert approval.get_pending_login() is None
    assert not list(pending.glob("*.approved"))


def test_changed_request_cannot_be_approved_using_old_confirmation(pending_env):
    pending, write = pending_env
    path = write()
    request = approval.get_pending_login()
    assert request is not None
    data = json.loads(path.read_text(encoding="utf-8"))
    data["scopes"] = ["feishu:read"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RuntimeError, match="变化"):
        approval.approve_pending_login(request)
    assert not list(pending.glob("*.approved"))


def test_multiple_live_requests_require_manual_resolution(pending_env):
    pending, write = pending_env
    write(ticket="a" * 36)
    write(ticket="b" * 36)
    with pytest.raises(RuntimeError, match="多个"):
        approval.get_pending_login()
    assert not list(pending.glob("*.approved"))


def test_read_only_setting_cannot_approve_write_request(pending_env, monkeypatch):
    pending, write = pending_env
    write()
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "false")
    assert approval.get_pending_login() is None
    assert not list(pending.glob("*.approved"))


def test_gui_approval_file_rejects_ticket_traversal(pending_env):
    pending, write = pending_env
    write(ticket="short")
    assert approval.get_pending_login() is None
