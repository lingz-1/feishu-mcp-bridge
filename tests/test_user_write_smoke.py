"""Offline tests for local Feishu user write smoke. Never sends real writes."""
import httpx
import pytest

from bridge.feishu import FeishuError
from scripts.user_write_smoke import (
    append_once,
    make_text_block,
    prepare_document_id,
)

TEST_URL = "https://example.feishu.cn/docx/doc-1"


class FakeAPI:
    API_URL = "https://open.feishu.cn/open-apis"

    def __init__(self, revision=5, result_matches=True):
        self.revision = revision
        self.result_matches = result_matches
        self.calls = []

    def require_document(self, document_id):
        if document_id != "doc-1":
            raise FeishuError("Document not allowlisted.")

    def get(self, path, *, user_access_token):
        assert user_access_token == "fake-user-token"
        self.calls.append(path)
        if path == "/docx/v1/documents/doc-1":
            return {"document": {"revision_id": self.revision}}
        if path == "/docx/v1/documents/doc-1/blocks/created-1":
            content = "smoke-test" if self.result_matches else "unexpected"
            return {
                "block": {
                    "text": {
                        "elements": [{"text_run": {"content": content}}]
                    }
                }
            }
        raise AssertionError("Unexpected GET: " + path)


def test_writer_only_accepts_explicit_allowlisted_docx():
    assert prepare_document_id(TEST_URL, frozenset({"doc-1"})) == "doc-1"
    with pytest.raises(FeishuError, match="explicitly"):
        prepare_document_id(TEST_URL, frozenset())
    with pytest.raises(FeishuError, match="direct /docx"):
        prepare_document_id(
            "https://example.feishu.cn/wiki/node-1",
            frozenset({"node-1"}),
        )


def test_builds_one_plaintext_paragraph_and_rejects_unsafe_length():
    assert make_text_block("hello") == {
        "block_type": 2,
        "text": {"elements": [{"text_run": {"content": "hello"}}], "style": {}},
    }
    with pytest.raises(FeishuError):
        make_text_block("")
    with pytest.raises(FeishuError):
        make_text_block("a" * 201)


def test_append_one_block_checks_revision_and_reads_back():
    api = FakeAPI()
    count = []
    def receive(request):
        count.append(request)
        assert request.method == "POST"
        assert request.url.path == (
            "/open-apis/docx/v1/documents/doc-1/blocks/doc-1/children"
        )
        assert request.url.params["document_revision_id"] == "5"
        assert len(request.url.params["client_token"]) == 36
        assert request.headers["Authorization"] == "Bearer fake-user-token"
        import json
        payload = json.loads(request.content)
        assert payload["index"] == -1
        assert payload["children"] == [make_text_block("smoke-test")]
        return httpx.Response(200, json={
            "code": 0,
            "data": {
                "children": [{"block_id": "created-1"}],
                "document_revision_id": 6,
            },
        })
    output = append_once(
        api, "fake-user-token", "doc-1", "smoke-test",
        transport=httpx.MockTransport(receive),
    )
    assert output["read_back_matches"] is True
    assert output["revision_before"] == 5
    assert output["revision_after"] == 6
    assert len(count) == 1
    assert api.calls == [
        "/docx/v1/documents/doc-1",
        "/docx/v1/documents/doc-1/blocks/created-1",
    ]


def test_write_stops_before_post_if_revision_missing():
    api = FakeAPI(revision=None)
    with pytest.raises(FeishuError, match="revision"):
        append_once(
            api, "fake-user-token", "doc-1", "smoke-test",
            transport=httpx.MockTransport(
                lambda request: pytest.fail("Must not issue POST")
            ),
        )
    assert api.calls == ["/docx/v1/documents/doc-1"]


def test_write_does_not_retry_after_ambiguous_timeout():
    api = FakeAPI()
    calls = []
    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("simulated", request=request)
    with pytest.raises(FeishuError, match="DO NOT retry"):
        append_once(
            api, "fake-user-token", "doc-1", "smoke-test",
            transport=httpx.MockTransport(timeout),
        )
    assert len(calls) == 1


def test_write_surfaces_numeric_permission_error_only():
    api = FakeAPI()
    def forbidden(request):
        return httpx.Response(403, json={
            "code": 1770032,
            "msg": "do not leak raw remote error contents",
        })
    with pytest.raises(FeishuError, match="code=1770032") as error:
        append_once(
            api, "fake-user-token", "doc-1", "smoke-test",
            transport=httpx.MockTransport(forbidden),
        )
    assert "do not leak" not in str(error.value)
