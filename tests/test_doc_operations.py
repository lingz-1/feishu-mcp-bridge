"""All tests are local MockTransport; no Feishu credentials or live mutation."""
import json
from urllib.parse import parse_qs

import httpx
import pytest

from bridge.config import Config
from bridge.doc_operations import (
    FeishuDocService, block_content, validate_title
)
from bridge.feishu import FeishuClient, FeishuError


def cfg(docs=frozenset({"doc-1"}), spaces=frozenset({"space-1"})):
    return Config(
        "cli-test", "fake-secret", True,
        docs, spaces, "127.0.0.1", 8000,
    )


class FakeManager:
    def get_access_token(self):
        return "user-test-token"
    def close(self):
        pass


def make_service(records, *, docs=frozenset({"doc-1"}), spaces=frozenset({"space-1"}), folders=frozenset({"folder-1"})):
    history = []
    def respond(request):
        history.append(request)
        assert request.headers["Authorization"] == "Bearer user-test-token"
        key = (request.method, request.url.path)
        if key not in records:
            raise AssertionError("Unexpected HTTP request: " + str(key))
        response = records[key]
        if callable(response):
            response = response(request)
        return httpx.Response(200, json={"code": 0, "data": response})
    client = FeishuClient(cfg(docs, spaces), transport=httpx.MockTransport(respond))
    service = FeishuDocService(
        cfg(docs, spaces), FakeManager(), client,
        allowed_folder_tokens=folders,
    )
    return service, history


META = ("GET", "/open-apis/docx/v1/documents/doc-1")
ROOT = ("GET", "/open-apis/docx/v1/documents/doc-1/blocks/doc-1")
BLOCK = ("GET", "/open-apis/docx/v1/documents/doc-1/blocks/blk-1")
CREATE = ("POST", "/open-apis/docx/v1/documents/doc-1/blocks/doc-1/children")
PATCH = ("PATCH", "/open-apis/docx/v1/documents/doc-1/blocks/blk-1")
BATCH = ("PATCH", "/open-apis/docx/v1/documents/doc-1/blocks/batch_update")
DELETE = ("DELETE", "/open-apis/docx/v1/documents/doc-1/blocks/doc-1/children/batch_delete")


def test_read_metadata_nested_revision_blocks_and_plaintext():
    s, history = make_service({
        META: {"document": {"revision_id": 7, "title": "Test", "document_id": "doc-1"}},
        ("GET", "/open-apis/docx/v1/documents/doc-1/blocks"): {
            "items": [{"block_id": "blk-1"}], "has_more": False
        },
        ("GET", "/open-apis/docx/v1/documents/doc-1/raw_content"): {
            "content": "Hello world"
        },
    })
    assert s.get_meta("doc-1")["revision_id"] == 7
    assert s.get_blocks("doc-1")["items"][0]["block_id"] == "blk-1"
    assert s.get_raw_text("doc-1")["content"] == "Hello world"
    assert len(history) == 3


def test_append_multiple_blocks_with_expected_revision():
    def respond(req):
        data = json.loads(req.content)
        assert req.url.params["document_revision_id"] == "7"
        assert len(req.url.params["client_token"]) == 36
        assert data["index"] == -1
        assert data["children"] == [
            block_content("heading1", "Section"), block_content("paragraph", "Details")
        ]
        return {
            "children": [{"block_id": "new-1"}, {"block_id": "new-2"}],
            "document_revision_id": 8,
        }
    s, history = make_service({
        META: {"document": {"document_id": "doc-1", "revision_id": 7}},
        CREATE: respond,
    })
    result = s.append_blocks("doc-1", [
        {"kind": "heading1", "text": "Section"},
        {"kind": "paragraph", "text": "Details"},
    ], 7)
    assert result["block_ids"] == ["new-1", "new-2"]
    assert result["revision_after"] == 8
    assert [req.method for req in history] == ["GET", "POST"]


def test_stale_revision_refuses_write():
    s, history = make_service({
        META: {"document": {"document_id": "doc-1", "revision_id": 9}},
    })
    with pytest.raises(FeishuError, match="Document changed"):
        s.append_blocks("doc-1", [{"kind": "paragraph", "text": "x"}], 7)
    assert [r.method for r in history] == ["GET"]


def test_replace_checks_original_and_preserves_text_run_style():
    def patch(req):
        body = json.loads(req.content)
        elements = body["update_text_elements"]["elements"]
        assert elements == [{"text_run": {
            "content": "After", "text_element_style": {"bold": True}
        }}]
        return {"document_revision_id": 8}
    records = {
        META: {"document": {"document_id": "doc-1", "revision_id": 7}},
        BLOCK: {"block": {"block_type": 2, "text": {
            "elements": [{"text_run": {
                "content": "Before", "text_element_style": {"bold": True}
            }}]
        }}},
        PATCH: patch,
    }
    s, history = make_service(records)
    assert s.replace_plain_block("doc-1", "blk-1", "Before", "After", 7)["updated"]
    assert [r.method for r in history] == ["GET", "GET", "PATCH"]


def test_replacement_does_not_destroy_mixed_rich_text():
    s, history = make_service({
        META: {"document": {"document_id": "doc-1", "revision_id": 7}},
        BLOCK: {"block": {"block_type": 2, "text": {
            "elements": [{"text_run": {"content": "A"}}, {"text_run": {"content": "B"}}]
        }}},
    })
    with pytest.raises(FeishuError, match="mixed rich text"):
        s.replace_plain_block("doc-1", "blk-1", "AB", "New", 7)
    assert all(r.method == "GET" for r in history)


def test_delete_exact_contiguous_root_blocks():
    def deletion(req):
        assert json.loads(req.content) == {"start_index": 1, "end_index": 3}
        return {"document_revision_id": 8}
    s, history = make_service({
        META: {"document": {"document_id": "doc-1", "revision_id": 7}},
        ROOT: {"block": {"block_id": "doc-1", "children": [
            "blk-0", "blk-1", "blk-2", "blk-3"
        ]}},
        DELETE: deletion,
    })
    result = s.delete_root_blocks("doc-1", ["blk-1", "blk-2"], 7)
    assert result["deleted_count"] == 2
    assert [r.method for r in history] == ["GET", "GET", "DELETE"]


def test_delete_disjoint_blocks_does_not_write():
    s, history = make_service({
        META: {"document": {"document_id": "doc-1", "revision_id": 7}},
        ROOT: {"block": {"children": ["blk-1", "blk-2", "blk-3"]}},
    })
    with pytest.raises(FeishuError, match="consecutive"):
        s.delete_root_blocks("doc-1", ["blk-1", "blk-3"], 7)
    assert all(r.method == "GET" for r in history)


def test_create_wiki_doc_only_allowed_space_and_returns_doc_id():
    def created(req):
        assert json.loads(req.content) == {"obj_type": "docx", "node_type": "origin", "title": "Interview Q&A"}
        return {"node": {
            "space_id": "space-1", "node_token": "wiki-new",
            "obj_token": "doc-new", "title": "Interview Q&A",
        }}
    s, history = make_service({
        ("POST", "/open-apis/wiki/v2/spaces/space-1/nodes"): created,
    })
    info = s.create_wiki_doc("space-1", "Interview Q&A")
    assert info["document_id"] == "doc-new"
    assert "doc-new" in s.created_document_ids
    with pytest.raises(FeishuError):
        s.create_wiki_doc("wrong-space", "No")
    assert len(history) == 1


def test_create_doc_only_in_allowed_folder():
    s, history = make_service({
        ("POST", "/open-apis/docx/v1/documents"): {
            "document": {"document_id": "new-doc", "title": "Notes"}
        },
    })
    assert s.create_doc("folder-1", "Notes")["document_id"] == "new-doc"
    with pytest.raises(FeishuError, match="FEISHU_ALLOWED_FOLDER_TOKENS"):
        s.create_doc("outside-folder", "Outside")
    assert len(history) == 1


def test_batch_update_guards_single_run_and_revision():
    def update(req):
        assert json.loads(req.content) == {
            "requests": [{
                "block_id": "blk-1",
                "update_text_elements": {
                    "elements": [{"text_run": {"content": "Updated"}}]
                },
            }]
        }
        return {"document_revision_id": 8}
    s, history = make_service({
        META: {"document": {"document_id": "doc-1", "revision_id": 7}},
        BLOCK: {"block": {"block_type": 2, "text": {
            "elements": [{"text_run": {"content": "Original"}}]
        }}},
        BATCH: update,
    })
    result = s.batch_replace_plain_blocks("doc-1", [{
        "block_id": "blk-1",
        "expected_old_text": "Original",
        "new_text": "Updated",
    }], 7)
    assert result["updated_count"] == 1
    assert [r.method for r in history] == ["GET", "GET", "PATCH"]


def test_invalid_text_or_disallowed_id_never_reaches_api():
    s, history = make_service({})
    with pytest.raises(FeishuError):
        s.append_blocks("outside", [{"kind": "paragraph", "text": "x"}], 1)
    with pytest.raises(FeishuError):
        s.append_blocks("doc-1", [{"kind": "unknown", "text": "x"}], 1)
    assert not history
