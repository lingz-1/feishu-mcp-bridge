"""MCP connection preflight tests never call Feishu or a public tunnel."""
import httpx
import pytest

from bridge.feishu import FeishuError
from scripts.mcp_connection_check import probe


URL = "https://my-mcp.example.com/mcp"
BASE = "https://my-mcp.example.com"


def sample_response(request: httpx.Request) -> httpx.Response:
    assert request.headers.get("authorization") is None
    path = request.url.path
    if path == "/mcp":
        return httpx.Response(401, headers={"WWW-Authenticate": "Bearer"}, json={"error": "unauthorized"})
    if path == "/.well-known/oauth-protected-resource/mcp":
        return httpx.Response(200, json={
            "resource": URL,
            "authorization_servers": [BASE + "/"],
        })
    if path == "/.well-known/oauth-authorization-server":
        return httpx.Response(200, json={
            "issuer": BASE + "/",
            "authorization_endpoint": BASE + "/authorize",
            "token_endpoint": BASE + "/token",
            "registration_endpoint": BASE + "/register",
            "scopes_supported": ["feishu:read", "feishu:write"],
        })
    return httpx.Response(404)


def test_oauth_metadata_and_denied_anonymous_request_are_ready():
    with httpx.Client(transport=httpx.MockTransport(sample_response)) as client:
        assert probe(URL, client=client) == {
            "authenticated": True, "oauth_discovery": True,
            "write_scope_advertised": True,
        }


def test_no_authentication_is_a_blocking_error():
    def insecure(request):
        if request.url.path == "/mcp":
            return httpx.Response(200, text="anonymous tools exposed")
        return sample_response(request)
    with httpx.Client(transport=httpx.MockTransport(insecure)) as client:
        with pytest.raises(FeishuError, match="HTTP 401"):
            probe(URL, client=client)


def test_missing_write_scope_blocks_release():
    def only_read(request):
        response = sample_response(request)
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": BASE + "/",
                "authorization_endpoint": BASE + "/authorize",
                "token_endpoint": BASE + "/token",
                "registration_endpoint": BASE + "/register",
                "scopes_supported": ["feishu:read"],
            })
        return response
    with httpx.Client(transport=httpx.MockTransport(only_read)) as client:
        with pytest.raises(FeishuError, match="feishu:read \\+ feishu:write"):
            probe(URL, client=client)


def test_missing_resource_metadata_does_not_bypass_authentication():
    def no_metadata(request):
        if request.url.path.startswith("/.well-known"):
            return httpx.Response(404)
        return sample_response(request)
    with httpx.Client(transport=httpx.MockTransport(no_metadata)) as client:
        with pytest.raises(FeishuError, match="protected-resource discovery"):
            probe(URL, client=client)


def test_local_probe_requires_401_and_correct_external_resource():
    from scripts.mcp_connection_check import _probe_local
    def mock(request):
        if request.url.path == "/mcp":
            return httpx.Response(401)
        if request.url.path.endswith("oauth-protected-resource/mcp"):
            return httpx.Response(200, json={"resource": URL})
        return httpx.Response(404)
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        _probe_local("http://127.0.0.1:8000/mcp", URL, client=client)


def test_configuration_requires_explicit_user_wiki_write_scopes(monkeypatch):
    from scripts import mcp_connection_check
    from types import SimpleNamespace
    monkeypatch.setattr(mcp_connection_check, "load_dotenv", lambda: None)
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    monkeypatch.setattr(mcp_connection_check, "load_config", lambda: SimpleNamespace(
        enabled=True, allowed_space_ids={"space-1"}, host="127.0.0.1", port=8000,
    ))
    monkeypatch.setattr(mcp_connection_check.OAuthConfig, "from_env", lambda:
        SimpleNamespace(scopes=("docx:document:readonly", "wiki:wiki:readonly", "offline_access")))
    with pytest.raises(FeishuError, match="docx:document, wiki:wiki"):
        mcp_connection_check.validate_config()
