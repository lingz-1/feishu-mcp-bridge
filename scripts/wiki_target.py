"""Resolve an explicitly supplied Feishu /wiki/ or /docx/ test link.

Wiki's URL token is a *node_token*, not a Docx document_id.
Wiki writes require node-space ownership to be verified against the
operator's FEISHU_ALLOWED_SPACE_IDS before returning the underlying Docx ID.
"""
from __future__ import annotations

from bridge.doc_operations import FeishuDocService
from scripts.feishu_smoke import parse_document_url


def resolve_write_test_target(service: FeishuDocService, url: str) -> dict:
    kind, token = parse_document_url(url)
    if kind == "docx":
        service.require_doc(token)
        return {"kind": "docx", "document_id": token}
    resolved = service.resolve_wiki_doc(token)
    return {
        "kind": "wiki",
        "node_token": token,
        "space_id": resolved["space_id"],
        "document_id": resolved["document_id"],
    }
