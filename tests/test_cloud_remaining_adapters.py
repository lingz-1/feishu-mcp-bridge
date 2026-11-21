"""New Feishu JSON/async/binary adapters: offline checks only.

No real Feishu files or credentials are used here.
"""
import base64
from types import SimpleNamespace

import httpx
import pytest

from bridge.cloud_operations_catalog import OPERATIONS, render_path, install_catalog_tools
from bridge.cloud_media_tools import CloudMediaTransfers
from bridge.cloud_scope_audit import scope_report
from bridge.feishu import FeishuError
from bridge.mcp_advanced_api import validate_path


def test_named_endpoints_are_unique_and_cover_remaining_families():
    names = [op.name for op in OPERATIONS]
    assert len(names) >= 95
    assert len(names) == len(set(names))
    for name in ("wiki_move_node", "wiki_update_setting", "base_batch_delete_records",
                 "sheets_batch_update_sheets", "drive_create_import_task",
                 "drive_get_import_task", "drive_create_export_task",
                 "drive_get_export_task", "docs_update_permission_member",
                 "slides_create_presentation", "slides_get_presentation",
                 "slides_add_slide"):
        assert name in names
    assert validate_path("/slides_ai/v1/xml_presentations/example") == (
        "/slides_ai/v1/xml_presentations/example"
    )
    with pytest.raises(FeishuError):
        validate_path("/slides_ai/v1/../../auth")
    slide = next(op for op in OPERATIONS if op.name == "slides_add_slide")
    assert render_path(slide, {"xml_presentation_id": "PRES123"}) == (
        "/slides_ai/v1/xml_presentations/PRES123/slide"
    )
    with pytest.raises(FeishuError):
        render_path(slide, {"xml_presentation_id": "https://evil.site/"})


def test_extended_named_tools_route_reads_and_preview_writes():
    class MCP:
        tools = None

        def __init__(self):
            self.tools = {}

        def tool(self):
            def register(fn):
                assert fn.__name__ not in self.tools
                self.tools[fn.__name__] = fn
                return fn
            return register

    class API:
        calls = None

        def __init__(self):
            self.calls = []

        def call(self, *args, **kwargs):
            self.calls.append(("read", args, kwargs))
            return {"ok": True}

        def prepare(self, **kwargs):
            self.calls.append(("preview", kwargs))
            return {"status": "awaiting_explicit_chat_confirmation"}

    mcp, api = MCP(), API()
    identities = []

    def who(writing=False):
        identities.append(writing)
        return "user-session"

    install_catalog_tools(mcp, api, caller_identity=who, safe=lambda fn: fn())
    assert mcp.tools["feishu_drive_get_export_task"]('{"ticket":"T123"}') == {"ok": True}
    assert api.calls[0] == (
        "read", ("GET", "/drive/v1/export_tasks/T123"),
        {"params": {}, "identity": "user"},
    )
    assert mcp.tools["feishu_slides_add_slide"](
        '{"xml_presentation_id":"SL123"}', "{}",
        '{"content":"<slide/>"}'
    )["status"] == "awaiting_explicit_chat_confirmation"
    assert api.calls[1][0] == "preview"
    assert api.calls[1][1]["owner"] == "user-session"
    assert api.calls[1][1]["body"] == {"content": "<slide/>"}
    assert identities == [False, True]


def test_scope_report_distinguishes_limited_transports():
    report = scope_report()
    by = {row["scope"]: row for row in report["scopes"]}
    assert report["named_json_operations"] == len(OPERATIONS)
    assert by["drive:file:upload"]["status"] == "bounded_binary_tool"
    assert by["docs:document:export"]["status"] == "async_json_with_bounded_binary"
    assert by["slides:presentation:read"]["status"] == "slides_ai_json_unverified"
    assert "feishu_drive_get_export_task" in by["drive:export:readonly"]["named_tools"]


def test_drive_file_upload_and_export_download_are_bounded(monkeypatch):
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    requests = []

    def handle(request):
        assert request.headers["authorization"] == "Bearer only-user-token"
        requests.append(request)
        if request.url.path == "/open-apis/drive/v1/files/upload_all":
            assert request.method == "POST"
            assert b"explorer" in request.content
            assert b"report.txt" in request.content
            assert b"hello" in request.content
            return httpx.Response(200, json={"code": 0, "data": {"file_token": "FTOKEN"}})
        if request.url.path == "/open-apis/drive/v1/export_tasks/file/ETOKEN/download":
            return httpx.Response(200, headers={"content-type": "application/pdf"},
                                  content=b"%PDF-1.4\n")
        raise AssertionError("Unexpected Feishu endpoint: " + request.url.path)

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        service = SimpleNamespace(
            token=lambda: "only-user-token",
            client=SimpleNamespace(API_URL="https://open.feishu.cn/open-apis", http=http),
        )
        transfer = CloudMediaTransfers(service)
        p = transfer.preview_upload(
            filename="report.txt", parent_type="explorer",
            parent_node="FOLDER123", base64_data=base64.b64encode(b"hello").decode(),
            owner="alice", resource="file",
        )
        assert p["resource"] == "file"
        assert not requests
        with pytest.raises(FeishuError):
            transfer.execute_upload(
                p["plan_id"], confirmed=True, owner="alice",
                expected_resource="media",
            )
        assert not requests
        result = transfer.execute_upload(
            p["plan_id"], confirmed=True, owner="alice",
            expected_resource="file",
        )
        assert result["file_token"] == "FTOKEN"
        assert result["resource"] == "file"
        with pytest.raises(FeishuError):
            transfer.execute_upload(p["plan_id"], confirmed=True, owner="alice")
        binary = transfer.download("ETOKEN", resource="export")
        assert base64.b64decode(binary["base64_data"]) == b"%PDF-1.4\n"
        assert binary["content_type"] == "application/pdf"
        assert len(requests) == 2


def test_drive_file_upload_rejects_wrong_parent_and_unsafe_data(monkeypatch):
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    transfer = CloudMediaTransfers(SimpleNamespace())
    with pytest.raises(FeishuError, match="parent_type=explorer"):
        transfer.preview_upload(
            filename="x", parent_type="docx_file", parent_node="TOKEN",
            base64_data="eA==", owner="alice", resource="file",
        )
    with pytest.raises(FeishuError):
        transfer.preview_upload(
            filename="../passwords", parent_type="explorer", parent_node="TOKEN",
            base64_data="eA==", owner="alice", resource="file",
        )


def test_documented_wiki_docx_drive_routes_and_no_phantom_wiki_actions():
    registry = {op.name: op for op in OPERATIONS}
    assert "wiki_get_setting" not in registry
    assert "wiki_get_member" not in registry
    assert "wiki_update_member" not in registry
    assert len(registry) == len(OPERATIONS) >= 103
    assert registry["wiki_create_space"].template == "/wiki/v2/spaces"
    assert registry["wiki_get_task"].template == "/wiki/v2/tasks/{task_id}"
    assert registry["wiki_delete_member"].method == "DELETE"
    assert registry["docx_get_raw_content"].method == "GET"
    assert registry["docx_list_child_blocks"].method == "GET"
    assert registry["docx_create_descendant_blocks"].method == "POST"
    assert registry["docx_batch_update_blocks"].method == "PATCH"
    assert registry["docx_convert_blocks"].template == "/docx/v1/documents/blocks/convert"
    assert registry["drive_copy_file_v1"].template == "/drive/v1/files/{file_token}/copy"
    assert registry["drive_move_file"].template == "/drive/v1/files/{file_token}/move"
    assert registry["drive_delete_file"].risk == "destructive"
