"""Regression: Wiki text must not collide with MCP's tool-result content envelope.

The Workspace.read() internal contract still returns {"content": ...}; only
the public MCP tool translates that field to "body_text".
"""
from __future__ import annotations

from types import SimpleNamespace

from bridge import mcp_workspace_tools
from bridge.feishu import FeishuError


class FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def register(fn):
            self.tools[fn.__name__] = fn
            return fn
        return register


class FakeWorkspace:
    def __init__(self, text="This is a document.", error=None):
        self.text = text
        self.error = error
        self.read_calls = []

    def read(self, page, *, space=""):
        self.read_calls.append((page, space))
        if self.error:
            raise self.error
        return {
            "space_id": "space-1", "path": page, "title": page,
            "type": "docx", "is_document": True,
            "content": self.text, "truncated": False,
        }


def build_test_tool(monkeypatch, workspace):
    mcp = FakeMCP()
    fake_service = SimpleNamespace(config=SimpleNamespace(allowed_space_ids={"space-1"}))
    monkeypatch.setattr(mcp_workspace_tools, "WikiWorkspace", lambda _: workspace)
    mcp_workspace_tools.install_workspace_tools(mcp, fake_service, require_http_auth=False)
    return mcp.tools["wiki_read_page"]


def test_mcp_text_read_uses_nonreserved_body_text_key(monkeypatch):
    workspace = FakeWorkspace("中文正文。\nSecond line.")
    read = build_test_tool(monkeypatch, workspace)
    result = read(page="Java/线程池", space="space-1")
    assert result["body_text"] == "中文正文。\nSecond line."
    assert result["path"] == "Java/线程池"
    assert result["truncated"] is False
    assert "content" not in result  # MCP adapters own the envelope-level content field.
    assert workspace.read_calls == [("Java/线程池", "space-1")]


def test_mcp_text_read_error_remains_visible(monkeypatch):
    read = build_test_tool(monkeypatch, FakeWorkspace(error=FeishuError("Wiki page not found.")))
    assert read(page="missing") == {"error": "Wiki page not found."}
