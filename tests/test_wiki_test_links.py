"""Wiki URL resolution smoke tests: metadata only, never live network or write."""
from types import SimpleNamespace

import pytest

from bridge.feishu import FeishuError
from scripts.feishu_smoke import parse_document_url
from scripts.inspect_wiki_link import inspect_link
from scripts.wiki_target import resolve_write_test_target


URL = (
    "https://wcnowon1u13m.feishu.cn/wiki/"
    "JxiHwzBSpiNg92kFjZKcmiUJndg?fromScene=spaceOverview"
)


class FakeUserClient:
    def __init__(self, obj_type="docx"):
        self.calls = []
        self.obj_type = obj_type

    def get(self, path, *, params=None, user_access_token=None):
        assert user_access_token == "fake-token"
        self.calls.append((path, params))
        return {"node": {
            "space_id": "space-123",
            "node_token": "JxiHwzBSpiNg92kFjZKcmiUJndg",
            "obj_type": self.obj_type,
            "obj_token": "real-docx-token",
        }}


class FakeService:
    def __init__(self, allowed=True):
        self.allowed = allowed
        self.calls = []

    def require_doc(self, doc_id):
        self.calls.append(("require_doc", doc_id))
        if doc_id != "real-docx-token":
            raise FeishuError("Docx not allowlisted")

    def resolve_wiki_doc(self, node_token):
        self.calls.append(("resolve_wiki_doc", node_token))
        if not self.allowed:
            raise FeishuError("Wiki knowledge space is not allowlisted.")
        return {
            "space_id": "space-123",
            "document_id": "real-docx-token",
            "node_token": node_token,
        }


def test_provided_wiki_link_is_node_token_not_doc_id():
    assert parse_document_url(URL) == (
        "wiki", "JxiHwzBSpiNg92kFjZKcmiUJndg"
    )


def test_read_only_inspection_gets_real_docx_and_space_id():
    client = FakeUserClient()
    data = inspect_link(client, "fake-token", URL)
    assert data == {
        "type": "wiki",
        "node_token": "JxiHwzBSpiNg92kFjZKcmiUJndg",
        "space_id": "space-123",
        "document_id": "real-docx-token",
    }
    assert client.calls == [(
        "/wiki/v2/spaces/get_node",
        {"token": "JxiHwzBSpiNg92kFjZKcmiUJndg"},
    )]


def test_inspection_rejects_non_docx_wiki_node():
    with pytest.raises(FeishuError, match="not a modern Docx"):
        inspect_link(FakeUserClient("sheet"), "fake-token", URL)


def test_full_write_resolves_wiki_only_through_allowed_space():
    service = FakeService()
    data = resolve_write_test_target(service, URL)
    assert data["document_id"] == "real-docx-token"
    assert data["space_id"] == "space-123"
    assert service.calls == [
        ("resolve_wiki_doc", "JxiHwzBSpiNg92kFjZKcmiUJndg")
    ]


def test_unapproved_wiki_node_cannot_be_resolved_for_write():
    service = FakeService(allowed=False)
    with pytest.raises(FeishuError, match="not allowlisted"):
        resolve_write_test_target(service, URL)


def test_direct_docx_still_checks_document_allowlist():
    service = FakeService()
    data = resolve_write_test_target(
        service, "https://tenant.feishu.cn/docx/real-docx-token"
    )
    assert data == {"kind": "docx", "document_id": "real-docx-token"}
    assert service.calls == [("require_doc", "real-docx-token")]


def test_wiki_lookalike_domain_is_rejected():
    with pytest.raises(ValueError, match="Feishu"):
        parse_document_url(
            "https://wcnowon1u13m.feishu.cn.evil.invalid/wiki/token"
        )
