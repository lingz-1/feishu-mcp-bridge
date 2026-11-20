"""Server-level integration: real MCP SDK app and OAuth discovery, fake Feishu."""
from types import SimpleNamespace

from starlette.testclient import TestClient

from scripts import selfhosted_mcp


def test_selfhosted_mcp_boots_and_advertises_authenticated_read_write(monkeypatch, tmp_path):
    public = "https://mcp.example.com/mcp"
    cfg = SimpleNamespace(
        enabled=True, host="127.0.0.1", port=8000,
        allowed_space_ids=frozenset({"test-space"}),
    )
    class FakeService:
        config = cfg
    monkeypatch.setattr(selfhosted_mcp, "load_config", lambda: cfg)
    monkeypatch.setattr(selfhosted_mcp, "make_service", lambda _cfg: FakeService())
    monkeypatch.setenv("MCP_PUBLIC_URL", public)
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")

    app = selfhosted_mcp.build_app()
    with TestClient(app, base_url="https://mcp.example.com") as client:
        anonymous = client.get(
            "/mcp", headers={"Accept": "application/json, text/event-stream"}
        )
        assert anonymous.status_code == 401
        assert "WWW-Authenticate" in anonymous.headers

        metadata = None
        for path in (
            "/.well-known/oauth-protected-resource/mcp",
            "/.well-known/oauth-protected-resource",
        ):
            res = client.get(path)
            if res.status_code == 200:
                value = res.json()
                if value.get("resource") == public:
                    metadata = value
                    break
        assert metadata is not None, "Real SDK did not serve RFC 9728 protected metadata"

        auth = client.get("/.well-known/oauth-authorization-server")
        assert auth.status_code == 200
        record = auth.json()
        assert record["issuer"] == "https://mcp.example.com/"
        assert record["authorization_endpoint"].endswith("/authorize")
        assert record["token_endpoint"].endswith("/token")
        assert record["registration_endpoint"].endswith("/register")
        assert set(("feishu:read", "feishu:write")).issubset(
            record["scopes_supported"]
        )
