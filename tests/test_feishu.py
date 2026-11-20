"""Tests use mock HTTP only: no real Feishu credentials or network calls."""
import httpx
import pytest

from bridge.config import Config
from bridge.feishu import FeishuClient, FeishuError


def config(*, enabled=True, docs=frozenset({"doc-1"}), spaces=frozenset({"space-1"})):
    return Config(
        app_id="cli-test",
        app_secret="fake-local-secret",
        enabled=enabled,
        allowed_document_ids=docs,
        allowed_space_ids=spaces,
        host="127.0.0.1",
        port=8000,
    )


def mock_transport(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/oauth/v3/token":
        assert request.headers.get("authorization", "").startswith("Basic ")
        assert b"grant_type=client_credentials" in request.content
        return httpx.Response(200, json={"code": 0, "access_token": "fake.jwt", "expires_in": 7200})
    assert request.headers["authorization"] == "Bearer fake.jwt"
    if request.url.path == "/open-apis/wiki/v2/spaces":
        return httpx.Response(200, json={"code": 0, "data": {"items": [
            {"space_id": "space-1", "name": "allowed"},
            {"space_id": "space-2", "name": "not allowed"},
        ]}})
    if request.url.path == "/open-apis/wiki/v2/spaces/space-1/nodes":
        return httpx.Response(200, json={"code": 0, "data": {"items": [
            {"node_token": "node-1", "obj_token": "doc-1", "obj_type": "docx", "title": "Test", "has_child": False},
        ], "has_more": False}})
    if request.url.path == "/open-apis/docx/v1/documents/doc-1/blocks":
        return httpx.Response(200, json={"code": 0, "data": {"items": [
            {"block_id": "block-1", "block_type": 2, "text": {"elements": []}},
        ], "has_more": False}})
    return httpx.Response(404, json={"code": 404, "msg": "not found"})


def test_token_and_spaces_filtered():
    client = FeishuClient(config(), httpx.MockTransport(mock_transport))
    spaces = client.list_spaces()
    assert [s["space_id"] for s in spaces["items"]] == ["space-1"]
    client.close()


def test_read_document():
    client = FeishuClient(config(), httpx.MockTransport(mock_transport))
    assert client.read_document("doc-1")["items"][0]["block_id"] == "block-1"
    assert client.list_nodes("space-1")["items"][0]["obj_token"] == "doc-1"
    client.close()


def test_disallowed_document_does_not_call_network():
    def fail_request(request):
        raise AssertionError("unexpected request")
    client = FeishuClient(config(), httpx.MockTransport(fail_request))
    with pytest.raises(FeishuError, match="not in"):
        client.read_document("someone-else-document")
    with pytest.raises(FeishuError, match="not in"):
        client.list_nodes("someone-else-space")
    client.close()


def test_disabled_guard():
    client = FeishuClient(config(enabled=False), httpx.MockTransport(mock_transport))
    with pytest.raises(FeishuError, match="disabled"):
        client.read_document("doc-1")
    client.close()


def test_empty_allowlists_block_access():
    client = FeishuClient(config(docs=frozenset(), spaces=frozenset()), httpx.MockTransport(mock_transport))
    with pytest.raises(FeishuError):
        client.read_document("doc-1")
    with pytest.raises(FeishuError):
        client.list_spaces()
    client.close()


def test_oauth_http_status_is_actionable_but_never_exposes_secret():
    def fail_auth(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": "invalid_client", "error_description": "fake-local-secret is wrong"},
        )
    client = FeishuClient(config(), httpx.MockTransport(fail_auth))
    with pytest.raises(FeishuError, match=r"HTTP 401, error=invalid_client") as exc:
        client.read_document("doc-1")
    assert "fake-local-secret" not in str(exc.value)
    client.close()


def test_oauth_tls_failure_is_identified():
    def fail_tls(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("CERTIFICATE_VERIFY_FAILED", request=request)
    client = FeishuClient(config(), httpx.MockTransport(fail_tls))
    with pytest.raises(FeishuError, match="TLS certificate verification failed"):
        client.read_document("doc-1")
    client.close()


def test_oauth_timeout_is_identified():
    def fail_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)
    client = FeishuClient(config(), httpx.MockTransport(fail_timeout))
    with pytest.raises(FeishuError, match="timed out"):
        client.read_document("doc-1")
    client.close()


def test_oauth_invalid_scope_reports_numeric_code_without_raw_description():
    def invalid_scope(request: httpx.Request) -> httpx.Response:
        assert b"scope=" not in request.content
        return httpx.Response(400, json={
            "code": 20068,
            "error": "invalid_scope",
            "error_description": "sensitive arbitrary text should not appear",
        })
    client = FeishuClient(config(), httpx.MockTransport(invalid_scope))
    with pytest.raises(FeishuError, match=r"HTTP 400, error=invalid_scope, code=20068") as exc:
        client.read_document("doc-1")
    assert "sensitive arbitrary text" not in str(exc.value)
    client.close()


def test_legacy_tenant_token_request_and_docx_read():
    from dataclasses import replace
    configured = replace(config(), auth_mode="legacy")
    calls = []
    def transport(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/open-apis/auth/v3/tenant_access_token/internal":
            assert request.headers["content-type"].startswith("application/json")
            data = __import__("json").loads(request.content)
            assert data == {"app_id": "cli-test", "app_secret": "fake-local-secret"}
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "t-example", "expire": 7200,
            })
        assert request.headers["authorization"] == "Bearer t-example"
        return httpx.Response(200, json={"code": 0, "data": {"items": [{"block_id": "block-1"}]}})
    client = FeishuClient(configured, httpx.MockTransport(transport))
    assert client.read_document("doc-1")["items"][0]["block_id"] == "block-1"
    assert len(calls) == 2
    client.close()


def test_invalid_auth_mode_fails_closed():
    from dataclasses import replace
    client = FeishuClient(replace(config(), auth_mode="unexpected"), httpx.MockTransport(mock_transport))
    with pytest.raises(FeishuError, match="Invalid FEISHU_AUTH_MODE"):
        client.read_document("doc-1")
    client.close()


def test_user_wiki_directory_http_403_reports_code_without_secret_or_node_ids():
    secret = "private-token-do-not-log"
    def forbidden(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer " + secret
        return httpx.Response(403, json={
            "code": 131006,
            "msg": "private token or tenant metadata must not appear",
        })
    client = FeishuClient(config(), httpx.MockTransport(forbidden))
    try:
        with pytest.raises(FeishuError, match="Wiki list child nodes: HTTP 403, Feishu code=131006") as e:
            client.get("/wiki/v2/spaces/space-1/nodes",
                       user_access_token=secret, params={"page_size": 50})
        assert secret not in str(e.value)
        assert "space-1" not in str(e.value)
        assert "private token or tenant" not in str(e.value)
    finally:
        client.close()


def test_user_wiki_directory_error_in_http_200_is_specific():
    def api_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "code": 99991672,
            "msg": "hidden provider error text",
        })
    client = FeishuClient(config(), httpx.MockTransport(api_error))
    try:
        with pytest.raises(FeishuError, match="Wiki list child nodes: Feishu code=99991672") as e:
            client.get("/wiki/v2/spaces/space-1/nodes",
                       user_access_token="synthetic-token")
        assert "hidden provider error" not in str(e.value)
    finally:
        client.close()


def test_user_wiki_directory_timeout_identifies_step():
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("private-proxy-password", request=request)
    client = FeishuClient(config(), httpx.MockTransport(timeout))
    try:
        with pytest.raises(FeishuError, match="Wiki list child nodes: network timeout") as e:
            client.get("/wiki/v2/spaces/space-1/nodes",
                       user_access_token="synthetic-token")
        assert "private-proxy-password" not in str(e.value)
    finally:
        client.close()
