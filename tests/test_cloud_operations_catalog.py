"""Named Feishu operation tools retain authentication and one-time approvals."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from bridge.cloud_operations_catalog import (
    OPERATIONS, render_path, describe_operations, install_catalog_tools,
)
from bridge.feishu import FeishuError
from bridge.mcp_advanced_api import parse_json_object


class FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def register(fn):
            assert fn.__name__ not in self.tools, fn.__name__
            self.tools[fn.__name__] = fn
            return fn
        return register


class FakeAPI:
    def __init__(self):
        self.calls = []

    def call(self, method, path, **kwargs):
        self.calls.append(("get", method, path, kwargs))
        return {"ok": True, "path": path}

    def prepare(self, **kwargs):
        self.calls.append(("preview", kwargs))
        return {"status": "awaiting_explicit_chat_confirmation"}


def install():
    app = FakeMCP()
    api = FakeAPI()
    auth_calls = []

    def auth(writing=False):
        auth_calls.append(writing)
        return "fake-client"

    def safe(fn):
        try:
            return fn()
        except FeishuError as exc:
            return {"error": str(exc)}

    install_catalog_tools(app, api, caller_identity=auth, safe=safe)
    return app.tools, api, auth_calls


def test_every_named_tool_has_unique_name_and_metadata():
    names = [x.name for x in OPERATIONS]
    assert len(names) >= 50
    assert len(names) == len(set(names))
    assert len(describe_operations()) == len(OPERATIONS)
    assert all(name.startswith("feishu_") for name in
               ("feishu_" + x.name for x in OPERATIONS))


def test_read_only_operation_cannot_be_invoked_as_arbitrary_endpoint():
    tools, api, calls = install()
    result = tools["feishu_base_list_records"](
        '{"app_token":"APP123","table_id":"TBL123"}',
        '{"page_size":20}'
    )
    assert result["ok"]
    assert result["path"] == "/bitable/v1/apps/APP123/tables/TBL123/records"
    assert calls == [False]
    assert api.calls[0][0] == "get"
    assert api.calls[0][3]["params"] == {"page_size": 20}


def test_write_operation_prepares_without_immediate_mutation():
    tools, api, calls = install()
    result = tools["feishu_base_create_record"](
        '{"app_token":"APP123","table_id":"TBL123"}',
        "{}",
        '{"fields":{"Title":"hello"}}',
    )
    assert result["status"] == "awaiting_explicit_chat_confirmation"
    assert calls == [True]
    assert len(api.calls) == 1
    assert api.calls[0][0] == "preview"
    assert api.calls[0][1]["owner"] == "fake-client"
    assert api.calls[0][1]["body"]["fields"]["Title"] == "hello"


@pytest.mark.parametrize("values", [
    {}, {"app_token": "APP123"}, {"app_token": "APP123", "table_id": "A/B"},
    {"app_token": "APP123", "table_id": "TBL123", "extra":"other"},
])
def test_missing_and_malicious_resource_identifiers_are_rejected(values):
    op = next(x for x in OPERATIONS if x.name == "base_list_records")
    with pytest.raises(FeishuError):
        render_path(op, values)


def test_named_tools_handle_query_json_errors_without_side_effects():
    tools, api, calls = install()
    result = tools["feishu_base_list_records"](
        '{"app_token":"APP123","table_id":"TBL123"}',
        '[1,2,3]'
    )
    assert "error" in result and not api.calls
    assert calls == []
