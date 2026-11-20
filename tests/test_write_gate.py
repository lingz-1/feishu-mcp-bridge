"""Write approvals are local-only, immutable, expiring and one-time."""
import json
import os
import time
from pathlib import Path

import pytest

from bridge.feishu import FeishuError
from bridge.write_gate import WritePlanGate


class FakeService:
    def __init__(self):
        self.actions = []
    def require_doc(self, doc_id):
        if doc_id != "doc-1":
            raise FeishuError("Document not allowlisted.")
        return doc_id
    def _guard_revision(self, doc_id, revision):
        if revision != 7:
            raise FeishuError("Document changed since preview.")
    def append_blocks(self, document_id, blocks, expected_revision):
        self.actions.append((document_id, blocks, expected_revision))
        return {"written_count": len(blocks), "revision_after": 8}


def args(rev=7):
    return {
        "document_id": "doc-1", "expected_revision": rev,
        "blocks": [{"kind": "paragraph", "text": "Hello MCP"}],
    }


def test_writes_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("FEISHU_MCP_WRITE_ENABLED", raising=False)
    gate = WritePlanGate(FakeService(), tmp_path)
    with pytest.raises(FeishuError, match="disabled"):
        gate.prepare("append_blocks", args())
    assert not list(tmp_path.glob("*"))


def test_preview_no_writes_until_local_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    service = FakeService()
    gate = WritePlanGate(service, tmp_path)
    preview = gate.prepare("append_blocks", args())
    plan_id = preview["plan_id"]
    assert preview["status"] == "awaiting_local_approval"
    assert service.actions == []
    with pytest.raises(FeishuError, match="not approved"):
        gate.execute(plan_id)
    saved = json.loads((tmp_path / (plan_id + ".pending")).read_text(encoding="utf-8"))
    assert saved["payload"]["args"]["blocks"][0]["text"] == "Hello MCP"
    (tmp_path / (plan_id + ".approved")).write_text(saved["digest"], encoding="ascii")
    executed = gate.execute(plan_id)
    assert executed["executed"] is True
    assert executed["result"]["written_count"] == 1
    assert len(service.actions) == 1
    with pytest.raises(FeishuError, match="missing"):
        gate.execute(plan_id)
    assert not list(tmp_path.glob("*.approved"))


def test_prepared_content_change_invalidates_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    service = FakeService()
    gate = WritePlanGate(service, tmp_path)
    plan_id = gate.prepare("append_blocks", args())["plan_id"]
    path = tmp_path / (plan_id + ".pending")
    saved = json.loads(path.read_text(encoding="utf-8"))
    digest = saved["digest"]
    saved["payload"]["args"]["blocks"][0]["text"] = "MALICIOUS"
    path.write_text(json.dumps(saved), encoding="utf-8")
    (tmp_path / (plan_id + ".approved")).write_text(digest, encoding="ascii")
    with pytest.raises(FeishuError, match="corrupted"):
        gate.execute(plan_id)
    assert service.actions == []


def test_revision_change_denies_at_prepare_and_execute(tmp_path, monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    service = FakeService()
    gate = WritePlanGate(service, tmp_path)
    with pytest.raises(FeishuError, match="Document changed"):
        gate.prepare("append_blocks", args(rev=6))
    plan_id = gate.prepare("append_blocks", args())["plan_id"]
    path = tmp_path / (plan_id + ".pending")
    saved = json.loads(path.read_text(encoding="utf-8"))
    (tmp_path / (plan_id + ".approved")).write_text(saved["digest"], encoding="ascii")
    service._guard_revision = lambda doc, rev: (_ for _ in ()).throw(
        FeishuError("Document changed since preview.")
    )
    with pytest.raises(FeishuError, match="Document changed"):
        gate.execute(plan_id)
    assert service.actions == []


def test_expired_plan_never_issues_write(tmp_path, monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    service = FakeService()
    gate = WritePlanGate(service, tmp_path)
    plan_id = gate.prepare("append_blocks", args())["plan_id"]
    path = tmp_path / (plan_id + ".pending")
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["payload"]["expires_at"] = time.time() - 1
    saved["digest"] = gate._digest(saved["payload"])
    path.write_text(json.dumps(saved), encoding="utf-8")
    (tmp_path / (plan_id + ".approved")).write_text(saved["digest"], encoding="ascii")
    with pytest.raises(FeishuError, match="expired"):
        gate.execute(plan_id)
    assert service.actions == []


class WikiBoundService(FakeService):
    def __init__(self):
        super().__init__()
        self.space = "space-1"

    def require_space(self, space_id):
        if space_id != "space-1":
            raise FeishuError("Wiki space not allowed.")

    def _get(self, path, params=None):
        assert path == "/wiki/v2/spaces/get_node"
        assert params == {"token": "node-1"}
        return {"node": {
            "space_id": self.space,
            "node_token": "node-1",
            "obj_type": "docx",
            "obj_token": "doc-1",
        }}

    def delete_root_blocks(self, document_id, block_ids, expected_revision):
        self.actions.append((document_id, block_ids, expected_revision))
        return {"deleted_count": len(block_ids)}


def test_destructive_wiki_plan_rechecks_current_space_after_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    service = WikiBoundService()
    gate = WritePlanGate(service, tmp_path)
    binding = {
        "space_id": "space-1",
        "node_token": "node-1",
        "document_id": "doc-1",
    }
    preview = gate.prepare(
        "delete_blocks",
        {"document_id": "doc-1", "block_ids": ["block-1"],
         "expected_revision": 7},
        wiki_binding=binding,
    )
    plan_id = preview["plan_id"]
    pending = tmp_path / (plan_id + ".pending")
    saved = json.loads(pending.read_text(encoding="utf-8"))
    (tmp_path / (plan_id + ".approved")).write_text(saved["digest"])
    # The user moved the Wiki page OUTSIDE approved space after approval.
    service.space = "outside-space"
    with pytest.raises(FeishuError, match="moved or changed identity"):
        gate.execute(plan_id)
    assert service.actions == []
    assert not (tmp_path / (plan_id + ".approved")).exists()


def test_destructive_wiki_plan_rejects_binding_for_different_document(tmp_path, monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    service = WikiBoundService()
    gate = WritePlanGate(service, tmp_path)
    with pytest.raises(FeishuError, match="does not match"):
        gate.prepare("delete_blocks", {
            "document_id": "doc-1", "block_ids": ["block-1"],
            "expected_revision": 7,
        }, wiki_binding={
            "space_id": "space-1", "node_token": "node-1",
            "document_id": "other-doc",
        })
    assert not service.actions
