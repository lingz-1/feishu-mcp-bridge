"""Offline contract tests for the opt-in Feishu document OpenAPI gateway."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from bridge.feishu import FeishuError
from bridge.mcp_advanced_api import (
    AdvancedDocumentAPI, validate_path, parse_json_object, validate_params,
)
from bridge.cloud_scope_profiles import full_document_user_scopes


class FakeManager:
    def __init__(self):
        self.user_calls = 0
        self.tenant_calls = 0
        self.requests = []

    def token(self):
        self.user_calls += 1
        return "user-fixture"

    def app_token(self):
        self.tenant_calls += 1
        return "tenant-fixture"

    def request(self, method, url, **kwargs):
        self.requests.append((method, url, kwargs))
        return httpx.Response(200, json={"code": 0, "data": {"items": [{"name": "demo"}]}})


def api(monkeypatch, *, enabled=True, tenant=False, writes=True):
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true" if enabled else "false")
    monkeypatch.setenv("FEISHU_ADVANCED_TENANT_ENABLED", "true" if tenant else "false")
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true" if writes else "false")
    fake = FakeManager()
    service = SimpleNamespace(
        token=fake.token,
        client=SimpleNamespace(
            _access_token=fake.app_token,
            http=SimpleNamespace(request=fake.request),
            API_URL="https://open.feishu.cn/open-apis",
        ),
    )
    return AdvancedDocumentAPI(service), fake


def test_valid_document_families_and_bad_path_rejection():
    for route in (
        "/docx/v1/documents/abc",
        "/wiki/v2/spaces/abc/nodes",
        "/sheets/v2/spreadsheets/abc/values/Sheet1!A1:C5",
        "/bitable/v1/apps/abc/tables/tbl123/records",
        "/drive/v1/permissions/abc/members",
        "/slides/v1/presentations/abc",
        "/board/v1/whiteboards/abc/nodes",
        "/mindnote/v1/mindnotes/abc/nodes",
    ):
        assert validate_path(route) == route
    for route in (
        "https://evil.example/secret",
        "//evil.example",
        "/auth/v3/tenant_access_token",
        "/contact/v3/users",
        "/drive/../contact/v3/users",
        "/drive/%2e%2e/contact",
        "/drive//v1",
        "/drive/v1/files?x=1",
        "/drive/v1/files#secret",
        "/drive/v1/files\\bad",
        "/drive",
    ):
        with pytest.raises(FeishuError):
            validate_path(route)


def test_read_get_user_identity_only_after_opt_in(monkeypatch):
    gateway, fake = api(monkeypatch, enabled=False)
    with pytest.raises(FeishuError, match="disabled"):
        gateway.call("GET", "/bitable/v1/apps/abc/tables")
    assert fake.user_calls == 0 and fake.requests == []
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")
    result = gateway.call(
        "GET", "/bitable/v1/apps/abc/tables",
        params={"page_size": 20}, identity="user",
    )
    assert result["ok"] and result["data"]["items"][0]["name"] == "demo"
    assert fake.user_calls == 1 and fake.tenant_calls == 0
    assert fake.requests[0][2]["headers"]["Authorization"] == "Bearer user-fixture"


def test_tenant_identity_is_independent_opt_in(monkeypatch):
    gateway, fake = api(monkeypatch)
    with pytest.raises(FeishuError, match="Tenant-identity"):
        gateway.call("GET", "/sheets/v3/spreadsheets/abc", identity="tenant")
    assert fake.tenant_calls == 0
    monkeypatch.setenv("FEISHU_ADVANCED_TENANT_ENABLED", "true")
    gateway.call("GET", "/sheets/v3/spreadsheets/abc", identity="tenant")
    assert fake.tenant_calls == 1 and fake.user_calls == 0
    assert fake.requests[0][2]["headers"]["Authorization"] == "Bearer tenant-fixture"


def test_requires_separate_confirmation_binds_client_and_is_single_use(monkeypatch):
    gateway, fake = api(monkeypatch)
    preview = gateway.prepare(
        method="POST", path="/bitable/v1/apps/app/tables/tbl/records",
        body={"fields": {"Name": "test"}}, params={},
        identity="user", owner="clientA",
    )
    assert preview["status"] == "awaiting_explicit_chat_confirmation"
    assert fake.user_calls == 0 and fake.requests == []
    with pytest.raises(FeishuError, match="confirmation"):
        gateway.execute(preview["plan_id"], confirmed=False, owner="clientA")
    with pytest.raises(FeishuError, match="matching"):
        gateway.execute(preview["plan_id"], confirmed=True, owner="clientB")
    assert len(gateway._pending) == 1 and fake.requests == []
    result = gateway.execute(preview["plan_id"], confirmed=True, owner="clientA")
    assert result["ok"]
    assert fake.requests[0][0] == "POST"
    assert json.loads(fake.requests[0][2]["json"].__str__().replace("'", '"'))["fields"]["Name"] == "test"
    with pytest.raises(FeishuError, match="matching"):
        gateway.execute(preview["plan_id"], confirmed=True, owner="clientA")
    assert len(fake.requests) == 1


def test_expired_preview_and_writes_disabled_refuse_mutation(monkeypatch):
    gateway, fake = api(monkeypatch)
    preview = gateway.prepare(
        method="DELETE", path="/drive/v1/files/abc",
        body={}, params={}, identity="user", owner="clientA",
    )
    gateway._pending[preview["plan_id"]]["expires_at"] = 0
    with pytest.raises(FeishuError, match="expired"):
        gateway.execute(preview["plan_id"], confirmed=True, owner="clientA")
    assert not fake.requests
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "false")
    with pytest.raises(FeishuError, match="disabled"):
        gateway.prepare(
            method="PATCH", path="/docs/v1/documents/abc",
            body={}, params={}, identity="user", owner="clientA",
        )
    assert not fake.requests


def test_query_and_json_guardrails():
    with pytest.raises(FeishuError):
        validate_params({"bad*key": "x"})
    with pytest.raises(FeishuError):
        validate_params({"x": {"nested": "not allowed"}})
    with pytest.raises(FeishuError):
        parse_json_object('["not an object"]', label="body")
    assert parse_json_object('{"a": 1}', label="body") == {"a": 1}


def test_scope_preset_includes_minimum_legacy_and_user_only_scopes():
    values = full_document_user_scopes().split()
    assert len(values) == len(set(values))
    for required in (
        "docx:document", "wiki:wiki", "offline_access",
        "docs:permission.member:transfer",
        "board:whiteboard:node:delete",
        "bitable:app", "sheets:spreadsheet",
        "slides:presentation:update",
    ):
        assert required in values
    assert not any(s.startswith("contact:") for s in values)
