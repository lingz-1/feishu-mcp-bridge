"""Offline media transfer tests. No real Feishu requests or local-file IO."""
from __future__ import annotations

import base64
from types import SimpleNamespace

import httpx
import pytest

from bridge.cloud_media_tools import CloudMediaTransfers
from bridge.feishu import FeishuError


def media(monkeypatch, body=b"hello file"):
    monkeypatch.setenv("FEISHU_ADVANCED_API_ENABLED", "true")
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    records = []

    def handler(request):
        records.append(request)
        assert request.headers["Authorization"] == "Bearer fake-user-token"
        if request.url.path == "/open-apis/drive/v1/medias/upload_all":
            assert request.method == "POST"
            assert b"upload.txt" in request.content
            assert b"hello file" in request.content
            return httpx.Response(200, json={
                "code": 0, "data": {"file_token": "file-token-new"}
            })
        if request.url.path == "/open-apis/drive/v1/medias/m123/download":
            return httpx.Response(200, headers={"content-type": "text/plain"}, content=body)
        raise AssertionError(f"unexpected {request.method} {request.url.path}")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    service = SimpleNamespace(
        token=lambda: "fake-user-token",
        client=SimpleNamespace(
            http=http, API_URL="https://open.feishu.cn/open-apis"
        ),
    )
    return CloudMediaTransfers(service), records, http


def test_download_small_binary_returned_as_base64(monkeypatch):
    transfer, records, client = media(monkeypatch)
    try:
        result = transfer.download("m123")
        assert base64.b64decode(result["base64_data"]) == b"hello file"
        assert result["size_bytes"] == 10
        assert records[0].url.host == "open.feishu.cn"
        assert len(records) == 1
    finally:
        client.close()


def test_download_rejects_large_bytes(monkeypatch):
    transfer, records, client = media(monkeypatch, body=b"X" * 520000)
    try:
        with pytest.raises(FeishuError, match="limit"):
            transfer.download("m123")
    finally:
        client.close()


def test_media_upload_is_previewed_then_single_use(monkeypatch):
    transfer, records, client = media(monkeypatch)
    try:
        data = base64.b64encode(b"hello file").decode("ascii")
        preview = transfer.preview_upload(
            filename="upload.txt", parent_type="docx_file",
            parent_node="doc123", base64_data=data, owner="client1",
        )
        assert preview["status"] == "awaiting_explicit_chat_confirmation"
        assert preview["size_bytes"] == 10
        assert not records
        with pytest.raises(FeishuError):
            transfer.execute_upload(preview["plan_id"], confirmed=False, owner="client1")
        with pytest.raises(FeishuError):
            transfer.execute_upload(preview["plan_id"], confirmed=True, owner="client2")
        assert not records
        result = transfer.execute_upload(
            preview["plan_id"], confirmed=True, owner="client1"
        )
        assert result["uploaded"] is True
        assert result["file_token"] == "file-token-new"
        assert len(records) == 1
        with pytest.raises(FeishuError):
            transfer.execute_upload(preview["plan_id"], confirmed=True, owner="client1")
    finally:
        client.close()


@pytest.mark.parametrize("filename,data", [
    ("../bad", base64.b64encode(b"ok").decode("ascii")),
    ("a.txt", "not--base64"),
    ("a.txt", ""),
    ("a.txt", base64.b64encode(b"Y" * 2000001).decode("ascii")),
])
def test_invalid_media_upload_fails_before_network(monkeypatch, filename, data):
    transfer, records, client = media(monkeypatch)
    try:
        with pytest.raises(FeishuError):
            transfer.preview_upload(
                filename=filename, parent_type="docx_file",
                parent_node="doc123", base64_data=data, owner="client1"
            )
        assert not records
    finally:
        client.close()
