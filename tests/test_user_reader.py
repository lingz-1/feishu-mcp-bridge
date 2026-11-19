"""Mock-only tests for user-scoped Feishu read operations. Never call network."""
from dataclasses import replace

import pytest

from bridge.config import Config
from bridge.feishu import FeishuError
from bridge.user_reader import UserDocumentReader


def config(enabled=True, docs=frozenset({"doc-1"}), spaces=frozenset({"space-1"})):
    return Config(
        "cli-fake", "fake-secret", enabled, docs, spaces,
        "127.0.0.1", 8000,
    )


class FakeManager:
    def get_access_token(self):
        return "fake-user-access-token"


class FakeClient:
    def __init__(self, cfg):
        self.config = cfg
        self.requests = []

    def require_document(self, document_id):
        if document_id not in self.config.allowed_document_ids:
            raise FeishuError("This document ID is not in FEISHU_ALLOWED_DOCUMENT_IDS.")

    def require_space(self, space_id):
        if space_id not in self.config.allowed_space_ids:
            raise FeishuError("This knowledge-space ID is not in FEISHU_ALLOWED_SPACE_IDS.")

    def get(self, path, *, params=None, user_access_token=None):
        assert user_access_token == "fake-user-access-token"
        self.requests.append((path, params))
        if path == "/wiki/v2/spaces":
            return {"items": [
                {"space_id": "space-1", "name": "Approved wiki"},
                {"space_id": "other", "name": "Private other wiki"},
            ]}
        if path == "/wiki/v2/spaces/get_node":
            assert params == {"token": "wiki123"}
            return {"node": {"obj_type": "docx", "obj_token": "doc-1"}}
        if path.endswith("/nodes"):
            return {"items": [{"title": "Page", "obj_token": "doc-1", "obj_type": "docx",
                               "node_token": "wiki123", "has_child": False}]}
        if path.startswith("/docx/v1/documents/"):
            return {"items": [{"block_id": "block-1", "block_type": 2}],
                    "has_more": False}
        raise AssertionError("Unknown mocked path")


def test_user_document_requires_allowlist():
    cfg = config()
    client = FakeClient(cfg)
    reader = UserDocumentReader(cfg, FakeManager(), client)
    assert reader.read_document("doc-1")["items"][0]["block_id"] == "block-1"
    with pytest.raises(FeishuError, match="not in"):
        reader.read_document("other-doc")
    assert len(client.requests) == 1


def test_user_wiki_list_filters_unapproved_spaces():
    cfg = config()
    client = FakeClient(cfg)
    reader = UserDocumentReader(cfg, FakeManager(), client)
    assert reader.list_wikis()["items"] == [
        {"space_id": "space-1", "name": "Approved wiki"}
    ]
    assert reader.list_wiki_nodes("space-1")["items"][0]["title"] == "Page"
    with pytest.raises(FeishuError):
        reader.list_wiki_nodes("unapproved-space")
    assert len(client.requests) == 2


def test_fixed_test_document_resolves_wiki_token():
    cfg = config()
    client = FakeClient(cfg)
    reader = UserDocumentReader(
        cfg, FakeManager(), client,
        test_document_url="https://team.feishu.cn/wiki/wiki123",
    )
    output = reader.read_test_document()
    assert output["document_id"] == "doc-1"
    assert len(client.requests) == 2
    assert client.requests[0][0] == "/wiki/v2/spaces/get_node"


def test_fixed_test_document_is_not_arbitrary_remote_url():
    cfg = config()
    client = FakeClient(cfg)
    reader = UserDocumentReader(
        cfg, FakeManager(), client,
        test_document_url="https://attacker.example/wiki/wiki123",
    )
    with pytest.raises(ValueError, match="Feishu"):
        reader.read_test_document()
    assert not client.requests


def test_no_access_when_disabled():
    cfg = config(enabled=False)
    client = FakeClient(cfg)
    reader = UserDocumentReader(
        cfg, FakeManager(), client,
        test_document_url="https://team.feishu.cn/docx/doc-1",
    )
    with pytest.raises(FeishuError, match="disabled"):
        reader.read_test_document()
    assert not client.requests


def test_no_wiki_list_with_empty_space_allowlist():
    cfg = config(spaces=frozenset())
    client = FakeClient(cfg)
    reader = UserDocumentReader(cfg, FakeManager(), client)
    with pytest.raises(FeishuError, match="No Wiki spaces approved"):
        reader.list_wikis()
    assert not client.requests
