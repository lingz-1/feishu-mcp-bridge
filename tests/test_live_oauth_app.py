"""Exercise the real MCPServer-created Starlette OAuth discovery route."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient

from scripts import selfhosted_mcp


def test_real_build_app_uses_public_pkce_metadata(monkeypatch, tmp_path):
    url = "https://bridge.example.com/mcp"
    provider = SimpleNamespace(
        base_url="https://bridge.example.com",
        public_mcp_url=url,
        allowed_scopes=["feishu:read", "feishu:write"],
        clients={}, access={}, refresh={},
    )
    monkeypatch.setenv("MCP_PUBLIC_URL", url)
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    monkeypatch.setattr(selfhosted_mcp, "LocalApprovalProvider", lambda **kwargs: provider)
    monkeypatch.setattr(
        selfhosted_mcp,
        "load_config",
        lambda: SimpleNamespace(enabled=True, host="127.0.0.1", port=8000),
    )
    monkeypatch.setattr(selfhosted_mcp, "make_service", lambda config: object())
    monkeypatch.setattr(selfhosted_mcp, "install_workspace_tools", lambda *args, **kwargs: None)
    monkeypatch.setattr(selfhosted_mcp, "__file__", str(tmp_path / "scripts" / "selfhosted_mcp.py"))
    (tmp_path / ".secrets").mkdir(parents=True)
    app = selfhosted_mcp.build_app()

    async def check():
        async with AsyncClient(transport=ASGITransport(app=app),
                               base_url="http://127.0.0.1:8000") as client:
            response = await client.get("/.well-known/oauth-authorization-server")
            assert response.status_code == 200, response.text
            metadata = response.json()
            assert metadata["issuer"] == "https://bridge.example.com/"
            assert metadata["token_endpoint_auth_methods_supported"] == ["none"]
            assert metadata["code_challenge_methods_supported"] == ["S256"]
            assert response.headers["X-Feishu-Bridge-Metadata"] == "public-pkce-v2"
    asyncio.run(check())
