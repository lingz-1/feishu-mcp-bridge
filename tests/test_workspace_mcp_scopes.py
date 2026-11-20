"""MCP tool scopes are enforced server-side, not just by ChatGPT tool labels."""
from types import SimpleNamespace

import pytest

from bridge import mcp_workspace_tools


class DummyMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def register(fn):
            self.tools[fn.__name__] = fn
            return fn
        return register


class DummyWorkspace:
    calls = []

    def __init__(self, service):
        self.service = service

    def tree(self, query=""):
        return {"items": [{"path": "Java/线程池"}]}

    def append(self, page, markdown, space=""):
        self.calls.append((page, markdown, space))
        return {"updated": True}


class DummyService:
    config = SimpleNamespace(allowed_space_ids=frozenset({"space-1"}))


def build(monkeypatch):
    DummyWorkspace.calls = []
    monkeypatch.setattr(mcp_workspace_tools, "WikiWorkspace", DummyWorkspace)
    mcp = DummyMCP()
    mcp_workspace_tools.install_workspace_tools(
        mcp, DummyService(), require_http_auth=True
    )
    return mcp.tools


def test_anonymous_cannot_read_even_titles(monkeypatch):
    from mcp.server.auth.middleware import auth_context
    monkeypatch.setattr(auth_context, "get_access_token", lambda: None)
    tools = build(monkeypatch)
    assert "Authenticated MCP" in tools["wiki_find_pages"]()["error"]


def test_read_only_mcp_oauth_cannot_write(monkeypatch):
    from mcp.server.auth.middleware import auth_context
    monkeypatch.setattr(auth_context, "get_access_token", lambda:
                        SimpleNamespace(scopes=["feishu:read"]))
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    tools = build(monkeypatch)
    assert tools["wiki_find_pages"]()["items"][0]["path"] == "Java/线程池"
    assert "feishu:write" in tools["wiki_append_page"](
        "Java/线程池", "一段内容"
    )["error"]
    assert DummyWorkspace.calls == []


def test_owner_read_write_grant_can_append_with_no_ids(monkeypatch):
    from mcp.server.auth.middleware import auth_context
    monkeypatch.setattr(auth_context, "get_access_token", lambda:
                        SimpleNamespace(scopes=["feishu:read", "feishu:write"]))
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    tools = build(monkeypatch)
    result = tools["wiki_append_page"]("Java/线程池", "补充内容")
    assert result["updated"] is True
    assert DummyWorkspace.calls == [("Java/线程池", "补充内容", "")]


def test_local_operator_switch_blocks_write_even_with_oauth_scope(monkeypatch):
    from mcp.server.auth.middleware import auth_context
    monkeypatch.setattr(auth_context, "get_access_token", lambda:
                        SimpleNamespace(scopes=["feishu:read", "feishu:write"]))
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "false")
    tools = build(monkeypatch)
    assert "MCP writes disabled" in tools["wiki_append_page"](
        "Java/线程池", "补充内容"
    )["error"]
    assert DummyWorkspace.calls == []
