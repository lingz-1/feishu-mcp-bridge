"""Real-account discovered route corrections: no fabricated named endpoints.

These tests use only fake HTTP transport and never write to Feishu.
"""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from bridge.cloud_operations_catalog import OPERATIONS, render_path
from bridge.feishu import FeishuError
from bridge.mcp_advanced_api import AdvancedDocumentAPI


def test_confirmed_get_routes_replace_nonexistent_endpoints():
    registry = {op.name: op for op in OPERATIONS}
    assert len(registry) == len(OPERATIONS) >= 103
    assert "base_get_table" not in registry
    assert "base_get_field" not in registry
    assert "base_list_tables" in registry
    assert "base_list_fields" in registry
    assert "base_list_apps" not in registry
    assert "docs_get_permission_member" not in registry
    assert "docs_list_comment_subscriptions" not in registry
    assert registry["base_update_app"].template == "/bitable/v1/apps/{app_token}"
    assert registry["base_update_app"].method == "PUT"
    assert registry["docs_check_permission"].template == (
        "/drive/v1/permissions/{token}/members/auth"
    )
    assert registry["docs_check_permission"].method == "GET"
    assert registry["docs_get_comment_subscription"].template == (
        "/drive/v1/files/{file_token}/subscriptions/{subscription_id}"
    )
    assert render_path(
        registry["docs_get_comment_subscription"],
        {"file_token": "DOC123", "subscription_id": "123"},
    ) == "/drive/v1/files/DOC123/subscriptions/123"


def test_nonjson_404_exposes_status_not_html_or_secret(monkeypatch):
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")
    secret_body = "<html><body>not-found sensitive-example</body></html>"
    requests = []

    def handle(request: httpx.Request):
        requests.append(request)
        return httpx.Response(
            404, headers={"content-type": "text/html; charset=utf-8"},
            text=secret_body,
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        service = SimpleNamespace(
            token=lambda: "fixture-user-token",
            client=SimpleNamespace(
                http=client, API_URL="https://open.feishu.cn/open-apis",
            ),
        )
        with pytest.raises(FeishuError) as exc:
            AdvancedDocumentAPI(service).call("GET", "/bitable/v1/apps")
        error = str(exc.value)
        assert "HTTP 404" in error
        assert "text/html" in error
        assert "not-found sensitive-example" not in error
        assert "fixture-user-token" not in error
        assert len(requests) == 1


def test_permission_check_query_action_is_read_only(monkeypatch):
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")

    def handle(request):
        assert request.method == "GET"
        assert request.url.path.endswith("/members/auth")
        assert request.url.params["type"] == "docx"
        assert request.url.params["action"] == "view"
        return httpx.Response(200, json={"code": 0, "data": {"auth_result": True}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        service = SimpleNamespace(
            token=lambda: "fixture-user-token",
            client=SimpleNamespace(
                http=client, API_URL="https://open.feishu.cn/open-apis",
            ),
        )
        result = AdvancedDocumentAPI(service).call(
            "GET", "/drive/v1/permissions/DOC123/members/auth",
            params={"type": "docx", "action": "view"},
        )
        assert result["data"]["auth_result"] is True
