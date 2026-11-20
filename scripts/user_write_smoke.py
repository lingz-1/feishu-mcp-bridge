"""Controlled local Feishu Docx append smoke test (never exposed as MCP tool).

Dry run by default. Real mutation requires an explicitly allowlisted document,
--execute, and interactive confirmation. A revision guard avoids blind writes.
Only one simple paragraph is appended; existing blocks are never deleted/edited.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import uuid

import httpx

from bridge.config import load_config
from bridge.feishu import FeishuClient, FeishuError
from bridge.user_oauth import OAuthConfig, UserTokenManager
from scripts.feishu_smoke import parse_document_url

_MAX_TEXT = 200
_WRITE_TEXT = "MCP Bridge 写入联调：追加段落成功（测试文档）。"


def prepare_document_id(url: str, allowed: frozenset[str]) -> str:
    kind, document_id = parse_document_url(url)
    if kind != "docx":
        raise FeishuError(
            "Write smoke requires a direct /docx/ test-document URL, not a Wiki URL."
        )
    if document_id not in allowed:
        raise FeishuError(
            "Test document ID must be explicitly included in FEISHU_ALLOWED_DOCUMENT_IDS."
        )
    return document_id


def make_text_block(text: str) -> dict:
    if not text or len(text) > _MAX_TEXT or any(
        ord(c) < 32 and c not in ("\n", "\t") for c in text
    ):
        raise FeishuError("Test paragraph must be printable and 1-200 characters.")
    return {
        "block_type": 2,
        "text": {
            "elements": [{"text_run": {"content": text}}],
            "style": {},
        },
    }


def _safe_response_error(response: httpx.Response) -> FeishuError:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    code = payload.get("code")
    safe_code = code if type(code) is int else "unavailable"
    return FeishuError(
        f"Feishu Docx append rejected: HTTP {response.status_code}, code={safe_code}. "
        "Check user write scope, document edit permission and revision."
    )


def append_once(
    api: FeishuClient,
    user_token: str,
    document_id: str,
    text: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Append one paragraph with a revision guard and verify the new block.

    If the POST is timed out or a server response was lost, do NOT retry:
    it may already have modified the document. Inspect the test document first.
    """
    api.require_document(document_id)
    info = api.get(
        f"/docx/v1/documents/{document_id}",
        user_access_token=user_token,
    )
    revision = (info.get("document") or {}).get("revision_id")
    if type(revision) is not int or revision < 0:
        raise FeishuError("Could not determine document revision before writing.")

    body = {"index": -1, "children": [make_text_block(text)]}
    path = (
        f"/docx/v1/documents/{document_id}/blocks/"
        f"{document_id}/children"
    )
    params = {
        "document_revision_id": revision,
        "client_token": str(uuid.uuid4()),
    }
    with httpx.Client(timeout=20, follow_redirects=False, transport=transport) as http:
        try:
            response = http.post(
                api.API_URL + path,
                params=params,
                headers={"Authorization": f"Bearer {user_token}"},
                json=body,
            )
        except httpx.HTTPError as exc:
            raise FeishuError(
                "Write request outcome unknown (network error). "
                "DO NOT retry automatically; inspect the test document."
            ) from exc
        if response.status_code != 200:
            raise _safe_response_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise FeishuError(
                "Write result unclear (invalid JSON). Inspect test document before retry."
            ) from exc
        if not isinstance(payload, dict) or payload.get("code") != 0:
            code = payload.get("code") if isinstance(payload, dict) else None
            safe_code = code if type(code) is int else "unavailable"
            raise FeishuError(
                f"Feishu returned append result code={safe_code}. "
                "Inspect the document before retry."
            )
        children = (payload.get("data") or {}).get("children") or []
        new_block_id = children[0].get("block_id") if children else None
        if not isinstance(new_block_id, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,128}", new_block_id
        ):
            raise FeishuError(
                "Write may have succeeded but no block ID was returned. "
                "Inspect the document before retry."
            )

    # GET only the newly created block to avoid reading other document contents.
    created = api.get(
        f"/docx/v1/documents/{document_id}/blocks/{new_block_id}",
        user_access_token=user_token,
    )
    block = created.get("block") or {}
    elements = (block.get("text") or {}).get("elements") or []
    actual = "".join(
        (element.get("text_run") or {}).get("content", "")
        for element in elements
    )
    return {
        "written": True,
        "read_back_matches": actual == text,
        "revision_before": revision,
        "revision_after": (payload.get("data") or {}).get("document_revision_id"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe local-only Feishu write smoke")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually append ONE paragraph after manual confirmation.",
    )
    args = parser.parse_args()
    cfg = load_config()
    if not cfg.enabled:
        print("STOP: FEISHU_ENABLED must be true.")
        return 2
    url = os.getenv("FEISHU_WRITE_TEST_DOC_URL", "").strip()
    if not url:
        print(
            "STOP: set FEISHU_WRITE_TEST_DOC_URL to a separate, disposable "
            "direct /docx/ test document."
        )
        return 2
    try:
        docx_id = prepare_document_id(url, cfg.allowed_document_ids)
        text = _WRITE_TEXT
        print("Target: exact allowlisted disposable Docx from FEISHU_WRITE_TEST_DOC_URL.")
        print("Action: append ONE plain-text paragraph at end; no existing blocks edited.")
        print("Text preview:", text)
        if not args.execute:
            print("DRY RUN: no requests or changes made. Add --execute to test writing.")
            return 0
        if not sys.stdin.isatty():
            print("STOP: real write requires an interactive local terminal.")
            return 2
        if input("Type WRITE to append to this test document: ").strip() != "WRITE":
            print("Cancelled; no write attempted.")
            return 1
        manager = UserTokenManager(OAuthConfig.from_env())
        client = FeishuClient(cfg)
        try:
            result = append_once(
                client, manager.get_access_token(), docx_id, text
            )
            if not result["read_back_matches"]:
                print("FAIL: paragraph may have been written but read-back differs.")
                return 1
            print("PASS: appended exactly one paragraph and read-back matches.")
            print("Document revision before:", result["revision_before"])
            print("Document revision after:", result["revision_after"])
            return 0
        finally:
            manager.close()
            client.close()
    except (FeishuError, ValueError) as exc:
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
