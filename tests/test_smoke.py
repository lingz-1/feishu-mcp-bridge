from types import SimpleNamespace

import pytest

from scripts.feishu_smoke import parse_document_url, resolve_docx_id
from bridge.feishu import FeishuError


def test_parse_docx_url():
    assert parse_document_url("https://team.feishu.cn/docx/doxc123?from=copy") == ("docx", "doxc123")


def test_parse_wiki_url():
    assert parse_document_url("https://team.feishu.cn/wiki/wik123") == ("wiki", "wik123")


@pytest.mark.parametrize("url", [
    "http://team.feishu.cn/docx/doxc123",
    "https://evil.example/docx/abc",
    "https://team.feishu.cn/share/abc",
    "https://team.feishu.cn/docx/..",
])
def test_reject_unknown_url(url):
    with pytest.raises(ValueError):
        parse_document_url(url)


def test_resolve_wiki_docx():
    class Client:
        def get(self, path, *, params=None):
            assert path == "/wiki/v2/spaces/get_node"
            assert params == {"token": "wik123"}
            return {"node": {"obj_type": "docx", "obj_token": "doxc123"}}

    assert resolve_docx_id(Client(), "wiki", "wik123") == "doxc123"


def test_reject_non_docx_wiki():
    class Client:
        def get(self, path, *, params=None):
            return {"node": {"obj_type": "sheet", "obj_token": "sht123"}}

    with pytest.raises(FeishuError):
        resolve_docx_id(Client(), "wiki", "wik123")
